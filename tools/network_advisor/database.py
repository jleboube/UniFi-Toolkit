"""
Database models for Network Advisor
"""
from sqlalchemy import Column, Integer, Float, String, Boolean, DateTime, ForeignKey, UniqueConstraint, Index
from datetime import datetime, timezone
from shared.models.base import Base


class EnvironmentProfile(Base):
    """
    Stores the user's environment questionnaire answers.
    Single-row table - only one profile per installation.
    """
    __tablename__ = "advisor_environment_profile"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # Physical environment
    square_feet = Column(Integer, nullable=True)
    floors = Column(Integer, nullable=True, default=1)
    construction_type = Column(String, nullable=True, default="wood")  # wood, drywall, concrete, mixed

    # Usage
    num_users = Column(Integer, nullable=True)
    num_devices = Column(Integer, nullable=True)
    has_iot = Column(Boolean, nullable=True, default=False)
    primary_usage = Column(String, nullable=True, default="general")  # general, streaming, gaming, work

    # Metadata
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AdvisorFloorplan(Base):
    """
    Stores uploaded floorplan image metadata.
    One row per floor — supports multi-floor layouts.
    """
    __tablename__ = "advisor_floorplan"
    __table_args__ = (
        UniqueConstraint("floor_number", name="uq_floor_number"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    floor_number = Column(Integer, nullable=False, default=1)
    floor_label = Column(String, nullable=True)
    square_feet = Column(Integer, nullable=True)
    filename = Column(String, nullable=False)
    stored_filename = Column(String, nullable=False)
    content_type = Column(String, nullable=False)
    width = Column(Integer, nullable=False)
    height = Column(Integer, nullable=False)
    file_size = Column(Integer, nullable=False)
    uploaded_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )


class AdvisorApPlacement(Base):
    """
    Stores AP icon placements on the floorplan.
    One placement per AP (unique on floorplan_id + ap_mac).
    """
    __tablename__ = "advisor_ap_placement"
    __table_args__ = (
        UniqueConstraint("floorplan_id", "ap_mac", name="uq_floorplan_ap"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    floorplan_id = Column(Integer, ForeignKey("advisor_floorplan.id", ondelete="CASCADE"), nullable=False)
    ap_mac = Column(String, nullable=False)
    x_percent = Column(Float, nullable=False)
    y_percent = Column(Float, nullable=False)
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AdvisorRecommendedPlacement(Base):
    """
    Stores algorithm-generated AP placement suggestions.
    Not tied to a specific AP — user accepts by dragging a real AP to the spot.
    """
    __tablename__ = "advisor_recommended_placement"

    id = Column(Integer, primary_key=True, autoincrement=True)
    floorplan_id = Column(Integer, ForeignKey("advisor_floorplan.id", ondelete="CASCADE"), nullable=False)
    x_percent = Column(Float, nullable=False)
    y_percent = Column(Float, nullable=False)
    reason = Column(String, nullable=True)
    created_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
    )


class SyslogEvent(Base):
    """
    Stores parsed syslog events from UniFi devices.
    Used by the Diagnostics feature to diagnose client connectivity issues.
    """
    __tablename__ = "advisor_syslog_event"
    __table_args__ = (
        Index("ix_syslog_client_mac", "client_mac"),
        Index("ix_syslog_device_mac", "device_mac"),
        Index("ix_syslog_event_type", "event_type"),
        Index("ix_syslog_event_time", "event_time"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)

    # Source device (AP / switch)
    device_mac = Column(String, nullable=True)
    device_name = Column(String, nullable=True)
    firmware = Column(String, nullable=True)

    # Event classification
    event_type = Column(String, nullable=False, default="unknown")
    # association, disassociation, auth_failure, roaming, dhcp, radio_change, system, unknown

    # Client being diagnosed
    client_mac = Column(String, nullable=True)

    # 802.11 reason / status code
    reason_code = Column(Integer, nullable=True)

    # Message details
    detail = Column(String, nullable=True)
    raw_message = Column(String, nullable=False)
    process_name = Column(String, nullable=True)

    # Syslog priority fields
    facility = Column(Integer, nullable=True)
    severity = Column(Integer, nullable=True)

    # Timestamps
    event_time = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    received_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
