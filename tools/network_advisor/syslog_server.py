"""
Syslog UDP receiver and parser for UniFi device telemetry.

Listens for RFC 3164 (BSD syslog) messages from UniFi APs / switches
and stores parsed events in SQLite for diagnostics analysis.
"""
import asyncio
import re
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, List

from shared.config import get_settings
from shared.database import get_database
from tools.network_advisor.database import SyslogEvent

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------
_transport: Optional[asyncio.DatagramTransport] = None
_protocol: Optional["SyslogUDPProtocol"] = None
_cleanup_task: Optional[asyncio.Task] = None

_stats = {
    "received": 0,
    "parsed": 0,
    "errors": 0,
    "running": False,
}

# ---------------------------------------------------------------------------
# MAC normalisation
# ---------------------------------------------------------------------------
_MAC_STRIP_RE = re.compile(r"[^0-9a-fA-F]")


def _normalise_mac(raw: str) -> str:
    """Normalise a MAC address to lowercase colon-separated form."""
    raw = _MAC_STRIP_RE.sub("", raw).lower()
    if len(raw) != 12:
        return raw
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


# ---------------------------------------------------------------------------
# RFC 3164 header parser
# ---------------------------------------------------------------------------
# <PRI>TIMESTAMP HOSTNAME PROCESS[PID]: MESSAGE   or
# <PRI>TIMESTAMP HOSTNAME PROCESS: MESSAGE
_HEADER_RE = re.compile(
    r"^<(\d{1,3})>"                       # PRI
    r"(\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+"  # timestamp
    r"(\S+)\s+"                           # hostname
    r"(\S+?)(?:\[\d+\])?:\s*"             # process (strip optional PID)
    r"(.*)",                              # message
    re.DOTALL,
)

# UniFi hostname format: ModelName,mac,firmware  (e.g. U7Pro,aa:bb:cc:dd:ee:ff,v7.0.83)
# Trailing colon may appear when hostname includes the syslog separator
_UNIFI_HOST_RE = re.compile(
    r"^([^,]+),([0-9a-fA-F:]{17}),(.+?)(?::)?$"
)

# ---------------------------------------------------------------------------
# Event classification regexes
# ---------------------------------------------------------------------------
# Association
_ASSOC_RE = re.compile(
    r"STA\s+([0-9a-fA-F:]{17})\s+.*?associated",
    re.IGNORECASE,
)

# Disassociation / Deauth
_DISASSOC_RE = re.compile(
    r"(?:disassociat|deauthenticat)\w*.*?STA\s+([0-9a-fA-F:]{17})"
    r"|STA\s+([0-9a-fA-F:]{17}).*?(?:disassociat|deauthenticat)",
    re.IGNORECASE,
)

# Authentication failure
_AUTH_FAIL_RE = re.compile(
    r"(?:auth\w*\s+fail|reject\w*\s+auth|denied\s+auth|WRONG_KEY)"
    r".*?([0-9a-fA-F:]{17})"
    r"|([0-9a-fA-F:]{17}).*?(?:auth\w*\s+fail|reject\w*\s+auth|denied\s+auth|WRONG_KEY)",
    re.IGNORECASE,
)

# Roaming (inter-AP handoff)
_ROAM_RE = re.compile(
    r"(?:roam|handoff|reassociat)\w*.*?(?:STA\s+)?([0-9a-fA-F:]{17})"
    r"|([0-9a-fA-F:]{17}).*?(?:roam|handoff|reassociat)",
    re.IGNORECASE,
)

# DHCP events
_DHCP_RE = re.compile(
    r"(?:DHCP|dhcp)\w*.*?([0-9a-fA-F:]{17})"
    r"|([0-9a-fA-F:]{17}).*?(?:DHCP|dhcp)",
    re.IGNORECASE,
)

# DFS / channel change
_RADIO_RE = re.compile(
    r"DFS|radar|channel\s+(?:change|switch)|freq\s+\d+",
    re.IGNORECASE,
)

# 802.11 reason code
_REASON_RE = re.compile(r"reason[=:\s]+(\d+)", re.IGNORECASE)

# Generic MAC in message body
_ANY_MAC_RE = re.compile(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}")


def _first_mac(*groups) -> Optional[str]:
    """Return the first non-None MAC from regex match groups."""
    for g in groups:
        if g:
            return _normalise_mac(g)
    return None


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def parse_syslog_line(raw: bytes) -> Optional[Dict]:
    """
    Parse a single raw syslog line into a dict suitable for SyslogEvent.
    Returns None if the line cannot be parsed at all.
    """
    try:
        line = raw.decode("utf-8", errors="replace").strip()
    except Exception:
        return None

    if not line:
        return None

    m = _HEADER_RE.match(line)
    if not m:
        # Fallback: store as unknown with raw message
        return {
            "event_type": "unknown",
            "raw_message": line,
            "detail": line[:500],
        }

    pri = int(m.group(1))
    timestamp_str = m.group(2)
    hostname = m.group(3)
    process_name = m.group(4)
    message = m.group(5)

    facility = pri >> 3
    severity = pri & 0x07

    # Parse timestamp (year is missing in RFC 3164 - use current year)
    try:
        now = datetime.now(timezone.utc)
        event_time = datetime.strptime(
            f"{now.year} {timestamp_str}", "%Y %b %d %H:%M:%S"
        ).replace(tzinfo=timezone.utc)
        # Handle year rollover (Dec -> Jan)
        if event_time > now + timedelta(days=1):
            event_time = event_time.replace(year=now.year - 1)
    except ValueError:
        event_time = datetime.now(timezone.utc)

    # Parse UniFi hostname
    device_mac = None
    device_name = None
    firmware = None
    hm = _UNIFI_HOST_RE.match(hostname)
    if hm:
        device_name = hm.group(1)
        device_mac = _normalise_mac(hm.group(2))
        firmware = hm.group(3)
    else:
        device_name = hostname

    # Classify event
    event_type = "unknown"
    client_mac = None
    reason_code = None
    detail = message[:500] if message else None

    # Try classification in priority order
    am = _AUTH_FAIL_RE.search(message)
    if am:
        event_type = "auth_failure"
        client_mac = _first_mac(am.group(1), am.group(2))
    else:
        rm = _ROAM_RE.search(message)
        if rm:
            event_type = "roaming"
            client_mac = _first_mac(rm.group(1), rm.group(2))
        else:
            dm = _DISASSOC_RE.search(message)
            if dm:
                event_type = "disassociation"
                client_mac = _first_mac(dm.group(1), dm.group(2))
            else:
                asm = _ASSOC_RE.search(message)
                if asm:
                    event_type = "association"
                    client_mac = _normalise_mac(asm.group(1))
                else:
                    dhm = _DHCP_RE.search(message)
                    if dhm:
                        event_type = "dhcp"
                        client_mac = _first_mac(dhm.group(1), dhm.group(2))
                    elif _RADIO_RE.search(message):
                        event_type = "radio_change"
                    elif process_name and process_name.lower() in ("kernel", "syslog", "init", "crond"):
                        event_type = "system"

    # Extract reason code
    rcm = _REASON_RE.search(message)
    if rcm:
        reason_code = int(rcm.group(1))

    # If no client MAC found yet, try generic MAC extraction
    if not client_mac and event_type not in ("radio_change", "system", "unknown"):
        mac_match = _ANY_MAC_RE.search(message)
        if mac_match:
            found_mac = _normalise_mac(mac_match.group(0))
            # Don't use the device's own MAC as the client MAC
            if found_mac != device_mac:
                client_mac = found_mac

    return {
        "device_mac": device_mac,
        "device_name": device_name,
        "firmware": firmware,
        "event_type": event_type,
        "client_mac": client_mac,
        "reason_code": reason_code,
        "detail": detail,
        "raw_message": line,
        "process_name": process_name,
        "facility": facility,
        "severity": severity,
        "event_time": event_time,
    }


# ---------------------------------------------------------------------------
# UDP Protocol with batched DB writes
# ---------------------------------------------------------------------------
BATCH_SIZE = 50
FLUSH_INTERVAL = 2.0  # seconds


class SyslogUDPProtocol(asyncio.DatagramProtocol):
    def __init__(self):
        self._buffer: List[Dict] = []
        self._flush_handle: Optional[asyncio.TimerHandle] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def connection_made(self, transport: asyncio.DatagramTransport):
        self._loop = asyncio.get_running_loop()
        self._schedule_flush()

    def datagram_received(self, data: bytes, addr):
        _stats["received"] += 1
        parsed = parse_syslog_line(data)
        if parsed:
            _stats["parsed"] += 1
            self._buffer.append(parsed)
            if len(self._buffer) >= BATCH_SIZE:
                asyncio.ensure_future(self._flush())
        else:
            _stats["errors"] += 1

    def error_received(self, exc):
        logger.warning(f"Syslog UDP error: {exc}")
        _stats["errors"] += 1

    def connection_lost(self, exc):
        if self._flush_handle:
            self._flush_handle.cancel()
            self._flush_handle = None

    def _schedule_flush(self):
        if self._loop:
            self._flush_handle = self._loop.call_later(
                FLUSH_INTERVAL, self._timer_flush
            )

    def _timer_flush(self):
        if self._buffer:
            asyncio.ensure_future(self._flush())
        self._schedule_flush()

    async def _flush(self):
        if not self._buffer:
            return

        batch = self._buffer[:]
        self._buffer.clear()

        db = get_database()
        try:
            async for session in db.get_session():
                now = datetime.now(timezone.utc)
                for evt in batch:
                    session.add(SyslogEvent(
                        device_mac=evt.get("device_mac"),
                        device_name=evt.get("device_name"),
                        firmware=evt.get("firmware"),
                        event_type=evt.get("event_type", "unknown"),
                        client_mac=evt.get("client_mac"),
                        reason_code=evt.get("reason_code"),
                        detail=evt.get("detail"),
                        raw_message=evt.get("raw_message", ""),
                        process_name=evt.get("process_name"),
                        facility=evt.get("facility"),
                        severity=evt.get("severity"),
                        event_time=evt.get("event_time", now),
                        received_at=now,
                    ))
                await session.commit()
        except Exception as e:
            logger.error(f"Syslog batch write failed: {e}")
            _stats["errors"] += len(batch)


# ---------------------------------------------------------------------------
# Retention cleanup
# ---------------------------------------------------------------------------

async def _retention_cleanup():
    """Delete syslog events older than retention period."""
    settings = get_settings()
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.syslog_retention_days)
    db = get_database()
    try:
        async for session in db.get_session():
            from sqlalchemy import delete
            result = await session.execute(
                delete(SyslogEvent).where(SyslogEvent.event_time < cutoff)
            )
            await session.commit()
            deleted = result.rowcount
            if deleted > 0:
                logger.info(f"Syslog retention cleanup: deleted {deleted} events older than {settings.syslog_retention_days} days")
    except Exception as e:
        logger.error(f"Syslog retention cleanup failed: {e}")


async def _cleanup_loop():
    """Run retention cleanup hourly."""
    while True:
        await asyncio.sleep(3600)  # 1 hour
        await _retention_cleanup()


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

async def start_syslog_server():
    """Start the syslog UDP listener and retention cleanup task."""
    global _transport, _protocol, _cleanup_task

    settings = get_settings()
    if not settings.syslog_enabled:
        logger.info("Syslog server is disabled via configuration")
        return

    port = settings.syslog_port
    loop = asyncio.get_running_loop()

    _transport, _protocol = await loop.create_datagram_endpoint(
        lambda: SyslogUDPProtocol(),
        local_addr=("0.0.0.0", port),
    )

    _stats["running"] = True
    _cleanup_task = asyncio.create_task(_cleanup_loop())
    logger.info(f"Syslog UDP server listening on port {port}")


async def stop_syslog_server():
    """Stop the syslog server and flush remaining buffer."""
    global _transport, _protocol, _cleanup_task

    if _cleanup_task:
        _cleanup_task.cancel()
        _cleanup_task = None

    if _protocol and _protocol._buffer:
        await _protocol._flush()

    if _transport:
        _transport.close()
        _transport = None

    _protocol = None
    _stats["running"] = False
    logger.info("Syslog UDP server stopped")


def get_syslog_stats() -> Dict:
    """Return current syslog server statistics."""
    settings = get_settings()
    return {
        **_stats,
        "port": settings.syslog_port,
        "enabled": settings.syslog_enabled,
    }
