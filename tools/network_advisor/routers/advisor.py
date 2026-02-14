"""
API routes for Network Advisor
"""
import logging
from typing import Optional
from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from shared.database import get_database
from shared.unifi_client import UniFiClient
from shared.crypto import decrypt_password, decrypt_api_key
from shared.models.unifi_config import UniFiConfig
from tools.network_advisor.database import EnvironmentProfile
from tools.network_advisor.models import (
    ProfileCreate,
    ProfileResponse,
    NetworkSnapshot,
    AnalysisResponse,
)
from tools.network_advisor.analyzer import analyze

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/advisor", tags=["advisor"])


@router.get("/profile", response_model=Optional[ProfileResponse])
async def get_profile():
    """Load saved environment profile"""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(select(EnvironmentProfile).limit(1))
        profile = result.scalar_one_or_none()
        if not profile:
            return None
        return ProfileResponse(
            id=profile.id,
            square_feet=profile.square_feet,
            floors=profile.floors,
            construction_type=profile.construction_type,
            num_users=profile.num_users,
            num_devices=profile.num_devices,
            has_iot=profile.has_iot,
            primary_usage=profile.primary_usage,
            updated_at=profile.updated_at.isoformat() if profile.updated_at else None,
        )


@router.post("/profile", response_model=ProfileResponse)
async def save_profile(data: ProfileCreate):
    """Save or update environment profile (upsert single row)"""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(select(EnvironmentProfile).limit(1))
        profile = result.scalar_one_or_none()

        if profile:
            # Update existing
            for field, value in data.model_dump(exclude_unset=True).items():
                setattr(profile, field, value)
        else:
            # Create new
            profile = EnvironmentProfile(**data.model_dump())
            session.add(profile)

        await session.commit()
        await session.refresh(profile)

        return ProfileResponse(
            id=profile.id,
            square_feet=profile.square_feet,
            floors=profile.floors,
            construction_type=profile.construction_type,
            num_users=profile.num_users,
            num_devices=profile.num_devices,
            has_iot=profile.has_iot,
            primary_usage=profile.primary_usage,
            updated_at=profile.updated_at.isoformat() if profile.updated_at else None,
        )


@router.post("/analyze", response_model=AnalysisResponse)
async def run_analysis():
    """Fetch live UniFi data and run analysis"""
    db = get_database()

    # Load saved profile (optional)
    profile = None
    async for session in db.get_session():
        result = await session.execute(select(EnvironmentProfile).limit(1))
        row = result.scalar_one_or_none()
        if row:
            profile = ProfileCreate(
                square_feet=row.square_feet,
                floors=row.floors,
                construction_type=row.construction_type,
                num_users=row.num_users,
                num_devices=row.num_devices,
                has_iot=row.has_iot,
                primary_usage=row.primary_usage,
            )
        break

    # Get UniFi config
    async for session in db.get_session():
        result = await session.execute(select(UniFiConfig))
        config = result.scalar_one_or_none()
        break

    if not config:
        raise HTTPException(status_code=400, detail="UniFi controller not configured")

    # Decrypt credentials
    password = decrypt_password(config.password_encrypted) if config.password_encrypted else None
    api_key = decrypt_api_key(config.api_key_encrypted) if config.api_key_encrypted else None

    client = UniFiClient(
        host=config.controller_url,
        username=config.username,
        password=password,
        api_key=api_key,
        site=config.site_id,
        verify_ssl=config.verify_ssl,
    )

    try:
        connected = await client.connect()
        if not connected:
            raise HTTPException(status_code=502, detail="Failed to connect to UniFi controller")

        # Fetch live data
        clients_data = await client.get_clients()
        ap_details = await client.get_ap_details()
        health = await client.get_health()
        system_info = await client.get_system_info()
        ips_settings = await client.get_ips_settings()

        # Build snapshot
        snapshot = _build_snapshot(clients_data, ap_details, health, system_info, ips_settings)

        # Run analysis
        score, recommendations = analyze(profile, snapshot)

        return AnalysisResponse(
            score=score,
            recommendations=recommendations,
            snapshot=snapshot,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Analysis failed: {e}")
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")
    finally:
        await client.disconnect()


def _build_snapshot(
    clients_data: dict,
    ap_details: list,
    health: dict,
    system_info: dict,
    ips_settings: dict,
) -> NetworkSnapshot:
    """Build a NetworkSnapshot from raw UniFi API data"""
    # Count clients by band
    clients_2g = 0
    clients_5g = 0
    clients_6g = 0
    wired = 0
    ssids = set()

    for mac, c in clients_data.items():
        if c.get("is_wired"):
            wired += 1
        else:
            radio = c.get("radio")
            channel = c.get("channel")
            if radio == "na" or (channel and 36 <= channel <= 177):
                clients_5g += 1
            elif radio == "ng" or (channel and 1 <= channel <= 14):
                clients_2g += 1
            elif radio == "6e" or (channel and channel > 177):
                clients_6g += 1
            else:
                clients_5g += 1  # default to 5G if unknown

            essid = c.get("essid")
            if essid:
                ssids.add(essid)

    wireless = clients_2g + clients_5g + clients_6g
    total = wired + wireless

    # AP stats
    aps_online = sum(1 for ap in ap_details if ap.get("state") == 1)
    aps_offline = sum(1 for ap in ap_details if ap.get("state") != 1)

    # Check for 6 GHz capable APs (model codes containing "6" series or known Wi-Fi 6E/7 models)
    has_6g = False
    for ap in ap_details:
        channels_str = ap.get("channels") or ""
        for ch_str in channels_str.split(","):
            ch_str = ch_str.strip()
            try:
                ch = int(ch_str)
                if ch > 177:
                    has_6g = True
                    break
            except ValueError:
                continue
        if has_6g:
            break

    # WAN info
    wan_health = health.get("wan", {})
    www_health = health.get("www", {})

    return NetworkSnapshot(
        total_clients=total,
        wired_clients=wired,
        wireless_clients=wireless,
        clients_2g=clients_2g,
        clients_5g=clients_5g,
        clients_6g=clients_6g,
        ap_count=len(ap_details),
        aps_online=aps_online,
        aps_offline=aps_offline,
        ap_details=ap_details,
        ssid_list=sorted(ssids),
        network_count=len(ssids),
        wan_status=system_info.get("wan_status"),
        wan_download_mbps=system_info.get("download_speed"),
        wan_upload_mbps=system_info.get("upload_speed"),
        wan_latency_ms=www_health.get("latency"),
        health_wan=wan_health.get("status"),
        health_lan=health.get("lan", {}).get("status"),
        health_wlan=health.get("wlan", {}).get("status"),
        ips_enabled=ips_settings.get("ips_enabled", False),
        dns_filtering=ips_settings.get("dns_filtering", False),
        has_6g_capable_aps=has_6g,
    )
