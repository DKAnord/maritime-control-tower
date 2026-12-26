"""5-Clock ETA Reconciliation & Ship Pace Engine.

Universal sign convention: `+Xd` = LATE / SLOWER, `-Xd` = EARLY / FASTER.
Reconciles ERP System ETA, Standard Lead-Time ETA, Live Carrier ETA, AIS/Physics ETA,
and Risk-Adjusted P50/P80/P90 Expected ETA with strict milestone alignment and zero
double-counting of anchorage congestion or Cape diversion delays.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from container_tracker.engine import sea_router as sr
from container_tracker.engine.sea_router import build_route_geometry
from container_tracker.models.dcsa import (
    DCSAEvent,
    EventClassifier,
    TelemetryMode,
    TrackingFidelity,
)
from container_tracker.models.domain import (
    ChokepointSignal,
    ContainerInput,
    EtaSlipPoint,
    LaneStdLT,
    LifecycleStage,
    MilestoneScope,
    MultiClockETA,
    PaceStatus,
    PortCongestion,
    RouteRegime,
    VesselInput,
    VesselPosition,
    WeatherAlert,
)

SECONDS_PER_DAY = 86_400.0
MAX_BOXSHIP_SPEED_KN = 22.0
SPOOF_SPEED_THRESHOLD_KN = 30.0
INTERMEDIATE_PORT_STAY_DAYS = 1.2
_ARRIVED = {LifecycleStage.S5_ARRIVED_POD, LifecycleStage.S6_DISCHARGED_POD, LifecycleStage.S7_GATE_OUT, LifecycleStage.S8_DELIVERED}
_PRE_SAIL = {LifecycleStage.S0_BOOKED, LifecycleStage.S1_GATE_IN, LifecycleStage.S2_LOADED_POL}
_WX_DELAY = {"EXTREME": 1.6, "WARNING": 1.1, "WATCH": 0.6, "ADVISORY": 0.25}
_ARRI_CLASSIFIER_RANK: dict[EventClassifier, int] = {
    EventClassifier.PLN: 1,
    EventClassifier.EST: 2,
    EventClassifier.ACT: 3,
}


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _days(later: datetime, earlier: datetime) -> float:
    return (_utc(later) - _utc(earlier)).total_seconds() / SECONDS_PER_DAY


def _milestone_offset(scope: MilestoneScope, pod_dwell: float, inland: float) -> float:
    if scope == MilestoneScope.VESSEL_POD_BERTH:
        return 0.0
    if scope == MilestoneScope.CONTAINER_POD_AVAILABLE:
        return round(0.5 * pod_dwell, 2)
    return round(pod_dwell, 2) if scope == MilestoneScope.POD_GATE_OUT else round(pod_dwell + inland, 2)


_port_latlon = sr.port_latlon


def select_best_pod_arri_event(
    events: Sequence[DCSAEvent],
    pod_locode: str,
    *,
    allow_unlocated_fallback: bool = False,
) -> DCSAEvent | None:
    """Select the authoritative POD ARRI event using DCSA precedence (ACT > EST > PLN)."""
    pod = pod_locode.strip().upper()
    elig = [
        e
        for e in events
        if e.event_code.upper() == "ARRI" and e.event_classifier in _ARRI_CLASSIFIER_RANK
    ]
    pod_arri = [e for e in elig if (e.location_locode or "").strip().upper() == pod]
    chosen = pod_arri or (
        [e for e in elig if not (e.location_locode or "").strip()]
        if allow_unlocated_fallback
        else []
    )
    if not chosen:
        return None
    return max(
        chosen,
        key=lambda e: (_ARRI_CLASSIFIER_RANK[e.event_classifier], _utc(e.event_datetime_utc)),
    )


def _resolve_carrier_eta_pod(c: ContainerInput, pod_dwell: float, inland: float) -> datetime | None:
    if c.carrier_eta_utc is not None:
        return _utc(c.carrier_eta_utc) - timedelta(days=_milestone_offset(c.carrier_eta_milestone, pod_dwell, inland))
    best = select_best_pod_arri_event(c.events, c.pod_locode, allow_unlocated_fallback=False)
    return _utc(best.event_datetime_utc) if best is not None else None


def _resolve_anchor(c: ContainerInput, sys_pod: datetime, std_sea: float) -> tuple[str, datetime, float]:
    if c.atd_utc is not None:
        return ("ATD", _utc(c.atd_utc), 0.0)
    if c.etd_utc is not None:
        return ("ETD", _utc(c.etd_utc), 0.0)
    if c.gate_in_utc is not None:
        return ("GATE_IN", _utc(c.gate_in_utc), 2.0)
    if c.po_ship_date_utc is not None:
        return ("PO_SHIP", _utc(c.po_ship_date_utc), 4.0)
    return ("INFERRED", sys_pod - timedelta(days=std_sea), 0.0)


def _detect_ts_detach(c: ContainerInput, vessel: VesselPosition | None, pod_ll: tuple[float, float]) -> bool:
    """Detect DCSA `T/S DISC` detach OR `VESSEL_PROXY` T/S port geofence exit."""
    ts_codes = {p.strip().upper() for p in c.transshipment_ports if p}
    detached = False
    for ev in sorted(c.events, key=lambda e: _utc(e.event_datetime_utc)):
        if ev.event_classifier != EventClassifier.ACT:
            continue
        code, loc = ev.event_code.upper(), (ev.location_locode or "").upper()
        if code == "TS_DISC" or (code == "DISC" and loc in ts_codes):
            detached = True
        elif code in ("LOAD", "TS_LOAD") and (not ts_codes or loc in ts_codes):
            detached = False
    if detached:
        return True
    if (
        c.tracking_fidelity == TrackingFidelity.VESSEL_PROXY
        and ts_codes and vessel is not None
        and c.stage in (LifecycleStage.S3_IN_TRANSIT, LifecycleStage.S4_TRANSSHIPMENT)
    ):
        catalog = sr.load_port_catalog()
        first_ts = next((p.strip().upper() for p in c.transshipment_ports if p and p.strip().upper() in catalog), None)
        if first_ts is None:
            return False
        ts_ll = _port_latlon(first_ts)
        return (
            sr.haversine_nm(vessel.lat, vessel.lon, pod_ll[0], pod_ll[1])
            < sr.haversine_nm(ts_ll[0], ts_ll[1], pod_ll[0], pod_ll[1]) - 80.0
            and sr.haversine_nm(vessel.lat, vessel.lon, ts_ll[0], ts_ll[1]) > 40.0
        )
    return False


def _detect_silent_slip(
    c: ContainerInput, now: datetime, vessel: VesselPosition | None, ais_pod: datetime | None,
    car_pod: datetime | None, c_ais: float, rot_unknown: bool, rem_nm: float, live_anch: float,
    has_valid_vessel: bool = False, fix_dt: datetime | None = None,
) -> tuple[bool, str | None]:
    if c.stage not in (LifecycleStage.S3_IN_TRANSIT, LifecycleStage.S4_TRANSSHIPMENT):
        return (False, None)
    if ais_pod and car_pod and c_ais >= 0.55 and not rot_unknown and _days(ais_pod, car_pod) > 2.0:
        gap = _days(ais_pod, car_pod)
        sog = f"{vessel.sog_kn:.1f} kn" if vessel else "n/a"
        return (True, f"AIS physics trails Carrier ETA by +{gap:.1f}d ({rem_nm:,.0f} nm @ {sog}, +{live_anch:.1f}d anchorage)")
    if c.ts_connection_margin_hours is not None and c.ts_connection_margin_hours < 18.0:
        return (True, f"Tight T/S connect margin ({c.ts_connection_margin_hours:.0f}h < 18h cutoff) signals +7d rollover")
    if has_valid_vessel and vessel is not None and vessel.telemetry_mode != TelemetryMode.STALE_DARK and car_pod and rem_nm > 100.0:
        min_d = rem_nm / (24.0 * MAX_BOXSHIP_SPEED_KN)
        car_d = _days(car_pod, fix_dt or now)
        if min_d > car_d + 1.0:
            return (True, f"Kinematic impossibility: {rem_nm:,.0f} nm needs >= {min_d:.1f}d at 22 kn vs {car_d:.1f}d quoted")
    return (False, None)


def _synth_slip_history(
    now: datetime, sys_t: datetime, car_t: datetime | None, ais_t: datetime | None, p50_t: datetime
) -> list[EtaSlipPoint]:
    car_gap = _days(car_t, sys_t) if car_t else 0.0
    ais_gap = _days(ais_t, sys_t) if ais_t else car_gap
    exp_gap = _days(p50_t, sys_t)
    out: list[EtaSlipPoint] = []
    for idx, d_ago in enumerate((14, 12, 10, 8, 6, 4, 2, 0)):
        f = idx / 7.0
        car_d = sys_t + timedelta(days=round(car_gap * (f**1.3), 2))
        ais_d = sys_t + timedelta(days=round(ais_gap * (f**0.9), 2))
        exp_d = sys_t + timedelta(days=round(exp_gap * f, 2))
        out.append(EtaSlipPoint(
            date=(now - timedelta(days=d_ago)).strftime("%Y-%m-%d"), system_eta=sys_t.strftime("%Y-%m-%d"),
            carrier_eta=car_d.strftime("%Y-%m-%d") if car_t else None, ais_eta=ais_d.strftime("%Y-%m-%d") if ais_t else None,
            expected_p50=exp_d.strftime("%Y-%m-%d"), diff_vs_sys_days=round(_days(exp_d, sys_t), 2),
        ))
    return out


def _fuse_expected_quantiles(
    *, c: ContainerInput, now: datetime, anchor_utc: datetime, std_pod: datetime,
    car_pod: datetime | None, ais_pod: datetime | None, c_ais: float, silent_slip: bool,
    active_regime: RouteRegime, rem_coords: list[tuple[float, float]], rem_nm: float,
    total_nm: float, live_anch: float, base_anch: float,
    chokepoints: list[ChokepointSignal] | None, weather_alerts: list[WeatherAlert] | None,
) -> tuple[datetime, datetime, datetime]:
    if c.stage in _ARRIVED:
        arr = _utc(c.pod_arrival_actual_utc) if c.pod_arrival_actual_utc else min(now, std_pod)
        return (arr, arr, arr)

    if c.stage in _PRE_SAIL:
        w_car, w_ais, w_std = 0.55, 0.0, 0.45
    elif c.stage == LifecycleStage.S4_TRANSSHIPMENT:
        w_car, w_ais, w_std = 0.65, 0.0, 0.35
    else:
        w_car = 0.35
        w_ais = (0.75 if (silent_slip and c_ais >= 0.55) else 0.55) * c_ais
        w_std = 0.10

    terms: list[tuple[float, datetime]] = [(w_std, std_pod)]
    if car_pod is not None:
        terms.append((w_car, car_pod))
    if ais_pod is not None and w_ais > 0.0:
        terms.append((w_ais, ais_pod))
    w_sum = sum(w for w, _ in terms) or 1.0
    w_ais_norm = (w_ais / w_sum) if (ais_pod is not None and w_ais > 0.0) else 0.0
    t_base = anchor_utc + timedelta(days=sum(w * _days(dt, anchor_utc) for w, dt in terms) / w_sum)

    # Anti-double-count penalties: skip chokepoint if already Cape-routed or priced by carrier
    car_embeds_div = car_pod is not None and _days(car_pod, std_pod) >= 8.0
    d_choke = 0.0
    if chokepoints and sr.normalize_regime(active_regime) != "CAPE" and not car_embeds_div:
        for cp in chokepoints:
            if cp.disruption_score >= 30.0 and sr.route_intersects_point(rem_coords, cp.lat, cp.lon, cp.radius_km):
                d_choke += cp.avg_delay_days * (cp.disruption_score / 100.0) * 0.35
    d_choke = min(d_choke, 6.0)

    d_wx = max(
        (_WX_DELAY.get(wx.severity, 0.25) for wx in (weather_alerts or []) if sr.route_intersects_point(rem_coords, wx.lat, wx.lon, wx.radius_km)),
        default=0.0,
    )
    # Zero double-counting of W_anch: only add excess above anchorage already baked into t_base
    anch_in_base = w_ais_norm * live_anch + (1.0 - w_ais_norm) * base_anch
    d_cong = max(0.0, live_anch - anch_in_base)

    m_h = c.ts_connection_margin_hours
    d_ts = 4.55 if (m_h is not None and m_h < 18.0) else (1.75 if (m_h is not None and m_h < 36.0) else 0.0)

    d_risk = d_choke + d_wx + d_cong + d_ts
    sqrt_f = math.sqrt(min(1.0, max(0.0, rem_nm / max(total_nm, 1.0))))
    r_hint = min(1.0, (d_risk / 6.0) + (0.35 if silent_slip else 0.0))

    p50 = max(now, t_base + timedelta(days=d_risk))
    p80 = max(p50, t_base + timedelta(days=d_risk + sqrt_f * 2.2 * (1.0 + 0.5 * r_hint)))
    p90 = max(p80, t_base + timedelta(days=d_risk + sqrt_f * 4.0 * (1.0 + 0.8 * r_hint)))
    return (p50, p80, p90)


def reconcile_eta(
    container: ContainerInput,
    *,
    as_of_utc: datetime,
    vessel: VesselPosition | None = None,
    vessel_meta: VesselInput | None = None,
    lane_std: LaneStdLT | None = None,
    port_congestion: PortCongestion | None = None,
    chokepoints: list[ChokepointSignal] | None = None,
    weather_alerts: list[WeatherAlert] | None = None,
    target_milestone: MilestoneScope | None = None,
    slip_history: list[EtaSlipPoint] | None = None,
) -> MultiClockETA:
    """Run the full 5-Clock ETA Reconciler and Ship Pace Engine for one container."""
    now = _utc(as_of_utc)
    pod_meta = sr.load_port_catalog().get(container.pod_locode.strip().upper(), {})
    pol_ll, pod_ll = _port_latlon(container.pol_locode), _port_latlon(container.pod_locode)

    pod_dwell = (
        port_congestion.pod_dwell_days
        if port_congestion is not None
        else (lane_std.pod_dwell_days if lane_std is not None else float(pod_meta.get("default_pod_dwell_days", 3.5)))
    )
    inland = lane_std.inland_dray_days if (lane_std and container.inland_dray_days <= 0.0) else container.inland_dray_days
    target_scope = target_milestone or container.system_eta_milestone
    target_off = _milestone_offset(target_scope, pod_dwell, inland)

    active_regime = vessel.route_regime if vessel is not None else container.route_regime
    route_coords, total_nm = sr.compute_sea_route(pol_ll, pod_ll, regime=active_regime)

    # Clock 1: System / ERP ETA aligned to POD & Target
    sys_pod = _utc(container.system_eta_utc) - timedelta(days=_milestone_offset(container.system_eta_milestone, pod_dwell, inland))
    sys_target = sys_pod + timedelta(days=target_off)

    # Clock 2: Standard Lead-Time ETA
    std_op = lane_std.std_lt_op_days if lane_std else max(7.0, round(total_nm / (24.0 * 14.0) + 1.5 + (2.0 if container.transshipment_ports else 0.0), 1))
    std_buf = lane_std.std_lt_buf_days if lane_std else 4.0
    anchor_type, anchor_utc, pre_off = _resolve_anchor(container, sys_pod, std_op)
    std_pod = anchor_utc + timedelta(days=pre_off + std_op)

    # Clock 3: Live Carrier ETA
    car_pod = _resolve_carrier_eta_pod(container, pod_dwell, inland)

    # Clock 4: AIS / Physics Predictive ETA
    ts_detach = _detect_ts_detach(container, vessel, pod_ll)
    rot_unknown = container.tracking_fidelity == TrackingFidelity.VESSEL_PROXY and not (vessel_meta and vessel_meta.rotation_ports)
    base_anch = float(pod_meta.get("default_anchorage_wait_days", 1.0))
    live_anch = port_congestion.anchorage_wait_days if port_congestion is not None else base_anch

    ais_pod: datetime | None = None
    fix_dt: datetime | None = None
    c_ais, rem_nm, is_spoof = 0.0, total_nm, False
    act_lat, act_lon = pol_ll

    if container.stage in _ARRIVED:
        act_lat, act_lon, rem_nm = pod_ll[0], pod_ll[1], 0.0
    elif vessel is not None:
        act_lat, act_lon = vessel.lat, vessel.lon
        rem_nm, snap_nm = sr.remaining_distance_and_snap_nm((vessel.lat, vessel.lon), pod_ll, regime=active_regime)
        far_inland = snap_nm > 50.0 and not sr.route_intersects_point(route_coords, vessel.lat, vessel.lon, 50.0 * 1.852)
        is_spoof = vessel.sog_kn > SPOOF_SPEED_THRESHOLD_KN or vessel.telemetry_mode == TelemetryMode.SPOOF_SUSPECT or far_inland
        tau = max(0.0, float(vessel.fix_age_hours))
        fix_dt = _utc(vessel.last_updated_utc) if vessel.last_updated_utc else now - timedelta(hours=tau)
        if not is_spoof and not ts_detach and container.stage == LifecycleStage.S3_IN_TRANSIT:
            v_cruise = vessel_meta.design_speed_kn if vessel_meta else max(12.0, vessel.expected_sog_kn)
            alpha = 0.65 * math.exp(-tau / 72.0)
            v_eff = min(23.0, max(8.0, alpha * (max(4.0, vessel.sog_kn) if vessel.sog_kn > 0.5 else 6.0) + (1.0 - alpha) * v_cruise))
            w_int = 0.0
            if vessel_meta and vessel_meta.rotation_ports:
                inter = [p for p in vessel_meta.rotation_ports if p.upper() not in (container.pol_locode.upper(), container.pod_locode.upper())]
                rem_frac = min(1.0, rem_nm / total_nm) if total_nm > 1.0 else 0.0
                w_int = len(inter) * INTERMEDIATE_PORT_STAY_DAYS * rem_frac
            ais_pod = fix_dt + timedelta(days=rem_nm / (24.0 * v_eff) + w_int + live_anch + (1.8 if container.transshipment_ports else 0.0))
            raw_conf = math.exp(-tau / 120.0)
            if vessel.telemetry_mode == TelemetryMode.STALE_DARK:
                raw_conf = min(raw_conf, 0.35)
            c_ais = round(raw_conf * (0.75 if rot_unknown else 1.0), 3)

    exp_prog_pct = round(min(100.0, max(0.0, (_days(now, anchor_utc) / max(1.0, _days(sys_pod, anchor_utc))) * 100.0)), 1)
    exp_lat, exp_lon = sr.point_along_route(route_coords, exp_prog_pct / 100.0)
    if container.stage in _ARRIVED:
        progress_pct = 100.0
    elif container.stage in _PRE_SAIL:
        progress_pct = 0.0
    elif vessel is None and container.stage == LifecycleStage.S3_IN_TRANSIT:
        progress_pct = exp_prog_pct
        rem_nm = round(total_nm * (1.0 - progress_pct / 100.0), 1)
        act_lat, act_lon = exp_lat, exp_lon
    else:
        progress_pct = round(min(100.0, max(0.0, (1.0 - rem_nm / max(total_nm, 1.0)) * 100.0)), 1)

    has_valid_vessel = vessel is not None and not is_spoof and not ts_detach
    silent_slip, slip_reason = _detect_silent_slip(
        container, now, vessel, ais_pod, car_pod, c_ais, rot_unknown, rem_nm, live_anch, has_valid_vessel, fix_dt
    )

    _, rem_coords, _, _ = sr.split_route_at_progress(route_coords, progress_pct)
    p50_pod, p80_pod, p90_pod = _fuse_expected_quantiles(
        c=container, now=now, anchor_utc=anchor_utc, std_pod=std_pod, car_pod=car_pod, ais_pod=ais_pod,
        c_ais=c_ais, silent_slip=silent_slip, active_regime=active_regime, rem_coords=rem_coords,
        rem_nm=rem_nm, total_nm=total_nm, live_anch=live_anch, base_anch=base_anch,
        chokepoints=chokepoints, weather_alerts=weather_alerts,
    )

    std_t = std_pod + timedelta(days=target_off)
    car_t = (car_pod + timedelta(days=target_off)) if car_pod else None
    ais_t = (ais_pod + timedelta(days=target_off)) if ais_pod else None
    p50_t, p80_t, p90_t = p50_pod + timedelta(days=target_off), p80_pod + timedelta(days=target_off), p90_pod + timedelta(days=target_off)

    diff_exp = round(_days(p50_t, sys_target), 2)
    diff_std = round(_days(p50_pod, std_pod), 2)
    sog_boost = (
        has_valid_vessel
        and vessel is not None
        and vessel.telemetry_mode != TelemetryMode.STALE_DARK
        and container.stage == LifecycleStage.S3_IN_TRANSIT
        and vessel.sog_kn > vessel.expected_sog_kn + 1.2
        and diff_exp <= 0.25
    )
    pace = (
        PaceStatus.SILENT_SLIP if silent_slip
        else PaceStatus.LAGGING if diff_exp > 4.0
        else PaceStatus.SLOWER if diff_exp >= 1.0
        else PaceStatus.FASTER if (diff_exp <= -1.0 or sog_boost)
        else PaceStatus.ON_PACE
    )

    return MultiClockETA(
        target_milestone=target_scope, anchor_type=anchor_type, anchor_utc=anchor_utc,
        system_eta_pod_utc=sys_pod, std_lt_eta_pod_utc=std_pod, carrier_eta_pod_utc=car_pod,
        ais_eta_pod_utc=ais_pod, expected_p50_pod_utc=p50_pod, expected_p80_pod_utc=p80_pod,
        expected_p90_pod_utc=p90_pod, system_eta_target_utc=sys_target, std_lt_eta_target_utc=std_t,
        carrier_eta_target_utc=car_t, ais_eta_target_utc=ais_t, expected_p50_target_utc=p50_t,
        expected_p80_target_utc=p80_t, expected_p90_target_utc=p90_t, diff_exp_vs_sys_days=diff_exp,
        diff_car_vs_sys_days=round(_days(car_t, sys_target), 2) if car_t else None,
        diff_ais_vs_sys_days=round(_days(ais_t, sys_target), 2) if ais_t else None,
        diff_vs_std_lt_days=diff_std, buffer_remaining_days=round(std_buf - max(0.0, diff_std), 2),
        pace_status=pace, pace_delta_days=diff_exp, silent_slip=silent_slip, silent_slip_reason=slip_reason,
        possible_ts_detach=ts_detach, rotation_unknown=rot_unknown, ais_confidence=c_ais,
        expected_pos_lat=round(exp_lat, 5), expected_pos_lon=round(exp_lon, 5),
        actual_pos_lat=round(act_lat, 5), actual_pos_lon=round(act_lon, 5),
        progress_pct=progress_pct, expected_progress_pct=exp_prog_pct,
        remaining_nm=round(rem_nm, 1), total_nm=round(total_nm, 1),
        slip_history=slip_history if slip_history is not None else _synth_slip_history(now, sys_target, car_t, ais_t, p50_t),
    )


__all__ = ["build_route_geometry", "reconcile_eta", "select_best_pod_arri_event"]
