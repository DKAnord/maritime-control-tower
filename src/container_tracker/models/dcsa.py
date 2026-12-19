"""DCSA Track & Trace event schemas, telemetry fidelity, and adapter health."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class TelemetryMode(StrEnum):
    """Source fidelity and freshness state of vessel AIS telemetry."""

    LIVE_COASTAL_AIS = "LIVE_COASTAL_AIS"
    INTERPOLATED_SEA_LANE = "INTERPOLATED_SEA_LANE"
    STALE_DARK = "STALE_DARK"
    SPOOF_SUSPECT = "SPOOF_SUSPECT"


class TrackingFidelity(StrEnum):
    """Granularity of live shipment tracking available for a container."""

    CONTAINER_LIVE = "CONTAINER_LIVE"
    VESSEL_PROXY = "VESSEL_PROXY"
    SCHEDULE_ONLY = "SCHEDULE_ONLY"


class EventType(StrEnum):
    """DCSA Track & Trace v2.2 event family."""

    EQUIPMENT = "EQUIPMENT"
    TRANSPORT = "TRANSPORT"
    SHIPMENT = "SHIPMENT"


class EventClassifier(StrEnum):
    """DCSA event timing classifier."""

    ACT = "ACT"
    EST = "EST"
    PLN = "PLN"


class DCSAEvent(BaseModel):
    """Normalized DCSA Track & Trace v2.2/v3.0 milestone event."""

    event_id: str
    event_type: EventType
    event_classifier: EventClassifier
    event_datetime_utc: datetime
    event_code: str = Field(
        description="DCSA milestone code, e.g. GTIN, LOAD, DEPA, ARRI, DISC, GTOT, TS_DISC."
    )
    equipment_reference: str | None = None
    shipment_ref: str | None = None
    carrier_scac: str | None = None
    vessel_imo: str | None = None
    voyage_number: str | None = None
    location_locode: str | None = None
    location_name: str | None = None
    description: str = ""
    source: str = "carrier"


class AdapterHealth(BaseModel):
    """Runtime status and freshness metadata for a live or fallback data adapter."""

    name: str
    provider: str
    mode: Literal["live", "cached", "fallback", "unconfigured", "error"] = "fallback"
    ok: bool = True
    latency_ms: float | None = None
    data_as_of: datetime | None = None
    message: str = ""
    setup_hint: str | None = None
