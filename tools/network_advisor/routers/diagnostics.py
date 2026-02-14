"""
Diagnostics API router - surfaces syslog-derived client connectivity insights.
"""
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List

from fastapi import APIRouter, Query
from sqlalchemy import select, func, delete

from shared.database import get_database
from tools.network_advisor.database import SyslogEvent
from tools.network_advisor.syslog_server import get_syslog_stats
from tools.network_advisor.models import (
    SyslogEventResponse,
    SyslogTimelineResponse,
    SyslogSummary,
    DiagnosticIssue,
    DiagnosticsResponse,
    SyslogStatusResponse,
    Severity,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/advisor/diagnostics", tags=["diagnostics"])

EVENT_TYPES = [
    "association", "disassociation", "auth_failure",
    "roaming", "dhcp", "radio_change", "system", "unknown",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _cutoff(hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def _event_to_response(evt: SyslogEvent) -> SyslogEventResponse:
    return SyslogEventResponse(
        id=evt.id,
        device_mac=evt.device_mac,
        device_name=evt.device_name,
        firmware=evt.firmware,
        event_type=evt.event_type,
        client_mac=evt.client_mac,
        reason_code=evt.reason_code,
        detail=evt.detail,
        process_name=evt.process_name,
        facility=evt.facility,
        severity=evt.severity,
        event_time=evt.event_time.isoformat() if evt.event_time else "",
        received_at=evt.received_at.isoformat() if evt.received_at else "",
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/status", response_model=SyslogStatusResponse)
async def syslog_status():
    """Syslog server status and stats."""
    stats = get_syslog_stats()
    return SyslogStatusResponse(
        running=stats["running"],
        enabled=stats["enabled"],
        port=stats["port"],
        received=stats["received"],
        parsed=stats["parsed"],
        errors=stats["errors"],
    )


@router.get("/events", response_model=SyslogTimelineResponse)
async def list_events(
    client_mac: Optional[str] = Query(None),
    device_mac: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Paginated syslog events with optional filters."""
    db = get_database()
    cutoff = _cutoff(hours)

    async for session in db.get_session():
        q = select(SyslogEvent).where(SyslogEvent.event_time >= cutoff)

        if client_mac:
            q = q.where(SyslogEvent.client_mac == client_mac.lower())
        if device_mac:
            q = q.where(SyslogEvent.device_mac == device_mac.lower())
        if event_type and event_type in EVENT_TYPES:
            q = q.where(SyslogEvent.event_type == event_type)

        # Total count
        count_q = select(func.count()).select_from(q.subquery())
        total = (await session.execute(count_q)).scalar() or 0

        # Fetch page
        q = q.order_by(SyslogEvent.event_time.desc()).offset(offset).limit(limit)
        rows = (await session.execute(q)).scalars().all()

        events = [_event_to_response(r) for r in rows]
        return SyslogTimelineResponse(
            events=events,
            total=total,
            has_more=(offset + limit) < total,
        )

    return SyslogTimelineResponse()


@router.get("/summary", response_model=SyslogSummary)
async def event_summary(
    client_mac: Optional[str] = Query(None),
    hours: int = Query(24, ge=1, le=168),
):
    """Aggregated event counts by type."""
    db = get_database()
    cutoff = _cutoff(hours)

    async for session in db.get_session():
        q = (
            select(SyslogEvent.event_type, func.count().label("cnt"))
            .where(SyslogEvent.event_time >= cutoff)
        )
        if client_mac:
            q = q.where(SyslogEvent.client_mac == client_mac.lower())
        q = q.group_by(SyslogEvent.event_type)

        rows = (await session.execute(q)).all()
        summary = SyslogSummary()
        for event_type, cnt in rows:
            if hasattr(summary, event_type):
                setattr(summary, event_type, cnt)
            summary.total += cnt
        return summary

    return SyslogSummary()


@router.get("/diagnose", response_model=DiagnosticsResponse)
async def diagnose_client(
    client_mac: str = Query(..., description="Client MAC address to diagnose"),
    hours: int = Query(24, ge=1, le=168),
):
    """Automated issue detection for a specific client."""
    db = get_database()
    cutoff = _cutoff(hours)
    mac = client_mac.lower()

    async for session in db.get_session():
        # Get counts by type
        q = (
            select(SyslogEvent.event_type, func.count().label("cnt"))
            .where(SyslogEvent.event_time >= cutoff)
            .where(SyslogEvent.client_mac == mac)
            .group_by(SyslogEvent.event_type)
        )
        rows = (await session.execute(q)).all()
        counts = {r[0]: r[1] for r in rows}

        summary = SyslogSummary()
        for event_type, cnt in counts.items():
            if hasattr(summary, event_type):
                setattr(summary, event_type, cnt)
            summary.total += cnt

        # Get reason codes for this client
        rc_q = (
            select(SyslogEvent.reason_code, func.count().label("cnt"))
            .where(SyslogEvent.event_time >= cutoff)
            .where(SyslogEvent.client_mac == mac)
            .where(SyslogEvent.reason_code.isnot(None))
            .group_by(SyslogEvent.reason_code)
        )
        reason_rows = (await session.execute(rc_q)).all()
        reason_counts = {r[0]: r[1] for r in reason_rows}

        issues = _detect_issues(counts, reason_counts, hours)

        return DiagnosticsResponse(
            client_mac=mac,
            hours=hours,
            summary=summary,
            issues=issues,
        )

    return DiagnosticsResponse(client_mac=mac, hours=hours)


@router.get("/clients")
async def list_clients(
    hours: int = Query(168, ge=1, le=168),
):
    """List all observed client MACs within the time window."""
    db = get_database()
    cutoff = _cutoff(hours)

    async for session in db.get_session():
        q = (
            select(SyslogEvent.client_mac)
            .where(SyslogEvent.event_time >= cutoff)
            .where(SyslogEvent.client_mac.isnot(None))
            .group_by(SyslogEvent.client_mac)
            .order_by(func.count().desc())
        )
        rows = (await session.execute(q)).scalars().all()
        return [mac for mac in rows if mac]

    return []


# ---------------------------------------------------------------------------
# Issue detection logic
# ---------------------------------------------------------------------------

_REASON_DESCRIPTIONS = {
    1: "Unspecified reason",
    2: "Previous authentication no longer valid",
    3: "Deauthenticated because station is leaving",
    4: "Disassociated due to inactivity",
    5: "AP unable to handle all associated stations",
    6: "Class 2 frame from non-authenticated station",
    7: "Class 3 frame from non-associated station",
    8: "Disassociated because station is leaving",
    15: "4-way handshake timeout",
    16: "Group key handshake timeout",
}


def _detect_issues(
    counts: dict, reason_counts: dict, hours: int
) -> List[DiagnosticIssue]:
    issues: List[DiagnosticIssue] = []

    disassoc = counts.get("disassociation", 0)
    auth_fail = counts.get("auth_failure", 0)
    roaming = counts.get("roaming", 0)
    dhcp = counts.get("dhcp", 0)

    # Frequent disconnections
    if disassoc >= 10:
        issues.append(DiagnosticIssue(
            severity=Severity.critical,
            title="Frequent Disconnections",
            detail=f"{disassoc} disconnection events in the last {hours}h. "
                   "This client is being repeatedly dropped by access points. "
                   "Check signal strength, AP load, and driver compatibility.",
        ))
    elif disassoc >= 3:
        issues.append(DiagnosticIssue(
            severity=Severity.warning,
            title="Occasional Disconnections",
            detail=f"{disassoc} disconnection events in the last {hours}h. "
                   "Some instability detected. Monitor for worsening patterns.",
        ))

    # Authentication failures
    if auth_fail >= 5:
        issues.append(DiagnosticIssue(
            severity=Severity.critical,
            title="Repeated Authentication Failures",
            detail=f"{auth_fail} auth failures in the last {hours}h. "
                   "The client is failing to authenticate. Verify the Wi-Fi password, "
                   "check RADIUS settings, or re-forget and rejoin the network.",
        ))
    elif auth_fail >= 1:
        issues.append(DiagnosticIssue(
            severity=Severity.warning,
            title="Authentication Failure Detected",
            detail=f"{auth_fail} auth failure(s) in the last {hours}h. "
                   "A password mismatch or RADIUS issue may be occurring intermittently.",
        ))

    # Roaming loops
    if roaming >= 15:
        issues.append(DiagnosticIssue(
            severity=Severity.critical,
            title="Excessive Roaming (Possible Roaming Loop)",
            detail=f"{roaming} roaming events in the last {hours}h. "
                   "The client is rapidly bouncing between APs. "
                   "Check minimum RSSI settings, reduce AP power, or enable BSS Transition.",
        ))
    elif roaming >= 5:
        issues.append(DiagnosticIssue(
            severity=Severity.warning,
            title="Frequent Roaming",
            detail=f"{roaming} roaming events in the last {hours}h. "
                   "This may cause brief connectivity drops during handoff.",
        ))

    # DHCP issues
    dhcp_nak = 0
    # We can't distinguish NAK vs ACK purely from counts, but flag high DHCP activity
    if dhcp >= 10:
        issues.append(DiagnosticIssue(
            severity=Severity.warning,
            title="High DHCP Activity",
            detail=f"{dhcp} DHCP events in the last {hours}h. "
                   "Frequent DHCP requests may indicate IP conflicts or lease issues. "
                   "Check DHCP server health and lease pool size.",
        ))

    # Reason code analysis
    for code, cnt in reason_counts.items():
        if code in (6, 7) and cnt >= 2:
            issues.append(DiagnosticIssue(
                severity=Severity.warning,
                title=f"802.11 Reason Code {code}: {_REASON_DESCRIPTIONS.get(code, 'Unknown')}",
                detail=f"Seen {cnt} time(s). This typically indicates a client driver or power management issue. "
                       "Try disabling Wi-Fi power saving on the client device.",
            ))
        elif code in (15, 16) and cnt >= 1:
            issues.append(DiagnosticIssue(
                severity=Severity.warning,
                title=f"802.11 Reason Code {code}: {_REASON_DESCRIPTIONS.get(code, 'Unknown')}",
                detail=f"Seen {cnt} time(s). Key handshake timeout suggests encryption negotiation problems. "
                       "Try forgetting and rejoining the network.",
            ))

    # Clean bill of health
    if not issues:
        issues.append(DiagnosticIssue(
            severity=Severity.info,
            title="No Connectivity Issues Detected",
            detail=f"No significant problems found for this client in the last {hours}h. "
                   "The connection appears stable.",
        ))

    return issues
