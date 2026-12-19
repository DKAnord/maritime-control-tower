"""Explainable 7-factor Soft-Veto Risk Scorer, Priority Engine, and Playbook Generator.

Formula:
    R_total = clip(0.65 * sum(w_norm_j * r_j) + 0.35 * max(r_j), 0, 100)
The `0.35 * max` veto boost is surfaced explicitly as `veto_pts` on the top driver
so visible driver `contribution_pts` sum exactly to `total_score`.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Literal

from container_tracker.engine.danish_holidays import to_local_date
from container_tracker.engine.sea_router import (
    load_port_catalog,
    normalize_regime,
    route_intersects_point,
)
from container_tracker.engine.tariffs import CarrierTariff, compute_container_dnd
from container_tracker.models.dcsa import TelemetryMode, TrackingFidelity
from container_tracker.models.domain import (
    ChokepointSignal,
    ContainerInput,
    DndExposure,
    LaneMetrics,
    LifecycleStage,
    MultiClockETA,
    PortCongestion,
    RiskDriver,
    RiskResult,
    VesselPosition,
    WeatherAlert,
)

RiskBand = Literal["LOW", "MODERATE", "HIGH", "CRITICAL"]
_TIER_WEIGHTS = {"CRITICAL": 1.0, "HIGH": 0.75, "STANDARD": 0.45, "LOW": 0.20}
_BASE_WEIGHTS: dict[str, tuple[str, float]] = {
    "AIS_BEHAVIOR": ("AIS & Vessel Behavior", 0.18),
    "PORT_CONGESTION": ("Port Congestion", 0.18),
    "CHOKEPOINT_RISK": ("Chokepoint / Geopolitical", 0.14),
    "WEATHER_RISK": ("Weather / Cyclone", 0.10),
    "TS_WINDOW": ("T/S Connection Window", 0.14),
    "SCHEDULE_SLIP": ("Schedule / Slip Velocity", 0.12),
    "DND_COUNTDOWN": ("D&D Free-Time Burn", 0.14),
}


def _clip(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return min(hi, max(lo, value))


def _risk_band(score: float) -> RiskBand:
    if score >= 75.0:
        return "CRITICAL"
    if score >= 50.0:
        return "HIGH"
    return "MODERATE" if score >= 25.0 else "LOW"


def _score_ais_behavior(
    container: ContainerInput, eta: MultiClockETA, vessel: VesselPosition | None
) -> tuple[float, str]:
    score = 0.0
    notes: list[str] = []
    if eta.silent_slip:
        score = max(score, _clip(55.0 + max(0.0, eta.diff_exp_vs_sys_days) * 4.5, 55.0, 88.0))
        notes.append(eta.silent_slip_reason or "Silent slip detected")
    if vessel is not None:
        if vessel.telemetry_mode == TelemetryMode.SPOOF_SUSPECT or vessel.sog_kn > 30.0:
            score = max(score, 62.0)
            notes.append(f"AIS spoof suspect ({vessel.sog_kn:.1f} kn)")
        elif vessel.telemetry_mode == TelemetryMode.STALE_DARK or vessel.fix_age_hours > 72.0:
            score += 42.0
            notes.append(f"Dark/stale AIS ({vessel.fix_age_hours:.0f}h old)")
        if vessel.sog_kn < 3.0 and container.stage == LifecycleStage.S3_IN_TRANSIT:
            score += 50.0
            notes.append(f"Drifting at {vessel.sog_kn:.1f} kn")
        elif vessel.expected_sog_kn > 0 and vessel.sog_kn < 0.75 * vessel.expected_sog_kn:
            score += 35.0
            notes.append(f"Slow steaming ({vessel.sog_kn:.1f} vs {vessel.expected_sog_kn:.1f} kn)")
    if (
        normalize_regime(vessel.route_regime if vessel else container.route_regime) == "CAPE"
        and eta.diff_exp_vs_sys_days > 4.0
    ):
        score = max(score, 68.0)
        notes.append("Unpriced Cape of Good Hope diversion")
    if eta.possible_ts_detach:
        score = max(score, 48.0)
        notes.append("Possible T/S vessel detach — verify feeder IMO")
    return _clip(score), "; ".join(notes) if notes else "Normal vessel speed and telemetry"


def _score_port_congestion(
    container: ContainerInput, port_congestion: PortCongestion | None
) -> tuple[float, str]:
    if port_congestion is None:
        default_wait = float(
            load_port_catalog().get(container.pod_locode.upper(), {}).get("default_anchorage_wait_days", 1.0)
        )
        return _clip(100.0 * (default_wait - 0.5) / 5.0), f"Baseline POD wait ~{default_wait:.1f}d at {container.pod_locode}"

    wait = port_congestion.anchorage_wait_days
    raw = 100.0 * _clip((wait - 0.5) / 5.0, 0.0, 1.0)
    if port_congestion.trend == "WORSENING":
        raw += 15.0
    if port_congestion.congestion_index >= 75.0:
        raw += 12.0
    detail = f"{port_congestion.locode}: {wait:.1f}d wait, {port_congestion.vessels_waiting} queued ({port_congestion.trend.lower()})"
    return _clip(raw), detail


def _score_chokepoint(
    container: ContainerInput,
    vessel: VesselPosition | None,
    remaining_coords: list[tuple[float, float]],
    chokepoints: list[ChokepointSignal],
) -> tuple[float, str]:
    hits = [cp for cp in chokepoints if remaining_coords and route_intersects_point(remaining_coords, cp.lat, cp.lon, cp.radius_km)]
    if not hits:
        return 0.0, "Remaining track clear of disrupted chokepoints"
    worst = max(hits, key=lambda c: c.disruption_score)
    score = worst.disruption_score
    if normalize_regime(vessel.route_regime if vessel else container.route_regime) == "CAPE" and worst.id in ("suez", "bab_el_mandeb"):
        score *= 0.45
    return _clip(score), f"{worst.name} ({worst.status}): score {worst.disruption_score:.0f}, transits {worst.transit_change_pct:+.0f}%"


def _score_weather(
    remaining_coords: list[tuple[float, float]], weather_alerts: list[WeatherAlert]
) -> tuple[float, str]:
    hits = [wx for wx in weather_alerts if remaining_coords and route_intersects_point(remaining_coords, wx.lat, wx.lon, wx.radius_km)]
    if not hits:
        return 0.0, "Clear marine weather corridor"
    sev_scores = {"EXTREME": 92.0, "WARNING": 78.0, "WATCH": 52.0, "ADVISORY": 30.0}
    worst = max(hits, key=lambda w: sev_scores.get(w.severity, 30.0))
    raw = sev_scores.get(worst.severity, 30.0)
    if worst.max_wave_m > 8.0:
        raw = max(raw, 78.0)
    elif worst.max_wave_m > 6.0:
        raw = max(raw, 48.0)
    if worst.max_wind_kn > 40.0:
        raw = max(raw, 38.0)
    return _clip(raw), f"{worst.name} ({worst.severity}): {worst.max_wind_kn:.0f} kn, {worst.max_wave_m:.1f}m waves"


def _score_ts_window(container: ContainerInput, eta: MultiClockETA) -> tuple[float, str]:
    margin = container.ts_connection_margin_hours
    raw, detail = 0.0, "Direct sailing (no transshipment)"
    if margin is not None:
        if margin < 18.0:
            raw, detail = 90.0, f"Critical T/S margin: {margin:.0f}h (<18h cutoff)"
        elif margin < 36.0:
            raw, detail = 65.0, f"Tight T/S margin: {margin:.0f}h (18–36h)"
        elif margin < 72.0:
            raw, detail = 30.0, f"Moderate T/S margin: {margin:.0f}h"
        else:
            raw, detail = 10.0, f"Healthy T/S margin: {margin:.0f}h"
    elif container.stage == LifecycleStage.S4_TRANSSHIPMENT:
        raw = 78.0 if eta.diff_exp_vs_sys_days > 2.0 else 42.0
        detail = f"At transshipment hub ({', '.join(container.transshipment_ports) or 'T/S'})"
    elif container.transshipment_ports:
        raw, detail = 18.0, f"Scheduled T/S via {', '.join(container.transshipment_ports)}"
    if eta.possible_ts_detach:
        raw, detail = max(raw, 76.0), "Possible T/S detach detected — confirm onward feeder"
    return _clip(raw), detail


def _score_schedule_slip(eta: MultiClockETA, lane_metrics: LaneMetrics | None) -> tuple[float, str]:
    raw, notes = 0.0, []
    if eta.diff_exp_vs_sys_days > 5.0:
        raw += 52.0
        notes.append(f"ETA slip +{eta.diff_exp_vs_sys_days:.1f}d vs ERP")
    elif eta.diff_exp_vs_sys_days > 3.0:
        raw += 36.0
        notes.append(f"ETA slip +{eta.diff_exp_vs_sys_days:.1f}d vs ERP")
    elif eta.diff_exp_vs_sys_days > 1.5:
        raw += 18.0
        notes.append(f"Moderate slip +{eta.diff_exp_vs_sys_days:.1f}d vs ERP")
    if len(eta.slip_history) >= 3:
        pushbacks = sum(1 for a, b in zip(eta.slip_history[:-1], eta.slip_history[1:], strict=True) if b.diff_vs_sys_days - a.diff_vs_sys_days >= 0.4)
        if pushbacks >= 2:
            raw += 28.0
            notes.append(f"{pushbacks} recent schedule pushbacks")
    if lane_metrics is not None and lane_metrics.sample_size >= 5 and lane_metrics.otr_pm2_pct < 50.0:
        raw += 24.0
        notes.append(f"Low lane reliability (OTR ±2d {lane_metrics.otr_pm2_pct:.0f}%)")
    return _clip(raw), "; ".join(notes) if notes else "Schedule tracking within tolerance"


def _score_dnd(container: ContainerInput, dnd: DndExposure) -> tuple[float, str]:
    mult = 1.25 if ("RF" in container.equipment_type.upper() or "RH" in container.equipment_type.upper()) else 1.0
    if container.stage in (LifecycleStage.S6_DISCHARGED_POD, LifecycleStage.S7_GATE_OUT):
        rem = dnd.free_days_remaining
        raw = 96.0 if rem <= 0 else 85.0 if rem <= 1 else 60.0 if rem <= 2 else 35.0 if rem <= 3 else max(0.0, 20.0 - 4.0 * rem)
        return _clip(raw * mult), f"{rem:+.1f}d free time left (${dnd.total_exposure_usd:,.0f} exposure, ${dnd.daily_burn_rate_usd:,.0f}/d)"
    if dnd.total_exposure_usd > 0.0:
        return _clip(min(72.0, (dnd.total_exposure_usd / 25.0) * mult)), f"Projected POD D&D exposure ${dnd.total_exposure_usd:,.0f}"
    return 0.0, f"{dnd.free_days_total}d free time intact"


def _active_factors_for_stage(container: ContainerInput, dnd: DndExposure) -> set[str]:
    s = container.stage
    has_ts = bool(container.transshipment_ports or container.ts_connection_margin_hours is not None)
    if s in (LifecycleStage.S0_BOOKED, LifecycleStage.S1_GATE_IN):
        return {"CHOKEPOINT_RISK", "SCHEDULE_SLIP"}
    if s == LifecycleStage.S2_LOADED_POL:
        return {"PORT_CONGESTION", "CHOKEPOINT_RISK", "SCHEDULE_SLIP"}
    if s == LifecycleStage.S3_IN_TRANSIT:
        active = {"AIS_BEHAVIOR", "PORT_CONGESTION", "CHOKEPOINT_RISK", "WEATHER_RISK", "SCHEDULE_SLIP"}
        if has_ts:
            active.add("TS_WINDOW")
        if dnd.total_exposure_usd > 0.0:
            active.add("DND_COUNTDOWN")
        return active
    if s == LifecycleStage.S4_TRANSSHIPMENT:
        return {"AIS_BEHAVIOR", "PORT_CONGESTION", "CHOKEPOINT_RISK", "TS_WINDOW", "SCHEDULE_SLIP"}
    if s == LifecycleStage.S5_ARRIVED_POD:
        return {"PORT_CONGESTION", "SCHEDULE_SLIP", "DND_COUNTDOWN"}
    if s in (LifecycleStage.S6_DISCHARGED_POD, LifecycleStage.S7_GATE_OUT):
        return {"PORT_CONGESTION", "DND_COUNTDOWN"}
    return {"SCHEDULE_SLIP"}


def _build_playbooks(
    container: ContainerInput,
    eta: MultiClockETA,
    dnd: DndExposure,
    port_congestion: PortCongestion | None,
    vessel: VesselPosition | None,
) -> list[str]:
    playbooks: list[str] = []
    stockout_breach = container.stockout_date is not None and to_local_date(eta.expected_p50_target_utc, container.pod_timezone) > container.stockout_date
    if eta.silent_slip and stockout_breach:
        playbooks.append("SILENT_SLIP + STOCKOUT_BREACH: Pre-alert MRP planner before carrier updates ETA; evaluate air-freight split or sister-DC rebalance.")
    elif eta.silent_slip:
        playbooks.append("SILENT_SLIP: Challenge carrier ETA with AIS physics evidence and lock backup berth/drayage window.")
    elif stockout_breach:
        playbooks.append("STOCKOUT_BREACH: Expected arrival breaches MRP stockout date — trigger expedite or safety-stock allocation.")
    if (container.ts_connection_margin_hours is not None and container.ts_connection_margin_hours < 24.0) or eta.possible_ts_detach:
        playbooks.append("TIGHT_TS_WINDOW: Escalate transshipment priority load with forwarder and confirm onward feeder IMO.")
    if dnd.at_risk or dnd.free_days_remaining <= 2.0:
        playbooks.append("POD_DD_WARNING: Expedite customs broker clearance, verify DO release, and lock priority drayage before LFD.")
    if normalize_regime(vessel.route_regime if vessel else container.route_regime) == "CAPE":
        playbooks.append("CAPE_DIVERSION: Align ERP receiving schedule to Cape regime (+10–12d) and review downstream safety stock.")
    if port_congestion is not None and port_congestion.anchorage_wait_days >= 3.0:
        playbooks.append(f"PORT_CONGESTION ({port_congestion.locode}): Pre-book off-dock drayage/3PL yard to absorb terminal surge.")
    if container.tracking_fidelity == TrackingFidelity.VESSEL_PROXY:
        playbooks.append("VESSEL_PROXY_ONLY: Upload carrier CSV/EDI or configure DCSA BYOK key to unlock customs/discharge milestones.")
    return playbooks or ["MONITOR: Shipment tracking within tolerance; no intervention required."]


def score_container_risk(
    container: ContainerInput,
    eta: MultiClockETA,
    *,
    as_of_utc: datetime,
    vessel: VesselPosition | None = None,
    port_congestion: PortCongestion | None = None,
    chokepoints: list[ChokepointSignal] | None = None,
    weather_alerts: list[WeatherAlert] | None = None,
    remaining_coords: list[tuple[float, float]] | None = None,
    lane_metrics: LaneMetrics | None = None,
    tariff: CarrierTariff | None = None,
) -> RiskResult:
    """Compute explainable 7-factor Soft-Veto risk score, priority score, D&D, and playbooks."""
    now = as_of_utc.astimezone(UTC) if as_of_utc.tzinfo else as_of_utc.replace(tzinfo=UTC)
    if port_congestion is not None:
        pod_dwell = port_congestion.pod_dwell_days
    else:
        pod_meta = load_port_catalog().get(container.pod_locode.strip().upper(), {})
        pod_dwell = float(pod_meta.get("default_pod_dwell_days", 3.5))
    dnd = compute_container_dnd(container, as_of_utc=now, projected_pod_dwell_days=pod_dwell, tariff=tariff)

    rem_pts = remaining_coords or []
    raw_evals: dict[str, tuple[float, str]] = {
        "AIS_BEHAVIOR": _score_ais_behavior(container, eta, vessel),
        "PORT_CONGESTION": _score_port_congestion(container, port_congestion),
        "CHOKEPOINT_RISK": _score_chokepoint(container, vessel, rem_pts, chokepoints or []),
        "WEATHER_RISK": _score_weather(rem_pts, weather_alerts or []),
        "TS_WINDOW": _score_ts_window(container, eta),
        "SCHEDULE_SLIP": _score_schedule_slip(eta, lane_metrics),
        "DND_COUNTDOWN": _score_dnd(container, dnd),
    }

    active_codes = _active_factors_for_stage(container, dnd)
    weight_sum = sum(_BASE_WEIGHTS[c][1] for c in active_codes) or 1.0
    scored = [
        (code, _BASE_WEIGHTS[code][0], raw_evals[code][0], _BASE_WEIGHTS[code][1] / weight_sum, raw_evals[code][1])
        for code in active_codes
    ]
    top_item = max(scored, key=lambda x: (x[2], x[3]))
    top_code = top_item[0]

    weighted_sum = sum(w_norm * raw_val for _, _, raw_val, w_norm, _ in scored)
    total_score = round(_clip(0.65 * weighted_sum + 0.35 * top_item[2]), 1)

    drivers: list[RiskDriver] = []
    for code, label, raw_val, w_norm, detail in scored:
        base_pts = round(0.65 * w_norm * raw_val, 2)
        veto_pts = round(0.35 * raw_val, 2) if code == top_code else 0.0
        drivers.append(
            RiskDriver(
                code=code,
                label=label,
                raw_score=round(raw_val, 1),
                weight=round(w_norm, 3),
                base_pts=base_pts,
                veto_pts=veto_pts,
                contribution_pts=round(base_pts + veto_pts, 2),
                detail=detail,
            )
        )

    drivers.sort(key=lambda d: d.contribution_pts, reverse=True)
    if drivers:
        if total_score == 0.0:
            for d in drivers:
                d.base_pts = 0.0
                d.veto_pts = 0.0
                d.contribution_pts = 0.0
        else:
            drift = round(total_score - sum(d.contribution_pts for d in drivers), 2)
            if abs(drift) > 0.0:
                top_d = next((d for d in drivers if d.code == top_code), drivers[0])
                if top_d.veto_pts + drift >= 0.0:
                    top_d.veto_pts = round(top_d.veto_pts + drift, 2)
                else:
                    rem_drift = round(drift + top_d.veto_pts, 2)
                    top_d.veto_pts = 0.0
                    top_d.base_pts = round(max(0.0, top_d.base_pts + rem_drift), 2)
                top_d.contribution_pts = round(top_d.base_pts + top_d.veto_pts, 2)

    if container.stockout_date is not None and to_local_date(eta.expected_p50_target_utc, container.pod_timezone) > container.stockout_date:
        urgency = 1.0
    elif container.stockout_date is not None and to_local_date(eta.expected_p80_target_utc, container.pod_timezone) > container.stockout_date:
        urgency = 0.8
    else:
        urgency = _clip(max(0.0, eta.diff_exp_vs_sys_days) / 10.0, 0.0, 1.0)

    tier_w = _TIER_WEIGHTS.get(container.criticality_tier.strip().upper(), 0.45)
    value_tier = 0.6 * tier_w + 0.4 * min(1.0, math.log10(max(1.0, container.cargo_value_usd / 1000.0)) / 3.0)
    dd_urgency = _clip(dnd.total_exposure_usd / 2500.0, 0.0, 1.0)
    priority_score = round(_clip(100.0 * (0.40 * urgency + 0.30 * value_tier + 0.20 * (total_score / 100.0) + 0.10 * dd_urgency)), 1)

    return RiskResult(
        total_score=total_score,
        band=_risk_band(total_score),
        priority_score=priority_score,
        drivers=drivers,
        dnd=dnd,
        playbooks=_build_playbooks(container, eta, dnd, port_congestion, vessel),
    )
