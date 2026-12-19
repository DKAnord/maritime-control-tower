"""Scenario mutations, custom shock engine, vessel grouping, ticker, and CSV exports."""

from __future__ import annotations

import csv
import logging
import time
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any

import duckdb

from container_tracker.engine import export_calibrated_std_lt_csv
from container_tracker.models.analytics import ArrivalWave, ControlTowerPayload, WhatIfShock
from container_tracker.models.domain import (
    ChokepointSignal,
    ContainerInput,
    PaceStatus,
    PortCongestion,
    RouteRegime,
    TrackedContainer,
    VesselGroup,
    VesselPosition,
    WeatherAlert,
)

logger = logging.getLogger(__name__)
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_LOCK_RETRY_DELAYS = (0.06, 0.14, 0.28)

VALID_SCENARIOS = (
    "baseline", "red_sea_escalation", "rotterdam_strike",
    "panama_drought", "us_east_port_strike", "typhoon_south_china_sea",
)
PACE_SEVERITY: dict[PaceStatus, int] = {
    PaceStatus.SILENT_SLIP: 5, PaceStatus.LAGGING: 4, PaceStatus.SLOWER: 3,
    PaceStatus.ON_PACE: 2, PaceStatus.FASTER: 1,
}

_ASIA_PREFIXES = ("CN", "SG", "JP", "KR", "TW", "HK", "MY", "LK", "IN", "PK", "BD", "VN", "KH")
_EU_PREFIXES = ("NL", "DE", "BE", "DK", "SE", "GB", "FR", "ES", "MA")
_SCS_PORTS = {"CNSHA", "CNNGB", "CNYTN", "CNXMN", "SGSIN", "MYTPP", "VNSGN", "VNHPH", "JPTYO", "HKHKG"}
_TPAC_PODS = {"USLAX", "USLGB", "SGSIN"}


def _bump_port(
    p: PortCongestion, *, wait_d: float = 0.0, dwell_d: float = 0.0, ships: int = 0,
    idx_delta: float | None = None, idx_floor: float | None = None,
) -> None:
    p.anchorage_wait_days = round(max(0.2, p.anchorage_wait_days + wait_d), 1)
    p.pod_dwell_days = round(max(1.0, p.pod_dwell_days + dwell_d), 1)
    p.vessels_waiting = max(0, p.vessels_waiting + ships)
    if idx_floor is not None:
        p.congestion_index = max(p.congestion_index, idx_floor)
    elif idx_delta is not None:
        p.congestion_index = min(99.0, max(10.0, round(p.congestion_index + idx_delta, 1)))
    if wait_d > 0 or dwell_d > 0:
        p.trend = "WORSENING"


def _set_choke(cp: ChokepointSignal, status: str, score: float, pct: float, delay: float, summary: str) -> None:
    cp.status = status  # type: ignore[assignment]
    cp.disruption_score, cp.transit_change_pct, cp.avg_delay_days, cp.summary = score, pct, delay, summary


def apply_disruption_scenario(
    scenario: str, containers: list[ContainerInput], vessels: dict[str, VesselPosition],
    chokepoints: list[ChokepointSignal], ports: list[PortCongestion], weather: list[WeatherAlert] | None = None,
) -> tuple[list[ContainerInput], dict[str, VesselPosition], list[ChokepointSignal], list[PortCongestion], list[WeatherAlert]]:
    """Apply an optional What-If Disruption Scenario to fleet, chokepoints, ports, and weather."""
    name = scenario.strip().lower()
    if name not in VALID_SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario!r}. Choose from: {', '.join(VALID_SCENARIOS)}")
    base_wx = list(weather or [])
    if name == "baseline":
        return containers, vessels, chokepoints, ports, base_wx

    chokes = [c.model_copy() for c in chokepoints]
    out_ports = [p.model_copy() for p in ports]
    out_vessels = {k: v.model_copy() for k, v in vessels.items()}
    out_ctns = [c.model_copy() for c in containers]
    out_wx = [w.model_copy() for w in base_wx]

    if name == "red_sea_escalation":
        for cp in chokes:
            if cp.id == "bab_el_mandeb":
                _set_choke(cp, "CRITICAL", 96.0, -78.0, 13.5, "SCENARIO: Red Sea escalation — full Cape reroute (+11d / +3,400 nm).")
            elif cp.id == "suez":
                _set_choke(cp, "CRITICAL", 94.0, -74.0, 13.0, "SCENARIO: Suez Canal container transits halted for Asia-EU loops.")
            elif cp.id == "cape_good_hope":
                _set_choke(cp, "CRITICAL", 78.0, 88.0, 4.2, "SCENARIO: Cape surge (+88% transits) causing Cape Town bunker & feeder bottlenecks.")
        for p in out_ports:
            if p.locode in {"ZACPT", "SGSIN", "LKCMB", "MYTPP", "OMSLL", "MAPTM"}:
                _bump_port(p, wait_d=2.8, ships=12, idx_delta=18.0)
            elif p.locode in {"NLRTM", "DEHAM", "DEBRV", "DKAAR", "DKFRC", "DKCPH"}:
                _bump_port(p, wait_d=1.8, ships=7, idx_delta=12.0)
        rerouted, cascaded = set(), set()
        for c in out_ctns:
            if c.pol_locode[:2] in _ASIA_PREFIXES and c.pod_locode[:2] in _EU_PREFIXES:
                if c.route_regime == RouteRegime.SUEZ:
                    c.route_regime = RouteRegime.CAPE
                    if c.carrier_eta_utc is not None:
                        c.carrier_eta_utc += timedelta(days=11.0)
                    if c.vessel_imo:
                        rerouted.add(c.vessel_imo)
                elif c.route_regime == RouteRegime.CAPE:
                    if c.carrier_eta_utc is not None:
                        c.carrier_eta_utc += timedelta(days=3.0)
                    if c.vessel_imo:
                        cascaded.add(c.vessel_imo)
        for imo in rerouted:
            if imo in out_vessels:
                out_vessels[imo].route_regime = RouteRegime.CAPE
                out_vessels[imo].sog_kn = max(12.5, round(out_vessels[imo].sog_kn - 1.4, 1))
        for imo in cascaded - rerouted:
            if imo in out_vessels and out_vessels[imo].sog_kn > 0:
                out_vessels[imo].sog_kn = max(11.5, round(out_vessels[imo].sog_kn - 1.5, 1))

    elif name == "rotterdam_strike":
        for p in out_ports:
            if p.locode == "NLRTM":
                _bump_port(p, wait_d=4.5, dwell_d=4.0, ships=16, idx_floor=96.0)
            elif p.locode in {"BEANR", "DEHAM", "DEBRV", "DKAAR", "DKFRC"}:
                _bump_port(p, wait_d=1.4, ships=6, idx_delta=14.0)

    elif name == "panama_drought":
        for cp in chokes:
            if cp.id == "panama":
                _set_choke(cp, "CRITICAL", 91.0, -48.0, 6.0, "SCENARIO: Gatun Lake drought — Neopanamax slots cut, +6.0d queue.")
        for p in out_ports:
            if p.locode in {"PABLB", "PAMIT"}:
                _bump_port(p, wait_d=6.0, ships=18, idx_floor=95.0)
        for c in out_ctns:
            if c.route_regime == RouteRegime.PANAMA and c.carrier_eta_utc is not None:
                c.carrier_eta_utc += timedelta(days=6.0)

    elif name == "us_east_port_strike":
        for p in out_ports:
            if p.locode in {"USNYC", "USSAV"}:
                _bump_port(p, wait_d=6.0, dwell_d=5.5, ships=24, idx_floor=98.0)
        strike_imos: set[str] = set()
        for c in out_ctns:
            if c.pod_locode.upper() in {"USNYC", "USSAV"}:
                if c.carrier_eta_utc is not None:
                    c.carrier_eta_utc += timedelta(days=5.5)
                c.free_days_demurrage = max(2, c.free_days_demurrage - 2)
                if c.vessel_imo:
                    strike_imos.add(c.vessel_imo)
        for imo in strike_imos:
            if imo in out_vessels and out_vessels[imo].sog_kn > 0:
                out_vessels[imo].sog_kn = max(11.0, round(out_vessels[imo].sog_kn - 1.5, 1))

    elif name == "typhoon_south_china_sea":
        out_wx.insert(
            0,
            WeatherAlert(
                id="WX-SCS-TYPHOON-SIM", name="TYPHOON HAIKUI-SIM", lat=18.5, lon=117.2,
                radius_km=520.0, severity="EXTREME", max_wave_m=9.5, max_wind_kn=118.0,
                summary="SCENARIO: Cat-4 Typhoon HAIKUI-SIM in South China Sea — +2.8d slowdown & terminal closures.",
                source="scenario_sim",
            ),
        )
        for cp in chokes:
            if cp.id == "taiwan_strait":
                _set_choke(cp, "CRITICAL", 88.0, -42.0, 2.8, "SCENARIO: Cat-4 Typhoon HAIKUI-SIM forcing speed drops & shelter detours.")
        for p in out_ports:
            if p.locode in {"CNSHA", "CNYTN", "SGSIN", "MYTPP"}:
                _bump_port(p, wait_d=3.2, dwell_d=2.0, ships=15, idx_delta=24.0)
            elif p.locode in {"CNNGB", "VNSGN", "CNXMN"}:
                _bump_port(p, wait_d=2.0, dwell_d=1.2, ships=9, idx_delta=16.0)
        typhoon_imos: set[str] = set()
        for c in out_ctns:
            ts_u = {t.upper() for t in c.transshipment_ports}
            if c.pol_locode.upper() in _SCS_PORTS or c.pod_locode.upper() in _TPAC_PODS or bool(ts_u & {"SGSIN", "MYTPP"}):
                if c.carrier_eta_utc is not None:
                    c.carrier_eta_utc += timedelta(days=2.8)
                if c.vessel_imo:
                    typhoon_imos.add(c.vessel_imo)
        for imo in typhoon_imos:
            if imo in out_vessels and out_vessels[imo].sog_kn > 0:
                out_vessels[imo].sog_kn = max(8.5, round(out_vessels[imo].sog_kn - 3.5, 1))

    return out_ctns, out_vessels, chokes, out_ports, out_wx


def apply_what_if_shock(
    shock: WhatIfShock | None, containers: list[ContainerInput], vessels: dict[str, VesselPosition],
    chokepoints: list[ChokepointSignal], ports: list[PortCongestion],
) -> tuple[list[ContainerInput], dict[str, VesselPosition], list[ChokepointSignal], list[PortCongestion]]:
    """Layer custom What-If stress shocks cleanly on top of any active scenario."""
    if shock is None or not any(
        (shock.speed_delta_kn, shock.pod_congestion_extra_days, shock.free_time_delta_days, shock.chokepoint_extra_days)
    ):
        return containers, vessels, chokepoints, ports

    out_ctns = [c.model_copy() for c in containers]
    out_vessels = {k: v.model_copy() for k, v in vessels.items()}
    out_chokes = [cp.model_copy() for cp in chokepoints]
    out_ports = [p.model_copy() for p in ports]

    if shock.speed_delta_kn != 0.0:
        for v in out_vessels.values():
            if v.sog_kn > 0:
                v.sog_kn = round(min(22.0, max(6.0, v.sog_kn + shock.speed_delta_kn)), 1)
    if shock.pod_congestion_extra_days != 0.0:
        d = shock.pod_congestion_extra_days
        for p in out_ports:
            _bump_port(p, wait_d=d, dwell_d=round(0.7 * d, 1), ships=int(round(d * 3)), idx_delta=d * 5.0)
    if shock.free_time_delta_days != 0:
        for c in out_ctns:
            c.free_days_demurrage = max(1, c.free_days_demurrage + shock.free_time_delta_days)
            c.free_days_detention = max(1, c.free_days_detention + shock.free_time_delta_days)
    if shock.chokepoint_extra_days != 0.0:
        cd = shock.chokepoint_extra_days
        for cp in out_chokes:
            cp.avg_delay_days = round(max(0.0, cp.avg_delay_days + cd), 1)
            if cd > 0:
                cp.disruption_score = min(99.0, round(cp.disruption_score + cd * 6.0, 1))
                cp.status = "CRITICAL" if cp.avg_delay_days >= 4.0 else ("ELEVATED" if cp.avg_delay_days >= 1.5 else cp.status)
        for c in out_ctns:
            if c.route_regime != RouteRegime.DIRECT and c.carrier_eta_utc is not None:
                c.carrier_eta_utc += timedelta(days=cd)

    return out_ctns, out_vessels, out_chokes, out_ports


def build_vessel_groups(tracked: list[TrackedContainer]) -> list[VesselGroup]:
    """Group containers onto their mother vessel using worst-severity pace roll-up."""
    buckets: dict[str, list[TrackedContainer]] = defaultdict(list)
    for tc in tracked:
        buckets[tc.input.vessel_imo or f"UNASSIGNED-{tc.input.shipment_ref}"].append(tc)

    groups: list[VesselGroup] = []
    for imo, items in buckets.items():
        lead = max(items, key=lambda x: (PACE_SEVERITY[x.eta.pace_status], x.eta.diff_exp_vs_sys_days))
        vpos = lead.vessel
        diffs = [x.eta.diff_exp_vs_sys_days for x in items]
        worst_diff = max(diffs) if any(d > 0 for d in diffs) else min(diffs)
        groups.append(
            VesselGroup(
                imo=imo, vessel_name=(vpos.vessel_name if vpos else lead.input.vessel_name) or imo,
                carrier_scac=lead.input.carrier_scac,
                lat=vpos.lat if vpos else lead.eta.actual_pos_lat, lon=vpos.lon if vpos else lead.eta.actual_pos_lon,
                expected_lat=lead.eta.expected_pos_lat, expected_lon=lead.eta.expected_pos_lon,
                sog_kn=vpos.sog_kn if vpos else 16.5, expected_sog_kn=vpos.expected_sog_kn if vpos else 16.5,
                cog_deg=vpos.cog_deg if vpos else 90.0,
                telemetry_mode=vpos.telemetry_mode if vpos else "INTERPOLATED_SEA_LANE",  # type: ignore[arg-type]
                pace_status=lead.eta.pace_status, worst_diff_vs_sys_days=round(worst_diff, 2),
                avg_diff_vs_sys_days=round(sum(diffs) / len(diffs), 2),
                max_risk_score=max(x.risk.total_score for x in items), container_count=len(items),
                container_refs=[x.input.shipment_ref for x in items],
                route_regime=vpos.route_regime if vpos else lead.input.route_regime,
                completed_coords=lead.completed_coords, remaining_coords=lead.remaining_coords,
                ghost_route_coords=lead.ghost_route_coords,
                pol_locode=lead.input.pol_locode, pod_locode=lead.input.pod_locode,
                fix_age_hours=vpos.fix_age_hours if vpos else 24.0,
                next_chokepoint=lead.chokepoints_crossed[0] if lead.chokepoints_crossed else None,
                silent_slip=any(x.eta.silent_slip for x in items),
                diversion_extra_nm=lead.diversion_extra_nm, diversion_extra_days=lead.diversion_extra_days,
            )
        )
    groups.sort(key=lambda g: (-PACE_SEVERITY[g.pace_status], -g.max_risk_score))
    return groups


def build_ticker_events(
    vessels: list[VesselGroup], tracked: list[TrackedContainer], chokepoints: list[ChokepointSignal],
    ports: list[PortCongestion], weather: list[WeatherAlert] | None = None,
    arrival_waves: list[ArrivalWave] | None = None, scenario: str = "baseline",
) -> list[dict[str, Any]]:
    """Build WorldMonitor tactical live intel ticker items including strikes, typhoons & crunches."""
    events: list[dict[str, Any]] = []
    port_coords = {p.locode.upper(): (p.lat, p.lon) for p in ports}

    if scenario == "us_east_port_strike":
        events.append({"severity": "CRIT", "text": "STRIKE ALERT USNYC/USSAV: +6.0d anchorage wait, +5.5d yard dwell, elevated D&D burn", "lat": 40.67, "lon": -74.04})
    elif scenario == "rotterdam_strike":
        events.append({"severity": "CRIT", "text": "STRIKE ALERT NLRTM: +4.5d anchorage wait, +4.0d yard dwell & feeder spillover", "lat": 51.95, "lon": 4.05})
    for wx in weather or []:
        if wx.severity in {"EXTREME", "WARNING"} and wx.max_wind_kn >= 64.0:
            events.append({"severity": "CRIT", "text": f"CYCLONE {wx.name}: {wx.max_wind_kn:.0f} kn / {wx.max_wave_m:.1f}m waves ({wx.severity})", "lat": wx.lat, "lon": wx.lon})
    crunch_added = 0
    for w in sorted((arrival_waves or []), key=lambda x: (-x.container_count, x.date)):
        if w.crunch_severity == "CRUNCH" and crunch_added < 3:
            lat, lon = port_coords.get(w.pod_locode.upper(), (0.0, 0.0))
            events.append({"severity": "CRIT", "text": f"CRUNCH {w.pod_locode} ({w.date}): {w.container_count} CTN / {w.vessel_count} ships (+${w.estimated_extra_dd_usd:,.0f} surge D&D)", "lat": lat, "lon": lon})
            crunch_added += 1
    for cp in sorted(chokepoints, key=lambda c: -c.disruption_score):
        if cp.status != "NORMAL":
            events.append({"severity": "CRIT" if cp.status == "CRITICAL" else "WARN", "text": f"{cp.name}: {cp.status} ({cp.transit_change_pct:+.0f}% vol, +{cp.avg_delay_days:.1f}d)", "lat": cp.lat, "lon": cp.lon})
    for v in vessels:
        if v.silent_slip:
            events.append({"severity": "CRIT", "text": f"{v.vessel_name} ({v.pol_locode}→{v.pod_locode}): ⚡ SILENT SLIP +{v.worst_diff_vs_sys_days:.1f}d ({v.container_count} CTN)", "imo": v.imo, "lat": v.lat, "lon": v.lon})
        elif v.pace_status == PaceStatus.FASTER:
            events.append({"severity": "GOOD", "text": f"{v.vessel_name} ({v.pol_locode}→{v.pod_locode}): FASTER {v.worst_diff_vs_sys_days:+.1f}d @ {v.sog_kn:.1f} kn", "imo": v.imo, "lat": v.lat, "lon": v.lon})
    for tc in tracked:
        if tc.risk.dnd.at_risk and tc.risk.dnd.free_days_remaining <= 1.5:
            events.append({"severity": "WARN", "text": f"D&D Cliff: {tc.input.container_id or tc.input.shipment_ref} at {tc.input.pod_locode} ({tc.risk.dnd.free_days_remaining:.1f}d LFD, ${tc.risk.dnd.total_exposure_usd:,.0f})", "shipment_ref": tc.input.shipment_ref})
    for p in sorted(ports, key=lambda x: -x.anchorage_wait_days)[:3]:
        if p.anchorage_wait_days >= 2.5:
            events.append({"severity": "WARN", "text": f"{p.locode} {p.name}: {p.anchorage_wait_days:.1f}d wait ({p.vessels_waiting} ships)", "lat": p.lat, "lon": p.lon})
    return events[:18]


def _csv_safe(val: Any) -> Any:
    """Prefix string cells starting with formula metacharacters (CWE-1236)."""
    if isinstance(val, str) and val.lstrip(" ")[:1] in _CSV_FORMULA_PREFIXES:
        return f"'{val}"
    return val


def load_snapshot_history(db_path: str | Path, shipment_refs: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Read historical ETA snapshots from an existing local DuckDB store without creating new files."""
    path = Path(db_path)
    if str(db_path) == ":memory:" or not path.is_file() or not shipment_refs:
        return {}
    ref_set = set(shipment_refs)
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    query = (
        "SELECT snapshot_date, shipment_ref, container_id, system_eta, carrier_eta, ais_eta, "
        "expected_p50, diff_vs_sys_days, pace_status, dnd_exposure_usd "
        "FROM eta_snapshots ORDER BY snapshot_date ASC"
    )
    for attempt in range(len(_LOCK_RETRY_DELAYS) + 1):
        conn = None
        try:
            conn = duckdb.connect(str(path), read_only=True)
            rows = conn.execute(query).fetchall()
            for r in rows:
                if r[1] not in ref_set:
                    continue
                by_date[str(r[0])[:10]].append({
                    "snapshot_date": str(r[0])[:10], "shipment_ref": r[1], "container_id": r[2],
                    "system_eta": r[3], "carrier_eta": r[4], "ais_eta": r[5],
                    "expected_p50": r[6], "diff_vs_sys_days": float(r[7]),
                    "pace_status": r[8], "dnd_exposure_usd": float(r[9]),
                })
            return dict(by_date)
        except (duckdb.IOException, duckdb.ConnectionException) as exc:
            if attempt < len(_LOCK_RETRY_DELAYS):
                time.sleep(_LOCK_RETRY_DELAYS[attempt])
                continue
            logger.warning("DuckDB snapshot history locked/unavailable at %s (%s); continuing without DB history.", path, exc)
            return {}
        except Exception as exc:
            logger.warning("Could not read DuckDB snapshot history at %s (%s: %s); continuing without DB history.", path, type(exc).__name__, exc)
            return {}
        finally:
            if conn is not None:
                conn.close()
    return {}


def export_payload_csvs(payload: ControlTowerPayload, out_dir: str | Path) -> list[Path]:
    """Export fleet tracking summary and calibrated Std-LT CSVs into `out_dir`."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    fleet_path = target / "fleet_eta_summary.csv"
    fields = [
        "shipment_ref", "container_id", "carrier_scac", "vessel_name", "pol_locode", "pod_locode",
        "route_regime", "pace_status", "system_eta", "carrier_eta", "ais_eta", "expected_p50",
        "diff_exp_vs_sys_days", "diff_vs_std_lt_days", "silent_slip", "risk_score", "risk_band",
        "priority_score", "dnd_exposure_usd",
    ]
    with fleet_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for t in payload.containers:
            row = {
                "shipment_ref": t.input.shipment_ref, "container_id": t.input.container_id or "",
                "carrier_scac": t.input.carrier_scac, "pol_locode": t.input.pol_locode, "pod_locode": t.input.pod_locode,
                "vessel_name": t.vessel.vessel_name if t.vessel else (t.input.vessel_name or ""),
                "route_regime": t.input.route_regime.value, "pace_status": t.eta.pace_status.value,
                "system_eta": t.eta.system_eta_target_utc.date().isoformat(),
                "carrier_eta": t.eta.carrier_eta_target_utc.date().isoformat() if t.eta.carrier_eta_target_utc else "",
                "ais_eta": t.eta.ais_eta_target_utc.date().isoformat() if t.eta.ais_eta_target_utc else "",
                "expected_p50": t.eta.expected_p50_target_utc.date().isoformat(),
                "diff_exp_vs_sys_days": t.eta.diff_exp_vs_sys_days, "diff_vs_std_lt_days": t.eta.diff_vs_std_lt_days,
                "silent_slip": t.eta.silent_slip, "risk_score": t.risk.total_score, "risk_band": t.risk.band,
                "priority_score": t.risk.priority_score, "dnd_exposure_usd": t.risk.dnd.total_exposure_usd,
            }
            writer.writerow({k: _csv_safe(v) for k, v in row.items()})
    cal_path = target / "calibrated_std_lt.csv"
    export_calibrated_std_lt_csv(payload.calibrations, cal_path)
    return [fleet_path, cal_path]
