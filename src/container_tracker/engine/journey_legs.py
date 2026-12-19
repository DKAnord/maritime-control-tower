"""Door-to-door leg-by-leg journey decomposition for the Container Journey Stamp Bar."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from container_tracker.models.analytics import JourneyLeg
from container_tracker.models.domain import LaneStdLT, LifecycleStage, TrackedContainer

LegStatus = Literal["DONE", "ACTIVE", "UPCOMING"]

DEFAULT_PRE_CARRIAGE_DAYS = 2.5
DEFAULT_SINGLE_HUB_TS_DAYS = 2.0
DEFAULT_MULTI_HUB_TS_DAYS = 3.0
DEFAULT_POD_DWELL_DAYS = 3.5
DEFAULT_INLAND_DRAY_DAYS = 3.0


def _days_between(later: datetime, earlier: datetime) -> float:
    a = later.replace(tzinfo=UTC) if later.tzinfo is None else later.astimezone(UTC)
    b = earlier.replace(tzinfo=UTC) if earlier.tzinfo is None else earlier.astimezone(UTC)
    return (a - b).total_seconds() / 86_400.0


def _make_leg(
    leg_key: str,
    label: str,
    location: str,
    status: LegStatus,
    actual_or_est_days: float,
    std_days: float,
) -> JourneyLeg:
    actual, std = round(max(0.5, actual_or_est_days), 1), round(max(0.5, std_days), 1)
    return JourneyLeg(
        leg_key=leg_key,
        label=label,
        location=location,
        status=status,
        actual_or_est_days=actual,
        std_days=std,
        variance_days=round(actual - std, 1),
    )


def _stage_statuses(
    stage: LifecycleStage, *, has_ts: bool, has_dc: bool, progress_pct: float
) -> dict[str, LegStatus]:
    """Map container lifecycle stage and transit progress onto per-leg statuses."""
    keys = ["pol_gate", "ocean_main"]
    if has_ts:
        keys.extend(["hub_ts", "ocean_feeder"])
    keys.append("pod_terminal")
    if has_dc:
        keys.append("inland_dc")

    if stage == LifecycleStage.S8_DELIVERED:
        return dict.fromkeys(keys, "DONE")

    if stage in (LifecycleStage.S0_BOOKED, LifecycleStage.S1_GATE_IN, LifecycleStage.S2_LOADED_POL):
        active_key = "pol_gate"
    elif stage == LifecycleStage.S3_IN_TRANSIT:
        active_key = "ocean_feeder" if (has_ts and progress_pct >= 72.0) else "ocean_main"
    elif stage == LifecycleStage.S4_TRANSSHIPMENT:
        active_key = "hub_ts" if has_ts else "ocean_main"
    elif stage in (LifecycleStage.S5_ARRIVED_POD, LifecycleStage.S6_DISCHARGED_POD):
        active_key = "pod_terminal"
    elif stage == LifecycleStage.S7_GATE_OUT:
        active_key = "inland_dc" if has_dc else "pod_terminal"
    else:
        active_key = "ocean_main"

    active_idx = keys.index(active_key)
    return {
        key: ("DONE" if idx < active_idx else ("ACTIVE" if idx == active_idx else "UPCOMING"))
        for idx, key in enumerate(keys)
    }


def _estimate_pod_dwell(container: TrackedContainer, std_dwell: float) -> float:
    dnd = container.risk.dnd
    if container.input.stage in (
        LifecycleStage.S6_DISCHARGED_POD,
        LifecycleStage.S7_GATE_OUT,
        LifecycleStage.S8_DELIVERED,
    ):
        return round(max(std_dwell, dnd.free_days_used + max(0.0, dnd.projected_demurrage_days)), 1)
    cong = next((d for d in container.risk.drivers if d.code == "PORT_CONGESTION"), None)
    if cong is not None and cong.raw_score >= 45.0:
        return round(std_dwell + round((cong.raw_score - 35.0) / 22.0, 1), 1)
    return round(std_dwell, 1)


def _estimate_ts_days(container: TrackedContainer, std_ts: float) -> float:
    margin = container.input.ts_connection_margin_hours
    if margin is not None:
        if margin < 18.0:
            return round(std_ts + 4.5, 1)
        if margin < 36.0:
            return round(std_ts + 1.8, 1)
    if container.eta.possible_ts_detach:
        return round(std_ts + 3.5, 1)
    if container.input.stage == LifecycleStage.S4_TRANSSHIPMENT and container.eta.diff_exp_vs_sys_days > 1.0:
        return round(std_ts + min(4.0, container.eta.diff_exp_vs_sys_days * 0.6), 1)
    return round(std_ts, 1)


def compute_journey_legs(
    container: TrackedContainer,
    std_lt: LaneStdLT | None = None,
) -> list[JourneyLeg]:
    """Decompose a tracked container's door-to-door journey into 4–6 authentic legs."""
    inp, eta = container.input, container.eta
    ts_ports = [p.strip().upper() for p in inp.transshipment_ports if p and p.strip()]
    has_ts = bool(ts_ports)
    has_dc = bool(inp.final_dc_code and inp.final_dc_code.strip())
    statuses = _stage_statuses(inp.stage, has_ts=has_ts, has_dc=has_dc, progress_pct=eta.progress_pct)

    # 1. Origin / POL gate-in & export handling
    std_pre = DEFAULT_PRE_CARRIAGE_DAYS
    if inp.gate_in_utc is not None and inp.atd_utc is not None:
        est_pre = max(1.0, min(10.0, _days_between(inp.atd_utc, inp.gate_in_utc)))
    elif inp.po_ship_date_utc is not None and inp.atd_utc is not None:
        est_pre = max(1.0, min(12.0, _days_between(inp.atd_utc, inp.po_ship_date_utc)))
    else:
        est_pre = std_pre

    # 2-4. Ocean mainline + optional Hub T/S & Feeder
    std_ts = (DEFAULT_MULTI_HUB_TS_DAYS if len(ts_ports) > 1 else DEFAULT_SINGLE_HUB_TS_DAYS) if has_ts else 0.0
    est_ts = _estimate_ts_days(container, std_ts) if has_ts else 0.0
    std_op = std_lt.std_lt_op_days if std_lt is not None else max(7.0, round(eta.total_nm / (24.0 * 14.5) + std_ts, 1))
    std_sea = max(4.0, round(std_op - std_ts, 1))
    anchor_pre_off = 2.0 if eta.anchor_type == "GATE_IN" else (4.0 if eta.anchor_type == "PO_SHIP" else 0.0)
    est_sea = (
        max(3.0, round(_days_between(eta.expected_p50_pod_utc, eta.anchor_utc) - anchor_pre_off - est_ts, 1))
        if eta.anchor_utc is not None
        else max(3.0, round(std_sea + eta.diff_vs_std_lt_days - (est_ts - std_ts), 1))
    )

    pol_u, pod_u = inp.pol_locode.upper(), inp.pod_locode.upper()
    legs = [_make_leg("pol_gate", "Origin / POL", pol_u, statuses["pol_gate"], est_pre, std_pre)]

    if has_ts:
        std_feeder = round(min(7.5, max(1.0, std_sea * 0.25)), 1)
        std_main = round(max(1.0, std_sea - std_feeder), 1)
        sea_var = est_sea - std_sea
        legs.extend([
            _make_leg("ocean_main", "Ocean Transit", f"{pol_u}→{ts_ports[0]}", statuses["ocean_main"], max(2.5, std_main + sea_var * 0.8), std_main),
            _make_leg("hub_ts", "Hub T/S", " / ".join(ts_ports), statuses["hub_ts"], est_ts, std_ts),
            _make_leg("ocean_feeder", "Feeder / Relay", f"{ts_ports[-1]}→{pod_u}", statuses["ocean_feeder"], max(2.0, std_feeder + sea_var * 0.2), std_feeder),
        ])
    else:
        legs.append(_make_leg("ocean_main", "Ocean Transit", f"{pol_u}→{pod_u}", statuses["ocean_main"], est_sea, std_sea))

    # 5. Terminal & Customs at POD
    std_dwell = round(std_lt.pod_dwell_days if std_lt is not None else DEFAULT_POD_DWELL_DAYS, 1)
    legs.append(
        _make_leg("pod_terminal", "Terminal & Customs", pod_u, statuses["pod_terminal"], _estimate_pod_dwell(container, std_dwell), std_dwell)
    )

    # 6. Inland to Final DC (when final_dc_code is set)
    if has_dc and inp.final_dc_code:
        std_inland = round(
            std_lt.inland_dray_days if std_lt is not None else (inp.inland_dray_days or DEFAULT_INLAND_DRAY_DAYS),
            1,
        )
        est_inland = round(max(1.0, inp.inland_dray_days or std_inland), 1)
        legs.append(
            _make_leg("inland_dc", "Inland to DC", inp.final_dc_code.strip().upper(), statuses["inland_dc"], est_inland, std_inland)
        )

    return legs


__all__ = ["compute_journey_legs"]
