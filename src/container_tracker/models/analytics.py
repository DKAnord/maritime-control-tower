"""Lane analytics, calibration, fleet KPI, and top-level control tower payload models."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from container_tracker.models.dcsa import AdapterHealth
from container_tracker.models.domain import (
    ChokepointSignal,
    PortCongestion,
    RouteRegime,
    TrackedContainer,
    VesselGroup,
    WeatherAlert,
)


class LaneMetrics(BaseModel):
    """Regime-stratified lane performance KPIs and 4-Quadrant classification."""

    lane_id: str
    pol_locode: str
    pod_locode: str
    carrier_scac: str
    route_regime: RouteRegime
    sample_size: int
    otr_pm1_pct: float
    otr_pm2_pct: float
    p10_days: float
    p50_days: float
    p80_days: float
    p90_days: float
    std_lt_op_days: float
    std_lt_buf_days: float
    std_lt_bias_days: float
    tail_ratio: float
    ts_roll_rate_pct: float
    pod_dwell_p50: float
    dd_breach_rate_pct: float
    quadrant: Literal[
        "CALIBRATED",
        "CONSISTENTLY_SLOW",
        "VOLATILE",
        "BROKEN_LANE",
        "INSUFFICIENT_DATA",
    ]
    verdict: str
    recommended_op_days: float | None = None
    recommended_buf_days: float | None = None


class CalibrationRecommendation(BaseModel):
    """Auditable ERP Standard Lead-Time calibration recommendation."""

    pol_locode: str
    pod_locode: str
    carrier_scac: str
    route_regime: RouteRegime
    sample_size: int
    current_op_days: float
    current_buf_days: float
    observed_p50_days: float
    observed_p80_days: float
    observed_p90_days: float
    std_lt_bias_days: float
    recommended_op_days: float | None = None
    recommended_buf_days: float | None = None
    delta_op_days: float = 0.0
    delta_buf_days: float = 0.0
    status: Literal[
        "CALIBRATED",
        "INCREASE_STD_LT",
        "DECREASE_STD_LT",
        "WIDEN_BUFFER",
        "INSUFFICIENT_DATA",
    ]
    rationale: str = ""


class FleetKPIs(BaseModel):
    """Top-level fleet health counters for the WorldMonitor Command Bar."""

    total_containers: int = 0
    total_vessels: int = 0
    faster_count: int = 0
    on_pace_count: int = 0
    slower_count: int = 0
    lagging_count: int = 0
    silent_slip_count: int = 0
    avg_diff_vs_sys_days: float = 0.0
    total_dnd_exposure_usd: float = 0.0
    congested_ports_count: int = 0
    active_chokepoint_alerts: int = 0
    critical_risk_count: int = 0


class ArrivalWave(BaseModel):
    """POD arrival-wave aggregation and 48h bunching crunch risk indicator."""

    pod_locode: str
    pod_name: str
    date: str
    container_count: int
    vessel_count: int
    is_crunch: bool = False
    crunch_severity: Literal["NORMAL", "ELEVATED", "CRUNCH"] = "NORMAL"
    estimated_extra_dd_usd: float = 0.0
    container_refs: list[str] = Field(default_factory=list)


class CarrierScorecard(BaseModel):
    """Head-to-head ocean carrier reliability, pace, D&D burn, and grade."""

    carrier_scac: str
    carrier_name: str
    active_containers: int = 0
    completed_shipments: int = 0
    reliability_pm2_pct: float = 0.0
    avg_diff_vs_sys_days: float = 0.0
    silent_slip_rate_pct: float = 0.0
    faster_rate_pct: float = 0.0
    total_dnd_usd: float = 0.0
    avg_risk_score: float = 0.0
    grade: Literal["A", "B", "C", "D"] = "B"


class WhatIfShock(BaseModel):
    """Interactive What-If scenario perturbation parameters."""

    speed_delta_kn: float = 0.0
    pod_congestion_extra_days: float = 0.0
    free_time_delta_days: int = 0
    chokepoint_extra_days: float = 0.0


class ChangeItem(BaseModel):
    """Single container schedule, regime, silent-slip, or D&D delta since a baseline date."""

    container_id: str
    shipment_ref: str
    lane: str
    carrier_scac: str
    vessel_name: str
    change_type: Literal[
        "SLIPPED",
        "SPED_UP",
        "REGIME_SWITCH",
        "NEW_SILENT_SLIP",
        "NEW_DND_BURN",
    ]
    prev_diff_days: float
    curr_diff_days: float
    delta_days: float
    prev_eta: str
    curr_eta: str
    summary: str


class ChangeLogSnapshot(BaseModel):
    """Fleet-wide 'What Changed Since <Date>' diff snapshot."""

    since_date: str
    label: str
    slipped_count: int = 0
    sped_up_count: int = 0
    regime_switched_count: int = 0
    new_silent_slips: int = 0
    new_dnd_entries: int = 0
    avg_diff_delta_days: float = 0.0
    items: list[ChangeItem] = Field(default_factory=list)


class JourneyLeg(BaseModel):
    """Single leg in a container's door-to-door journey stamp bar."""

    leg_key: str
    label: str
    location: str
    status: Literal["DONE", "ACTIVE", "UPCOMING"]
    actual_or_est_days: float
    std_days: float
    variance_days: float


class ControlTowerPayload(BaseModel):
    """Complete serialized payload consumed by the HTML UI, CLI, and Streamlit app."""

    generated_at_utc: datetime
    source_mode: str = "synthetic"
    scenario_name: str = "baseline"
    kpis: FleetKPIs
    containers: list[TrackedContainer] = Field(default_factory=list)
    vessels: list[VesselGroup] = Field(default_factory=list)
    lanes: list[LaneMetrics] = Field(default_factory=list)
    calibrations: list[CalibrationRecommendation] = Field(default_factory=list)
    chokepoints: list[ChokepointSignal] = Field(default_factory=list)
    port_congestions: list[PortCongestion] = Field(default_factory=list)
    weather_alerts: list[WeatherAlert] = Field(default_factory=list)
    adapters_health: list[AdapterHealth] = Field(default_factory=list)
    ticker_events: list[dict[str, Any]] = Field(default_factory=list)
    arrival_waves: list[ArrivalWave] = Field(default_factory=list)
    carrier_scorecards: list[CarrierScorecard] = Field(default_factory=list)
    active_shock: WhatIfShock = Field(default_factory=WhatIfShock)
    available_since_dates: list[str] = Field(default_factory=list)
    default_since_date: str | None = None
    change_logs: dict[str, ChangeLogSnapshot] = Field(default_factory=dict)
