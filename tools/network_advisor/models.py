"""
Pydantic models for Network Advisor API
"""
from pydantic import BaseModel, Field
from typing import Optional, List, Dict
from enum import Enum


class ConstructionType(str, Enum):
    wood = "wood"
    drywall = "drywall"
    concrete = "concrete"
    mixed = "mixed"


class PrimaryUsage(str, Enum):
    general = "general"
    streaming = "streaming"
    gaming = "gaming"
    work = "work"


class Severity(str, Enum):
    critical = "critical"
    warning = "warning"
    info = "info"


class ProfileCreate(BaseModel):
    square_feet: Optional[int] = None
    floors: Optional[int] = 1
    construction_type: Optional[ConstructionType] = ConstructionType.wood
    num_users: Optional[int] = None
    num_devices: Optional[int] = None
    has_iot: Optional[bool] = False
    primary_usage: Optional[PrimaryUsage] = PrimaryUsage.general


class ProfileResponse(ProfileCreate):
    id: int
    updated_at: Optional[str] = None

    class Config:
        from_attributes = True


class Recommendation(BaseModel):
    category: str
    severity: Severity
    title: str
    detail: str


class NetworkSnapshot(BaseModel):
    """Snapshot of live network data used for analysis"""
    total_clients: int = 0
    wired_clients: int = 0
    wireless_clients: int = 0
    clients_2g: int = 0
    clients_5g: int = 0
    clients_6g: int = 0

    ap_count: int = 0
    aps_online: int = 0
    aps_offline: int = 0
    ap_details: List[Dict] = Field(default_factory=list)

    ssid_list: List[str] = Field(default_factory=list)
    network_count: int = 0

    wan_status: Optional[str] = None
    wan_download_mbps: Optional[float] = None
    wan_upload_mbps: Optional[float] = None
    wan_latency_ms: Optional[float] = None

    health_wan: Optional[str] = None
    health_lan: Optional[str] = None
    health_wlan: Optional[str] = None

    ips_enabled: bool = False
    dns_filtering: bool = False

    has_6g_capable_aps: bool = False


class AnalysisResponse(BaseModel):
    score: int = Field(ge=0, le=100)
    recommendations: List[Recommendation] = Field(default_factory=list)
    snapshot: NetworkSnapshot = Field(default_factory=NetworkSnapshot)


class FloorplanResponse(BaseModel):
    id: int
    floor_number: int = 1
    floor_label: Optional[str] = None
    square_feet: Optional[int] = None
    filename: str
    content_type: str
    width: int
    height: int
    file_size: int
    uploaded_at: Optional[str] = None

    class Config:
        from_attributes = True


class ApPlacementCreate(BaseModel):
    ap_mac: str
    x_percent: float = Field(ge=0.0, le=100.0)
    y_percent: float = Field(ge=0.0, le=100.0)


class ApPlacementResponse(ApPlacementCreate):
    id: int
    floorplan_id: int

    class Config:
        from_attributes = True


class ApPlacementBatchSave(BaseModel):
    floor_number: int = 1
    placements: List[ApPlacementCreate] = Field(default_factory=list)


class RecommendationRequest(BaseModel):
    floor_number: int = 1


class RecommendedPlacementResponse(BaseModel):
    id: int
    floorplan_id: int
    x_percent: float
    y_percent: float
    reason: Optional[str] = None

    class Config:
        from_attributes = True


class RecommendExplainResponse(BaseModel):
    explanation: str
    suggestions: List[Dict] = Field(default_factory=list)


# ============================================
# Diagnostics (Syslog) Models
# ============================================

class SyslogEventResponse(BaseModel):
    """Single syslog event for timeline display."""
    id: int
    device_mac: Optional[str] = None
    device_name: Optional[str] = None
    firmware: Optional[str] = None
    event_type: str = "unknown"
    client_mac: Optional[str] = None
    reason_code: Optional[int] = None
    detail: Optional[str] = None
    process_name: Optional[str] = None
    facility: Optional[int] = None
    severity: Optional[int] = None
    event_time: str
    received_at: str

    class Config:
        from_attributes = True


class SyslogTimelineResponse(BaseModel):
    """Paginated event list for the diagnostics timeline."""
    events: List[SyslogEventResponse] = Field(default_factory=list)
    total: int = 0
    has_more: bool = False


class SyslogSummary(BaseModel):
    """Aggregated event counts by type."""
    association: int = 0
    disassociation: int = 0
    auth_failure: int = 0
    roaming: int = 0
    dhcp: int = 0
    radio_change: int = 0
    system: int = 0
    unknown: int = 0
    total: int = 0


class DiagnosticIssue(BaseModel):
    """A detected connectivity issue with explanation."""
    severity: Severity
    title: str
    detail: str


class DiagnosticsResponse(BaseModel):
    """Result of automated client diagnostics."""
    client_mac: str
    hours: int = 24
    summary: SyslogSummary = Field(default_factory=SyslogSummary)
    issues: List[DiagnosticIssue] = Field(default_factory=list)


class SyslogStatusResponse(BaseModel):
    """Syslog server health for UI status indicator."""
    running: bool = False
    enabled: bool = True
    port: int = 5514
    received: int = 0
    parsed: int = 0
    errors: int = 0
