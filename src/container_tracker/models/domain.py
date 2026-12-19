"""Core Pydantic v2 domain models for the Container Control Tower."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from container_tracker.models.dcsa import (
    DCSAEvent,
    TelemetryMode,
    TrackingFidelity,
)


class MilestoneScope(StrEnum):
    """Target arrival milestone used to align ERP, Carrier, and AIS clocks."""

    VESSEL_POD_BERTH = "VESSEL_POD_BERTH"
    CONTAINER_POD_AVAILABLE = "CONTAINER_POD_AVAILABLE"
    POD_GATE_OUT = "POD_GATE_OUT"
    DC_DELIVERY = "DC_DELIVERY"


class PaceStatus(StrEnum):
    """Vessel/container schedule pace classification."""

    FASTER = "FASTER"
    ON_PACE = "ON_PACE"
    SLOWER = "SLOWER"
    LAGGING = "LAGGING"
    SILENT_SLIP = "SILENT_SLIP"


class RouteRegime(StrEnum):
    """Active ocean routing regime for sea-lane geometry and Std-LT stratification."""

    SUEZ = "SUEZ"
    CAPE = "CAPE"
    PANAMA = "PANAMA"
    DIRECT = "DIRECT"


class LifecycleStage(StrEnum):
    """Container ocean lifecycle stage from booking through final delivery."""

    S0_BOOKED = "S0_BOOKED"
    S1_GATE_IN = "S1_GATE_IN"
    S2_LOADED_POL = "S2_LOADED_POL"
    S3_IN_TRANSIT = "S3_IN_TRANSIT"
    S4_TRANSSHIPMENT = "S4_TRANSSHIPMENT"
    S5_ARRIVED_POD = "S5_ARRIVED_POD"
    S6_DISCHARGED_POD = "S6_DISCHARGED_POD"
    S7_GATE_OUT = "S7_GATE_OUT"
    S8_DELIVERED = "S8_DELIVERED"


class ContainerInput(BaseModel):
    """Normalized shipment/container record loaded from Snowflake, files, or synthetic data."""

    shipment_ref: str
    container_id: str | None = None
    carrier_scac: str
    vessel_imo: str | None = None
    vessel_name: str | None = None
    voyage_number: str | None = None
    pol_locode: str
    pod_locode: str
    transshipment_ports: list[str] = Field(default_factory=list)
    final_dc_code: str | None = None
    route_regime: RouteRegime = RouteRegime.DIRECT
    stage: LifecycleStage = LifecycleStage.S3_IN_TRANSIT
    tracking_fidelity: TrackingFidelity = TrackingFidelity.CONTAINER_LIVE
    po_ship_date_utc: datetime | None = None
    gate_in_utc: datetime | None = None
    etd_utc: datetime | None = None
    atd_utc: datetime | None = None
    system_eta_utc: datetime
    system_eta_milestone: MilestoneScope = MilestoneScope.VESSEL_POD_BERTH
    carrier_eta_utc: datetime | None = None
    carrier_eta_milestone: MilestoneScope = MilestoneScope.VESSEL_POD_BERTH
    pod_timezone: str = "UTC"
    equipment_type: str = "40HC"
    criticality_tier: str = "STANDARD"
    cargo_value_usd: float = Field(default=85_000.0, ge=0.0)
    stockout_date: date | None = None
    free_days_demurrage: int = Field(default=5, ge=0)
    free_days_detention: int = Field(default=7, ge=0)
    free_day_calendar: Literal["CALENDAR", "WORKING"] = "CALENDAR"
    combined_dnd: bool = False
    pod_arrival_actual_utc: datetime | None = None
    pod_discharge_actual_utc: datetime | None = None
    ts_connection_margin_hours: float | None = None
    inland_dray_days: float = Field(default=3.0, ge=0.0)
    notes: str = ""
    events: list[DCSAEvent] = Field(default_factory=list)


class VesselInput(BaseModel):
    """Static vessel metadata for speed baselines and rotation validation."""

    imo: str
    mmsi: str | None = None
    vessel_name: str
    carrier_scac: str = ""
    service_code: str | None = None
    design_speed_kn: float = 17.5
    teu_capacity: int = 14_000
    rotation_ports: list[str] = Field(default_factory=list)


class LaneStdLT(BaseModel):
    """ERP standard lead-time baseline per (POL, POD, carrier, route regime)."""

    pol_locode: str
    pod_locode: str
    carrier_scac: str
    route_regime: RouteRegime = RouteRegime.DIRECT
    std_lt_op_days: float = Field(gt=0.0)
    std_lt_buf_days: float = Field(default=4.0, ge=0.0)
    pod_dwell_days: float = Field(default=3.5, ge=0.0)
    inland_dray_days: float = Field(default=3.0, ge=0.0)
    effective_from: date | None = None
    notes: str = ""


class HistoricalShipment(BaseModel):
    """Completed ocean shipment used for 4-Quadrant lane analytics and Std-LT calibration."""

    shipment_ref: str
    container_id: str | None = None
    pol_locode: str
    pod_locode: str
    carrier_scac: str
    route_regime: RouteRegime
    atd_utc: datetime
    ata_pod_utc: datetime
    system_eta_utc: datetime
    actual_transit_days: float
    pod_dwell_days: float = 3.0
    transshipped: bool = False
    ts_rolled: bool = False
    dnd_breached: bool = False
    dnd_cost_usd: float = 0.0


class VesselPosition(BaseModel):
    """Latest AIS or sea-lane interpolated vessel telemetry snapshot."""

    imo: str
    mmsi: str | None = None
    vessel_name: str
    lat: float
    lon: float
    sog_kn: float
    cog_deg: float
    expected_sog_kn: float = 16.5
    nav_status: str = "Under way using engine"
    telemetry_mode: TelemetryMode = TelemetryMode.LIVE_COASTAL_AIS
    fix_age_hours: float = 0.5
    raw_destination: str | None = None
    route_regime: RouteRegime = RouteRegime.DIRECT
    last_updated_utc: datetime | None = None


class ChokepointSignal(BaseModel):
    """Live or cached maritime chokepoint disruption indicator."""

    id: str
    name: str
    lat: float
    lon: float
    radius_km: float = 250.0
    status: Literal["NORMAL", "ELEVATED", "CRITICAL"] = "NORMAL"
    disruption_score: float = 0.0
    transit_change_pct: float = 0.0
    avg_delay_days: float = 0.0
    summary: str = ""
    source: str = "mock_live"
    data_as_of: datetime | None = None


class PortCongestion(BaseModel):
    """Port anchorage waiting time, queue count, and container yard dwell."""

    locode: str
    name: str
    lat: float
    lon: float
    anchorage_wait_days: float = 0.5
    vessels_waiting: int = 0
    congestion_index: float = 0.0
    trend: Literal["IMPROVING", "STABLE", "WORSENING"] = "STABLE"
    pod_dwell_days: float = 3.0
    source: str = "mock_live"
    data_as_of: datetime | None = None


class WeatherAlert(BaseModel):
    """Tropical cyclone or severe ocean weather warning zone."""

    id: str
    name: str
    lat: float
    lon: float
    radius_km: float = 400.0
    severity: Literal["ADVISORY", "WATCH", "WARNING", "EXTREME"] = "ADVISORY"
    max_wave_m: float = 4.0
    max_wind_kn: float = 35.0
    summary: str = ""
    source: str = "noaa_nhc"


class EtaSlipPoint(BaseModel):
    """Single daily snapshot on the 14-day ETA slip history curve."""

    date: str
    system_eta: str
    carrier_eta: str | None = None
    ais_eta: str | None = None
    expected_p50: str | None = None
    diff_vs_sys_days: float = 0.0


class MultiClockETA(BaseModel):
    """Reconciled 5-Clock ETA output aligned at both POD berth and target milestone."""

    target_milestone: MilestoneScope = MilestoneScope.VESSEL_POD_BERTH
    anchor_type: str = "ATD"
    anchor_utc: datetime | None = None
    system_eta_pod_utc: datetime
    std_lt_eta_pod_utc: datetime
    carrier_eta_pod_utc: datetime | None = None
    ais_eta_pod_utc: datetime | None = None
    expected_p50_pod_utc: datetime
    expected_p80_pod_utc: datetime
    expected_p90_pod_utc: datetime
    system_eta_target_utc: datetime
    std_lt_eta_target_utc: datetime
    carrier_eta_target_utc: datetime | None = None
    ais_eta_target_utc: datetime | None = None
    expected_p50_target_utc: datetime
    expected_p80_target_utc: datetime
    expected_p90_target_utc: datetime
    diff_exp_vs_sys_days: float = 0.0
    diff_car_vs_sys_days: float | None = None
    diff_ais_vs_sys_days: float | None = None
    diff_vs_std_lt_days: float = 0.0
    buffer_remaining_days: float = 0.0
    pace_status: PaceStatus = PaceStatus.ON_PACE
    pace_delta_days: float = 0.0
    silent_slip: bool = False
    silent_slip_reason: str | None = None
    possible_ts_detach: bool = False
    rotation_unknown: bool = False
    ais_confidence: float = 0.8
    expected_pos_lat: float = 0.0
    expected_pos_lon: float = 0.0
    actual_pos_lat: float = 0.0
    actual_pos_lon: float = 0.0
    progress_pct: float = 0.0
    expected_progress_pct: float = 0.0
    remaining_nm: float = 0.0
    total_nm: float = 0.0
    slip_history: list[EtaSlipPoint] = Field(default_factory=list)


class RiskDriver(BaseModel):
    """Explainable factor contribution to Soft-Veto risk scoring."""

    code: str
    label: str
    raw_score: float
    weight: float
    base_pts: float
    veto_pts: float = 0.0
    contribution_pts: float
    detail: str = ""


class DndExposure(BaseModel):
    """Demurrage, Detention, and Port Storage free-time burn and cost exposure."""

    currency: str = "USD"
    free_days_total: int = 5
    free_days_used: float = 0.0
    free_days_remaining: float = 5.0
    calendar_mode: Literal["CALENDAR", "WORKING"] = "CALENDAR"
    combined_dnd: bool = False
    projected_demurrage_days: float = 0.0
    projected_detention_days: float = 0.0
    demurrage_usd: float = 0.0
    detention_usd: float = 0.0
    port_storage_usd: float = 0.0
    total_exposure_usd: float = 0.0
    daily_burn_rate_usd: float = 0.0
    at_risk: bool = False
    holidays_excluded: list[str] = Field(default_factory=list)


class RiskResult(BaseModel):
    """Soft-Veto risk score, impact-weighted priority, D&D exposure, and playbooks."""

    total_score: float = 0.0
    band: Literal["LOW", "MODERATE", "HIGH", "CRITICAL"] = "LOW"
    priority_score: float = 0.0
    drivers: list[RiskDriver] = Field(default_factory=list)
    dnd: DndExposure = Field(default_factory=DndExposure)
    playbooks: list[str] = Field(default_factory=list)


class TrackedContainer(BaseModel):
    """Fully enriched container record ready for UI rendering and reporting."""

    input: ContainerInput
    vessel: VesselPosition | None = None
    eta: MultiClockETA
    risk: RiskResult
    route_coords: list[list[float]] = Field(default_factory=list)
    ghost_route_coords: list[list[float]] = Field(default_factory=list)
    completed_coords: list[list[float]] = Field(default_factory=list)
    remaining_coords: list[list[float]] = Field(default_factory=list)
    chokepoints_crossed: list[str] = Field(default_factory=list)
    diversion_extra_nm: float = 0.0
    diversion_extra_days: float = 0.0
    journey_legs: list[JourneyLeg] = Field(default_factory=list)


class VesselGroup(BaseModel):
    """Vessel-level aggregation of containers aboard the same mother vessel."""

    imo: str
    vessel_name: str
    carrier_scac: str
    lat: float
    lon: float
    expected_lat: float
    expected_lon: float
    sog_kn: float
    expected_sog_kn: float
    cog_deg: float
    telemetry_mode: TelemetryMode
    pace_status: PaceStatus
    worst_diff_vs_sys_days: float
    avg_diff_vs_sys_days: float = 0.0
    max_risk_score: float = 0.0
    container_count: int
    container_refs: list[str] = Field(default_factory=list)
    route_regime: RouteRegime
    completed_coords: list[list[float]] = Field(default_factory=list)
    remaining_coords: list[list[float]] = Field(default_factory=list)
    ghost_route_coords: list[list[float]] = Field(default_factory=list)
    pol_locode: str
    pod_locode: str
    fix_age_hours: float
    next_chokepoint: str | None = None
    silent_slip: bool = False
    diversion_extra_nm: float = 0.0
    diversion_extra_days: float = 0.0


# Re-export analytics & payload models so callers importing from domain.py get full coverage.
from container_tracker.models.analytics import (  # noqa: E402
    ArrivalWave,
    CalibrationRecommendation,
    CarrierScorecard,
    ChangeItem,
    ChangeLogSnapshot,
    ControlTowerPayload,
    FleetKPIs,
    JourneyLeg,
    LaneMetrics,
    WhatIfShock,
)

TrackedContainer.model_rebuild()
ControlTowerPayload.model_rebuild()

__all__ = [
    "ArrivalWave", "CalibrationRecommendation", "CarrierScorecard", "ChangeItem",
    "ChangeLogSnapshot", "ChokepointSignal", "ContainerInput", "ControlTowerPayload",
    "DndExposure", "EtaSlipPoint", "FleetKPIs", "HistoricalShipment", "JourneyLeg",
    "LaneMetrics", "LaneStdLT", "LifecycleStage", "MilestoneScope", "MultiClockETA",
    "PaceStatus", "PortCongestion", "RiskDriver", "RiskResult", "RouteRegime",
    "TrackedContainer", "VesselGroup", "VesselInput", "VesselPosition",
    "WeatherAlert", "WhatIfShock",
]
