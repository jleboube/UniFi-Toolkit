"""
Network analysis engine for Network Advisor.

Takes an environment profile + live network snapshot and produces
actionable recommendations with a health score.
"""
import logging
from typing import List, Optional, Tuple
from tools.network_advisor.models import (
    ProfileCreate,
    NetworkSnapshot,
    Recommendation,
    Severity,
)

logger = logging.getLogger(__name__)

# Construction-type signal attenuation multiplier
# Higher = more APs needed per sq ft
CONSTRUCTION_PENALTY = {
    "wood": 1.0,
    "drywall": 1.0,
    "mixed": 1.3,
    "concrete": 1.8,
}

# Recommended sq ft per AP (before construction penalty)
BASE_SQFT_PER_AP = 1500

# Bandwidth thresholds per user (Mbps download)
BW_THRESHOLDS = {
    "general": 10,
    "streaming": 25,
    "gaming": 35,
    "work": 15,
}


def analyze(
    profile: Optional[ProfileCreate],
    snapshot: NetworkSnapshot,
) -> Tuple[int, List[Recommendation]]:
    """
    Run all analysis rules and return (score, recommendations).

    Score starts at 100 and is reduced by:
      - 15 per critical finding
      -  8 per warning finding
      -  2 per info finding
    Minimum score is 0.
    """
    recommendations: List[Recommendation] = []

    _check_ap_coverage(profile, snapshot, recommendations)
    _check_channel_optimization(snapshot, recommendations)
    _check_network_segmentation(profile, snapshot, recommendations)
    _check_bandwidth(profile, snapshot, recommendations)
    _check_security(snapshot, recommendations)
    _check_client_balance(snapshot, recommendations)

    # Calculate score
    score = 100
    for rec in recommendations:
        if rec.severity == Severity.critical:
            score -= 15
        elif rec.severity == Severity.warning:
            score -= 8
        elif rec.severity == Severity.info:
            score -= 2
    score = max(0, score)

    return score, recommendations


# ------------------------------------------------------------------
# 1. AP Coverage
# ------------------------------------------------------------------
def _check_ap_coverage(
    profile: Optional[ProfileCreate],
    snap: NetworkSnapshot,
    recs: List[Recommendation],
):
    # Offline APs
    if snap.aps_offline > 0:
        recs.append(Recommendation(
            category="AP Coverage",
            severity=Severity.critical,
            title=f"{snap.aps_offline} access point(s) offline",
            detail=(
                f"{snap.aps_offline} of {snap.ap_count} APs are offline. "
                "Clients in those areas have no Wi-Fi coverage."
            ),
        ))

    # Overloaded APs (>25 clients)
    for ap in snap.ap_details:
        num_sta = ap.get("num_sta", 0)
        name = ap.get("name", ap.get("mac", "Unknown AP"))
        if num_sta > 25:
            recs.append(Recommendation(
                category="AP Coverage",
                severity=Severity.warning,
                title=f"AP '{name}' is overloaded ({num_sta} clients)",
                detail=(
                    f"This AP is serving {num_sta} clients. Performance degrades above "
                    "~25 clients per AP. Consider adding an AP nearby to split the load."
                ),
            ))

    # Coverage per sq ft (only if profile provided)
    if profile and profile.square_feet and snap.aps_online > 0:
        penalty = CONSTRUCTION_PENALTY.get(profile.construction_type or "wood", 1.0)
        effective_sqft_per_ap = BASE_SQFT_PER_AP / penalty
        if profile.floors and profile.floors > 1:
            # Multi-floor: each floor needs its own coverage
            effective_sqft_per_ap *= 0.7

        recommended_aps = max(1, round(profile.square_feet / effective_sqft_per_ap))
        if snap.aps_online < recommended_aps:
            recs.append(Recommendation(
                category="AP Coverage",
                severity=Severity.warning,
                title=f"Possible coverage gap ({snap.aps_online} APs for {profile.square_feet} sq ft)",
                detail=(
                    f"For {profile.square_feet} sq ft with {profile.construction_type} construction"
                    f"{f' across {profile.floors} floors' if profile.floors and profile.floors > 1 else ''}, "
                    f"approximately {recommended_aps} APs are recommended. "
                    f"You currently have {snap.aps_online} online."
                ),
            ))

    # Uneven client distribution
    if len(snap.ap_details) >= 2:
        counts = [ap.get("num_sta", 0) for ap in snap.ap_details if ap.get("state", 0) == 1]
        if counts:
            avg = sum(counts) / len(counts)
            if avg > 0:
                max_c = max(counts)
                if max_c > avg * 3 and max_c > 10:
                    recs.append(Recommendation(
                        category="AP Coverage",
                        severity=Severity.info,
                        title="Uneven client distribution across APs",
                        detail=(
                            f"One AP has {max_c} clients while the average is {avg:.0f}. "
                            "Consider adjusting AP transmit power or placement for better roaming."
                        ),
                    ))


# ------------------------------------------------------------------
# 2. Channel Optimization
# ------------------------------------------------------------------
def _check_channel_optimization(snap: NetworkSnapshot, recs: List[Recommendation]):
    if not snap.ap_details:
        return

    channels_2g: List[int] = []
    non_standard_2g = False

    for ap in snap.ap_details:
        if ap.get("state", 0) != 1:
            continue
        channels_str = ap.get("channels") or ""
        for ch_str in channels_str.split(","):
            ch_str = ch_str.strip()
            if not ch_str:
                continue
            try:
                ch = int(ch_str)
            except ValueError:
                continue
            if 1 <= ch <= 14:
                channels_2g.append(ch)
                if ch not in (1, 6, 11):
                    non_standard_2g = True

    # Duplicate 2.4 GHz channels
    if len(channels_2g) > len(set(channels_2g)):
        recs.append(Recommendation(
            category="Channel Optimization",
            severity=Severity.warning,
            title="Duplicate 2.4 GHz channels detected",
            detail=(
                "Multiple APs share the same 2.4 GHz channel, causing co-channel interference. "
                "Use channels 1, 6, and 11 and assign different channels to nearby APs."
            ),
        ))

    if non_standard_2g:
        recs.append(Recommendation(
            category="Channel Optimization",
            severity=Severity.info,
            title="Non-standard 2.4 GHz channel in use",
            detail=(
                "Best practice is to use only channels 1, 6, or 11 on the 2.4 GHz band "
                "to avoid overlapping channel interference."
            ),
        ))

    # Low satisfaction scores
    for ap in snap.ap_details:
        if ap.get("state", 0) != 1:
            continue
        satisfaction = ap.get("satisfaction")
        name = ap.get("name", ap.get("mac", "Unknown AP"))
        if satisfaction is not None and satisfaction < 60:
            recs.append(Recommendation(
                category="Channel Optimization",
                severity=Severity.warning,
                title=f"Low satisfaction on AP '{name}' ({satisfaction}%)",
                detail=(
                    f"AP '{name}' reports {satisfaction}% client satisfaction. "
                    "This may indicate interference, poor signal, or congestion."
                ),
            ))


# ------------------------------------------------------------------
# 3. Network Segmentation
# ------------------------------------------------------------------
def _check_network_segmentation(
    profile: Optional[ProfileCreate],
    snap: NetworkSnapshot,
    recs: List[Recommendation],
):
    has_iot = profile.has_iot if profile else False

    if has_iot and snap.network_count <= 1:
        recs.append(Recommendation(
            category="Network Segmentation",
            severity=Severity.warning,
            title="IoT devices on the main network",
            detail=(
                "You indicated IoT devices are present but only one network/VLAN is detected. "
                "Consider creating a separate VLAN for IoT devices to improve security."
            ),
        ))

    if len(snap.ssid_list) == 1 and snap.total_clients > 15:
        recs.append(Recommendation(
            category="Network Segmentation",
            severity=Severity.info,
            title="Single SSID for all devices",
            detail=(
                f"All {snap.total_clients} clients share one SSID. "
                "Consider separate SSIDs or VLANs for guests and IoT."
            ),
        ))


# ------------------------------------------------------------------
# 4. Bandwidth
# ------------------------------------------------------------------
def _check_bandwidth(
    profile: Optional[ProfileCreate],
    snap: NetworkSnapshot,
    recs: List[Recommendation],
):
    if snap.wan_status and snap.wan_status != "connected":
        recs.append(Recommendation(
            category="Bandwidth",
            severity=Severity.critical,
            title="WAN connection is not online",
            detail=f"WAN status is '{snap.wan_status}'. Internet connectivity may be down.",
        ))

    if profile and profile.num_users and snap.wan_download_mbps:
        usage_type = profile.primary_usage or "general"
        threshold = BW_THRESHOLDS.get(usage_type, 10)
        per_user = snap.wan_download_mbps / max(profile.num_users, 1)
        if per_user < threshold:
            recs.append(Recommendation(
                category="Bandwidth",
                severity=Severity.warning,
                title=f"Low bandwidth per user ({per_user:.1f} Mbps)",
                detail=(
                    f"With {snap.wan_download_mbps:.0f} Mbps download and {profile.num_users} users, "
                    f"each user gets ~{per_user:.1f} Mbps. For '{usage_type}' usage, "
                    f"{threshold} Mbps per user is recommended."
                ),
            ))

    if snap.health_wan and snap.health_wan not in ("ok",):
        recs.append(Recommendation(
            category="Bandwidth",
            severity=Severity.warning,
            title=f"WAN health is '{snap.health_wan}'",
            detail="The UniFi controller reports WAN health issues. Check your ISP connection.",
        ))


# ------------------------------------------------------------------
# 5. Security
# ------------------------------------------------------------------
def _check_security(snap: NetworkSnapshot, recs: List[Recommendation]):
    if not snap.ips_enabled:
        recs.append(Recommendation(
            category="Security",
            severity=Severity.warning,
            title="IDS/IPS is disabled",
            detail=(
                "Intrusion Detection / Prevention is not enabled. "
                "Enable it in UniFi Settings > Security > Threat Management."
            ),
        ))

    if not snap.dns_filtering:
        recs.append(Recommendation(
            category="Security",
            severity=Severity.info,
            title="DNS filtering is not enabled",
            detail=(
                "DNS content filtering can block malicious domains. "
                "Enable it in UniFi Settings > Security > DNS Shield."
            ),
        ))


# ------------------------------------------------------------------
# 6. Client Balance
# ------------------------------------------------------------------
def _check_client_balance(snap: NetworkSnapshot, recs: List[Recommendation]):
    total_wireless = snap.clients_2g + snap.clients_5g + snap.clients_6g
    if total_wireless == 0:
        return

    pct_2g = snap.clients_2g / total_wireless * 100

    if pct_2g > 60:
        recs.append(Recommendation(
            category="Client Balance",
            severity=Severity.warning,
            title=f"Heavy 2.4 GHz usage ({pct_2g:.0f}% of wireless clients)",
            detail=(
                f"{snap.clients_2g} of {total_wireless} wireless clients are on 2.4 GHz. "
                "Consider enabling band steering to push capable devices to 5 GHz."
            ),
        ))

    if snap.has_6g_capable_aps and snap.clients_6g == 0 and total_wireless > 5:
        recs.append(Recommendation(
            category="Client Balance",
            severity=Severity.info,
            title="6 GHz band unused",
            detail=(
                "Your APs support 6 GHz but no clients are connected on that band. "
                "Newer devices (Wi-Fi 6E/7) can benefit from the uncongested 6 GHz spectrum."
            ),
        ))
