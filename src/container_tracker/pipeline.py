"""End-to-end Container Control Tower orchestration pipeline."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from container_tracker._pipeline_helpers import (
    VALID_SCENARIOS,
    apply_disruption_scenario,
    apply_what_if_shock,
    build_ticker_events,
    build_vessel_groups,
    export_payload_csvs,
    load_snapshot_history,
)
from container_tracker.adapters import (
    DigitrafficAisAdapter,
    ImfPortWatchAdapter,
    MaerskApiAdapter,
    MockLiveAdapter,
    NoaaWeatherAdapter,
    collect_byok_adapters,
)
from container_tracker.config import AppSettings, configure_corporate_tls, get_settings
from container_tracker.engine import (
    build_change_logs,
    build_route_geometry,
    compute_arrival_waves,
    compute_carrier_scorecards,
    compute_journey_legs,
    compute_lane_analytics,
    reconcile_eta,
    resolve_lane_std_lt,
    score_container_risk,
)
from container_tracker.inputs import (
    REFERENCE_NOW_UTC,
    FileInputAdapter,
    InputDataset,
    SnowflakeInputAdapter,
    SyntheticInputAdapter,
    build_default_std_lts,
    get_synthetic_vessel_telemetry,
)
from container_tracker.models.analytics import ControlTowerPayload, FleetKPIs, WhatIfShock
from container_tracker.models.dcsa import AdapterHealth, EventClassifier
from container_tracker.models.domain import (
    ChokepointSignal,
    LaneStdLT,
    MilestoneScope,
    PaceStatus,
    PortCongestion,
    TrackedContainer,
    VesselPosition,
    WeatherAlert,
)
from container_tracker.storage import SnapshotDB

logger = logging.getLogger(__name__)
_MAERSK_ENRICH_CAP = 50


def _load_dataset(
    *,
    source: str,
    input_path: str | Path | None,
    std_lt_path: str | Path | None,
    target_milestone: MilestoneScope | None,
    cache_parquet: str | Path | None,
    seed: int,
    settings: AppSettings,
) -> tuple[InputDataset, datetime]:
    src = source.strip().lower()
    default_ms = target_milestone or MilestoneScope(settings.default_milestone)
    if src == "synthetic":
        return SyntheticInputAdapter(seed=seed).load(), REFERENCE_NOW_UTC
    if src in {"csv", "excel", "xlsx", "parquet", "file"}:
        if not input_path:
            raise ValueError(f"--input path is required when --source={source}")
        ds = FileInputAdapter(
            input_path=input_path,
            std_lt_path=std_lt_path,
            default_milestone=default_ms,
        ).load()
        return ds, datetime.now(UTC)
    if src == "snowflake":
        ds = SnowflakeInputAdapter(
            settings=settings,
            cache_parquet=cache_parquet,
            default_milestone=default_ms,
        ).load()
        return ds, datetime.now(UTC)
    raise ValueError(f"Unsupported data source: {source!r}")


def _merge_std_lt_overrides(
    base: list[LaneStdLT],
    overrides: list[LaneStdLT] | None,
) -> list[LaneStdLT]:
    merged = {
        (s.pol_locode.upper(), s.pod_locode.upper(), s.carrier_scac.upper(), s.route_regime): s
        for s in (base or build_default_std_lts())
    }
    for ov in overrides or []:
        key = (ov.pol_locode.upper(), ov.pod_locode.upper(), ov.carrier_scac.upper(), ov.route_regime)
        merged[key] = ov
    return list(merged.values())


def _apply_arri_eta_events(container: Any, new_evs: list[Any]) -> None:
    """Append deduplicated events and update carrier POD ETA/milestone from POD-matched ARRI."""
    seen_ids = {e.event_id for e in container.events}
    deduped: list[Any] = []
    for ev in new_evs:
        if ev.event_id not in seen_ids:
            seen_ids.add(ev.event_id)
            deduped.append(ev)
    container.events.extend(deduped)
    pod_u = container.pod_locode.strip().upper()
    elig = [
        e for e in deduped
        if e.event_code.upper() == "ARRI"
        and e.event_classifier in (EventClassifier.EST, EventClassifier.PLN, EventClassifier.ACT)
    ]
    pod_arri = [e for e in elig if (e.location_locode or "").strip().upper() == pod_u]
    chosen = pod_arri or [e for e in elig if not (e.location_locode or "").strip()]
    if chosen:
        container.carrier_eta_utc = max(chosen, key=lambda e: e.event_datetime_utc).event_datetime_utc
        container.carrier_eta_milestone = MilestoneScope.VESSEL_POD_BERTH


def _enrich_maersk_containers(
    maersk: MaerskApiAdapter,
    containers: list[Any],
    *,
    max_containers: int = _MAERSK_ENRICH_CAP,
) -> None:
    """Enrich MAEU containers via Maersk DCSA v2.2 Track & Trace with Vessel Schedules fallback."""
    sched_cache: dict[tuple[str, str, str], list[Any]] = {}
    maeu_ctns = [x for x in containers if x.carrier_scac.strip().upper() == "MAEU"]
    if len(maeu_ctns) > max_containers:
        logger.warning(
            "Maersk live enrichment truncated to first %d of %d MAEU containers in this pass.",
            max_containers,
            len(maeu_ctns),
        )
    for c in maeu_ctns[:max_containers]:
        fetched: list[Any] = []
        need_sched = not c.container_id
        if c.container_id:
            res = maersk.fetch_container_events(container_id=c.container_id)
            fetched.extend(res)
            need_sched = bool(res.bco_restricted or not res)
        if need_sched and c.vessel_imo:
            skey = (c.vessel_imo, c.pod_locode.upper(), c.voyage_number or "")
            if skey not in sched_cache:
                sched_cache[skey] = maersk.fetch_vessel_schedule(
                    c.vessel_imo, pod_locode=c.pod_locode, voyage_no=c.voyage_number
                )
            fetched.extend(sched_cache[skey])
        if not fetched:
            continue
        _apply_arri_eta_events(c, fetched)


def _collect_live_or_offline_feeds(
    *, live_feeds: bool, dataset: InputDataset, as_of_utc: datetime, settings: AppSettings
) -> tuple[list[ChokepointSignal], list[PortCongestion], list[WeatherAlert], dict[str, VesselPosition], list[AdapterHealth]]:
    health: list[AdapterHealth] = []
    vessels: dict[str, VesselPosition] = (
        get_synthetic_vessel_telemetry() if dataset.source_name.startswith("synthetic") else {}
    )
    cache_dir = settings.db_path.parent / "feed_cache"
    maersk = MaerskApiAdapter(settings=settings, cache_dir=cache_dir, timeout_seconds=settings.http_timeout_sec)
    carrier_byoks, commercial_ais = collect_byok_adapters(settings)
    cids = [c.container_id for c in dataset.containers if c.container_id]
    fleet_imos = {c.vessel_imo for c in dataset.containers if c.vessel_imo}
    imos = sorted(fleet_imos)

    if not live_feeds:
        chokes, ports, weather, mock_h = MockLiveAdapter(as_of=as_of_utc).fetch_risk_signals()
        health.extend([mock_h, maersk.health()])
        for adapter in carrier_byoks:
            _, h = adapter.fetch_events([])
            if h.mode == "unconfigured":
                health.append(h)
        _, ais_h = commercial_ais.fetch_positions([])
        if ais_h.mode == "unconfigured":
            health.append(ais_h)
        return chokes, ports, weather, vessels, health

    configure_corporate_tls()
    ttl_sec = settings.cache_ttl_hours * 3600.0

    imf = ImfPortWatchAdapter(cache_dir=cache_dir, timeout_seconds=settings.http_timeout_sec, ttl_seconds=ttl_sec)
    chokes, ports, _, imf_h = imf.fetch_risk_signals()
    health.append(imf_h)

    noaa = NoaaWeatherAdapter(cache_dir=cache_dir, timeout_seconds=min(6.0, settings.http_timeout_sec))
    weather, noaa_h = noaa.fetch_weather_alerts()
    health.append(noaa_h)

    mmsi_to_imo = {v.mmsi: v.imo for v in dataset.vessels if v.mmsi}
    digi = DigitrafficAisAdapter(
        cache_dir=cache_dir, timeout_seconds=min(6.0, settings.http_timeout_sec), mmsi_to_imo=mmsi_to_imo
    )
    digi_pos, digi_h = digi.fetch_positions(imos=imos)
    health.append(digi_h)
    for pos in digi_pos:
        if pos.imo in fleet_imos:
            vessels[pos.imo] = pos

    comm_pos, comm_h = commercial_ais.fetch_positions(imos=imos)
    health.append(comm_h)
    for pos in comm_pos:
        vessels[pos.imo] = pos

    if maersk.is_configured:
        cap = int(getattr(settings, "maersk_enrich_cap", _MAERSK_ENRICH_CAP))
        _enrich_maersk_containers(maersk, dataset.containers, max_containers=cap)
    health.append(maersk.health())

    events_by_cid: dict[str, list[Any]] = defaultdict(list)
    for adapter in carrier_byoks:
        evs, h = adapter.fetch_events(cids)
        health.append(h)
        for ev in evs:
            if ev.equipment_reference:
                events_by_cid[ev.equipment_reference].append(ev)

    if events_by_cid:
        for c in dataset.containers:
            if c.container_id and c.container_id in events_by_cid:
                _apply_arri_eta_events(c, events_by_cid[c.container_id])

    return chokes, ports, weather, vessels, health


def run_control_tower(
    *,
    source: str = "synthetic",
    input_path: str | Path | None = None,
    std_lt_path: str | Path | None = None,
    live_feeds: bool = False,
    scenario: str = "baseline",
    shock: WhatIfShock | None = None,
    target_milestone: MilestoneScope | None = None,
    std_lt_overrides: list[LaneStdLT] | None = None,
    cache_parquet: str | Path | None = None,
    persist_snapshots: bool = False,
    db_path: str | Path | None = None,
    seed: int = 42,
    settings: AppSettings | None = None,
) -> ControlTowerPayload:
    """Execute the full Container Control Tower analytics, risk, and routing pipeline."""
    cfg = settings or get_settings()
    dataset, as_of_utc = _load_dataset(
        source=source,
        input_path=input_path,
        std_lt_path=std_lt_path,
        target_milestone=target_milestone,
        cache_parquet=cache_parquet,
        seed=seed,
        settings=cfg,
    )
    std_lts = _merge_std_lt_overrides(dataset.std_lts, std_lt_overrides)
    chokes, ports, weather, vessel_pos_map, health = _collect_live_or_offline_feeds(
        live_feeds=live_feeds,
        dataset=dataset,
        as_of_utc=as_of_utc,
        settings=cfg,
    )
    scenario_key = scenario.strip().lower()
    containers, vessel_pos_map, chokes, ports, weather = apply_disruption_scenario(
        scenario_key, dataset.containers, vessel_pos_map, chokes, ports, weather
    )
    active_shock = shock if shock is not None else WhatIfShock()
    containers, vessel_pos_map, chokes, ports = apply_what_if_shock(
        active_shock, containers, vessel_pos_map, chokes, ports
    )

    lanes, calibrations = compute_lane_analytics(dataset.historical, std_lts, as_of_utc=as_of_utc)
    lane_map = {(m.pol_locode, m.pod_locode, m.carrier_scac, m.route_regime): m for m in lanes}
    port_map = {p.locode.upper(): p for p in ports}
    vessel_meta_map = {v.imo: v for v in dataset.vessels}

    tracked: list[TrackedContainer] = []
    for c in containers:
        vpos = vessel_pos_map.get(c.vessel_imo) if c.vessel_imo else None
        vmeta = vessel_meta_map.get(c.vessel_imo) if c.vessel_imo else None
        active_regime = vpos.route_regime if vpos else c.route_regime
        lane_std = resolve_lane_std_lt(std_lts, c.pol_locode, c.pod_locode, c.carrier_scac, active_regime)
        pod_cong = port_map.get(c.pod_locode.upper())
        slip_hist = dataset.slip_histories.get(c.shipment_ref)

        eta = reconcile_eta(
            c, as_of_utc=as_of_utc, vessel=vpos, vessel_meta=vmeta, lane_std=lane_std,
            port_congestion=pod_cong, chokepoints=chokes, weather_alerts=weather,
            target_milestone=target_milestone, slip_history=slip_hist,
        )
        geom = build_route_geometry(c, eta, vessel=vpos, chokepoints=chokes)
        rem_tuples = [(pt[0], pt[1]) for pt in geom["remaining_coords"]]
        lane_metric = lane_map.get((c.pol_locode.upper(), c.pod_locode.upper(), c.carrier_scac.upper(), active_regime))
        risk = score_container_risk(
            c, eta, as_of_utc=as_of_utc, vessel=vpos, port_congestion=pod_cong, chokepoints=chokes,
            weather_alerts=weather, remaining_coords=rem_tuples, lane_metrics=lane_metric,
        )
        tc = TrackedContainer(
            input=c, vessel=vpos, eta=eta, risk=risk,
            route_coords=geom["route_coords"], ghost_route_coords=geom["ghost_route_coords"],
            completed_coords=geom["completed_coords"], remaining_coords=geom["remaining_coords"],
            chokepoints_crossed=geom["chokepoints_crossed"],
            diversion_extra_nm=geom["diversion_extra_nm"], diversion_extra_days=geom["diversion_extra_days"],
        )
        tc.journey_legs = compute_journey_legs(tc, lane_std)
        tracked.append(tc)

    tracked.sort(key=lambda t: (-t.risk.priority_score, -t.risk.total_score))
    vessel_groups = build_vessel_groups(tracked)
    arrival_waves = compute_arrival_waves(tracked, ports)
    carrier_scorecards = compute_carrier_scorecards(tracked, lanes)

    diffs = [t.eta.diff_exp_vs_sys_days for t in tracked]
    kpis = FleetKPIs(
        total_containers=len(tracked),
        total_vessels=len(vessel_groups),
        faster_count=sum(1 for t in tracked if t.eta.pace_status == PaceStatus.FASTER),
        on_pace_count=sum(1 for t in tracked if t.eta.pace_status == PaceStatus.ON_PACE),
        slower_count=sum(1 for t in tracked if t.eta.pace_status == PaceStatus.SLOWER),
        lagging_count=sum(1 for t in tracked if t.eta.pace_status == PaceStatus.LAGGING),
        silent_slip_count=sum(1 for t in tracked if t.eta.silent_slip),
        avg_diff_vs_sys_days=round(sum(diffs) / max(1, len(diffs)), 2),
        total_dnd_exposure_usd=round(sum(t.risk.dnd.total_exposure_usd for t in tracked), 2),
        congested_ports_count=sum(1 for p in ports if p.anchorage_wait_days >= 2.5),
        active_chokepoint_alerts=sum(1 for cp in chokes if cp.status != "NORMAL"),
        critical_risk_count=sum(1 for t in tracked if t.risk.band == "CRITICAL"),
    )
    ticker = build_ticker_events(
        vessel_groups, tracked, chokes, ports, weather=weather, arrival_waves=arrival_waves, scenario=scenario_key
    )
    effective_db = db_path or cfg.db_path
    snap_hist = load_snapshot_history(effective_db, [t.input.shipment_ref for t in tracked])
    avail_dates, default_since, change_logs = build_change_logs(tracked, as_of_utc, snapshot_history=snap_hist)

    payload = ControlTowerPayload(
        generated_at_utc=as_of_utc, source_mode=dataset.source_name, scenario_name=scenario_key,
        kpis=kpis, containers=tracked, vessels=vessel_groups, lanes=lanes, calibrations=calibrations,
        chokepoints=chokes, port_congestions=ports, weather_alerts=weather, adapters_health=health,
        ticker_events=ticker, arrival_waves=arrival_waves, carrier_scorecards=carrier_scorecards,
        active_shock=active_shock, available_since_dates=avail_dates, default_since_date=default_since,
        change_logs=change_logs,
    )

    if persist_snapshots:
        try:
            with SnapshotDB(effective_db) as db:
                db.save_payload_snapshots(payload)
        except (duckdb.IOException, duckdb.ConnectionException) as exc:
            logger.warning("Skipping DuckDB snapshot persistence at %s due to lock/IO error: %s", effective_db, exc)

    return payload


__all__ = ["VALID_SCENARIOS", "WhatIfShock", "export_payload_csvs", "run_control_tower"]
