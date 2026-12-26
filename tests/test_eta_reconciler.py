"""Tests for 5-Clock ETA Reconciler, Ship Pace Engine, Silent Slip, and Sea Routing."""

from __future__ import annotations

import warnings
from datetime import UTC, datetime, timedelta

import pytest

from container_tracker.engine import sea_router as sr
from container_tracker.engine.eta_reconciler import build_route_geometry, reconcile_eta
from container_tracker.models.dcsa import (
    DCSAEvent,
    EventClassifier,
    EventType,
    TelemetryMode,
    TrackingFidelity,
)
from container_tracker.models.domain import (
    ChokepointSignal,
    ContainerInput,
    LaneStdLT,
    LifecycleStage,
    MilestoneScope,
    PaceStatus,
    PortCongestion,
    RouteRegime,
    VesselInput,
    VesselPosition,
)

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def _make_container(**overrides: object) -> ContainerInput:
    base: dict[str, object] = {
        "shipment_ref": "CT-TEST-01",
        "container_id": "CSQU3054383",
        "carrier_scac": "MAEU",
        "vessel_imo": "9074729",
        "vessel_name": "MV TEST EXPRESS",
        "pol_locode": "CNSHA",
        "pod_locode": "NLRTM",
        "route_regime": RouteRegime.SUEZ,
        "stage": LifecycleStage.S3_IN_TRANSIT,
        "tracking_fidelity": TrackingFidelity.CONTAINER_LIVE,
        "atd_utc": NOW - timedelta(days=20),
        "system_eta_utc": NOW + timedelta(days=13),
        "system_eta_milestone": MilestoneScope.VESSEL_POD_BERTH,
        "carrier_eta_utc": NOW + timedelta(days=13),
        "inland_dray_days": 3.0,
    }
    base.update(overrides)
    return ContainerInput(**base)  # type: ignore[arg-type]


def _make_vessel(**overrides: object) -> VesselPosition:
    base: dict[str, object] = {
        "imo": "9074729",
        "vessel_name": "MV TEST EXPRESS",
        "lat": 12.6,
        "lon": 43.4,
        "sog_kn": 17.0,
        "cog_deg": 320.0,
        "expected_sog_kn": 17.0,
        "telemetry_mode": TelemetryMode.LIVE_COASTAL_AIS,
        "fix_age_hours": 0.5,
        "route_regime": RouteRegime.SUEZ,
        "last_updated_utc": NOW - timedelta(hours=0.5),
    }
    base.update(overrides)
    return VesselPosition(**base)  # type: ignore[arg-type]


class TestFiveClocksAndAlignment:
    def test_five_clocks_sign_convention_and_quantiles(self) -> None:
        std = LaneStdLT(
            pol_locode="CNSHA",
            pod_locode="NLRTM",
            carrier_scac="MAEU",
            route_regime=RouteRegime.SUEZ,
            std_lt_op_days=33.0,
            std_lt_buf_days=4.0,
            pod_dwell_days=4.0,
            inland_dray_days=3.0,
        )
        # Late container (+Xd)
        late_c = _make_container(
            system_eta_utc=NOW + timedelta(days=10),
            carrier_eta_utc=NOW + timedelta(days=16),
        )
        v_slow = _make_vessel(lat=5.5, lon=80.0, sog_kn=13.5, expected_sog_kn=17.0)
        eta_late = reconcile_eta(late_c, as_of_utc=NOW, vessel=v_slow, lane_std=std)
        assert eta_late.diff_exp_vs_sys_days > 1.0
        assert eta_late.expected_p50_pod_utc <= eta_late.expected_p80_pod_utc <= eta_late.expected_p90_pod_utc
        assert eta_late.ais_eta_pod_utc is not None
        assert eta_late.carrier_eta_pod_utc is not None

        # Early / Faster container (-Xd)
        early_c = _make_container(
            system_eta_utc=NOW + timedelta(days=10),
            carrier_eta_utc=NOW + timedelta(days=6),
        )
        v_fast = _make_vessel(lat=46.0, lon=-8.0, sog_kn=19.8, expected_sog_kn=17.0)
        eta_early = reconcile_eta(early_c, as_of_utc=NOW, vessel=v_fast, lane_std=std)
        assert eta_early.diff_exp_vs_sys_days <= -1.0
        assert eta_early.pace_status == PaceStatus.FASTER

    def test_pod_to_dc_milestone_alignment_bridge(self) -> None:
        std = LaneStdLT(
            pol_locode="CNSHA",
            pod_locode="NLRTM",
            carrier_scac="MAEU",
            route_regime=RouteRegime.SUEZ,
            std_lt_op_days=33.0,
            std_lt_buf_days=4.0,
            pod_dwell_days=4.0,
            inland_dray_days=3.0,
        )
        # System ETA is DC Delivery (+7d after berth: 4d dwell + 3d inland)
        c = _make_container(
            system_eta_utc=NOW + timedelta(days=20),
            system_eta_milestone=MilestoneScope.DC_DELIVERY,
            carrier_eta_utc=NOW + timedelta(days=13),
            carrier_eta_milestone=MilestoneScope.VESSEL_POD_BERTH,
            inland_dray_days=3.0,
        )
        eta_dc = reconcile_eta(c, as_of_utc=NOW, lane_std=std, target_milestone=MilestoneScope.DC_DELIVERY)
        assert eta_dc.target_milestone == MilestoneScope.DC_DELIVERY
        # Aligned at POD Berth: system_eta_pod == 20 - 7 == 13 == carrier_eta_pod
        assert eta_dc.system_eta_pod_utc == NOW + timedelta(days=13)
        assert eta_dc.carrier_eta_pod_utc == NOW + timedelta(days=13)
        assert eta_dc.diff_car_vs_sys_days == 0.0
        assert (eta_dc.expected_p50_target_utc - eta_dc.expected_p50_pod_utc).total_seconds() == pytest.approx(
            7.0 * 86400.0
        )

    def test_anchor_hierarchy(self) -> None:
        t_po = NOW - timedelta(days=26)
        t_gate = NOW - timedelta(days=24)
        t_etd = NOW - timedelta(days=21)
        t_atd = NOW - timedelta(days=20)

        e_atd = reconcile_eta(_make_container(atd_utc=t_atd, etd_utc=t_etd, gate_in_utc=t_gate, po_ship_date_utc=t_po), as_of_utc=NOW)
        assert e_atd.anchor_type == "ATD"
        assert e_atd.anchor_utc == t_atd

        e_etd = reconcile_eta(_make_container(atd_utc=None, etd_utc=t_etd, gate_in_utc=t_gate, po_ship_date_utc=t_po), as_of_utc=NOW)
        assert e_etd.anchor_type == "ETD"
        assert e_etd.anchor_utc == t_etd

        e_gate = reconcile_eta(_make_container(atd_utc=None, etd_utc=None, gate_in_utc=t_gate, po_ship_date_utc=t_po), as_of_utc=NOW)
        assert e_gate.anchor_type == "GATE_IN"
        assert e_gate.anchor_utc == t_gate

        e_po = reconcile_eta(_make_container(atd_utc=None, etd_utc=None, gate_in_utc=None, po_ship_date_utc=t_po), as_of_utc=NOW)
        assert e_po.anchor_type == "PO_SHIP"
        assert e_po.anchor_utc == t_po

        e_inf = reconcile_eta(_make_container(atd_utc=None, etd_utc=None, gate_in_utc=None, po_ship_date_utc=None), as_of_utc=NOW)
        assert e_inf.anchor_type == "INFERRED"

    def test_dcsa_arri_classifier_precedence_and_utc_normalization(self) -> None:
        from container_tracker.pipeline import _apply_arri_eta_events

        t_act = NOW + timedelta(days=9)
        t_est_early = NOW + timedelta(days=11)
        t_est_late = NOW + timedelta(days=12)
        t_pln = NOW + timedelta(days=15)

        ev_pln = DCSAEvent(
            event_id="EV-PLN", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.PLN,
            event_datetime_utc=t_pln, event_code="ARRI", location_locode="NLRTM",
        )
        ev_est_early = DCSAEvent(
            event_id="EV-EST-1", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.EST,
            event_datetime_utc=t_est_early, event_code="ARRI", location_locode="NLRTM",
        )
        ev_est_late = DCSAEvent(
            event_id="EV-EST-2", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.EST,
            event_datetime_utc=t_est_late, event_code="ARRI", location_locode="NLRTM",
        )
        ev_act = DCSAEvent(
            event_id="EV-ACT", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.ACT,
            event_datetime_utc=t_act, event_code="ARRI", location_locode="NLRTM",
        )

        # EST beats later PLN, and latest EST wins among ESTs
        c_est = _make_container(carrier_eta_utc=None, events=[ev_pln, ev_est_early, ev_est_late])
        assert reconcile_eta(c_est, as_of_utc=NOW).carrier_eta_pod_utc == t_est_late

        # ACT beats later EST/PLN in reconcile_eta
        c_act = _make_container(carrier_eta_utc=None, events=[ev_pln, ev_est_late, ev_act])
        assert reconcile_eta(c_act, as_of_utc=NOW).carrier_eta_pod_utc == t_act

        # _apply_arri_eta_events preserves ACT across subsequent EST batches and handles naive datetimes
        c_pipe = _make_container(carrier_eta_utc=None, carrier_eta_milestone=MilestoneScope.DC_DELIVERY, events=[])
        ev_act_naive = DCSAEvent(
            event_id="EV-ACT-NAIVE", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.ACT,
            event_datetime_utc=t_act.replace(tzinfo=None), event_code="ARRI", location_locode="NLRTM",
        )
        _apply_arri_eta_events(c_pipe, [ev_pln, ev_act_naive])
        assert c_pipe.carrier_eta_utc == t_act and c_pipe.carrier_eta_utc.tzinfo == UTC
        assert c_pipe.carrier_eta_milestone == MilestoneScope.VESSEL_POD_BERTH

        ev_unloc_est = DCSAEvent(
            event_id="EV-UNLOC-EST", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.EST,
            event_datetime_utc=t_est_late, event_code="ARRI", location_locode=None,
        )
        _apply_arri_eta_events(c_pipe, [ev_est_late, ev_unloc_est])
        assert c_pipe.carrier_eta_utc == t_act

        ev_depa = DCSAEvent(
            event_id="EV-DEPA", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.ACT,
            event_datetime_utc=NOW - timedelta(days=2), event_code="DEPA", location_locode="CNSHA",
        )
        _apply_arri_eta_events(c_pipe, [ev_depa])
        assert c_pipe.carrier_eta_utc == t_act


class TestPhysicsGuardsAndSilentSlip:
    def test_spoof_filter_rejects_over_30kn_and_spoof_mode(self) -> None:
        c = _make_container()
        v_spoof = _make_vessel(sog_kn=38.5)
        eta = reconcile_eta(c, as_of_utc=NOW, vessel=v_spoof)
        assert eta.ais_eta_pod_utc is None
        assert eta.ais_confidence == 0.0

        v_flag = _make_vessel(sog_kn=16.0, telemetry_mode=TelemetryMode.SPOOF_SUSPECT)
        eta2 = reconcile_eta(c, as_of_utc=NOW, vessel=v_flag)
        assert eta2.ais_eta_pod_utc is None
        assert eta2.ais_confidence == 0.0

    def test_sog_decay_with_fix_age(self) -> None:
        c = _make_container()
        vmeta = VesselInput(imo="9074729", vessel_name="MV TEST", carrier_scac="MAEU", design_speed_kn=18.5)
        v_fresh = _make_vessel(sog_kn=11.0, fix_age_hours=0.5, last_updated_utc=NOW - timedelta(hours=0.5))
        v_stale = _make_vessel(sog_kn=11.0, fix_age_hours=120.0, last_updated_utc=NOW - timedelta(hours=120.0))

        e_fresh = reconcile_eta(c, as_of_utc=NOW, vessel=v_fresh, vessel_meta=vmeta)
        e_stale = reconcile_eta(c, as_of_utc=NOW, vessel=v_stale, vessel_meta=vmeta)
        assert e_fresh.ais_confidence > e_stale.ais_confidence
        assert e_stale.ais_confidence == pytest.approx(0.368, abs=0.02)

    def test_ts_detach_dcsa_and_vessel_proxy_geofence(self) -> None:
        # 1. DCSA ACT TS_DISC without subsequent LOAD
        ev_disc = DCSAEvent(
            event_id="EV-1",
            event_type=EventType.EQUIPMENT,
            event_classifier=EventClassifier.ACT,
            event_datetime_utc=NOW - timedelta(days=1),
            event_code="TS_DISC",
            location_locode="SGSIN",
        )
        c_dcsa = _make_container(transshipment_ports=["SGSIN"], events=[ev_disc])
        eta_dcsa = reconcile_eta(c_dcsa, as_of_utc=NOW, vessel=_make_vessel())
        assert eta_dcsa.possible_ts_detach is True
        assert eta_dcsa.ais_eta_pod_utc is None

        # 2. VESSEL_PROXY vessel has already sailed >80nm closer to POD past T/S hub SGSIN
        c_proxy = _make_container(
            container_id=None,
            tracking_fidelity=TrackingFidelity.VESSEL_PROXY,
            transshipment_ports=["SGSIN"],
        )
        v_past_ts = _make_vessel(lat=20.0, lon=38.0)  # Red Sea, far past SGSIN toward NLRTM
        eta_proxy = reconcile_eta(c_proxy, as_of_utc=NOW, vessel=v_past_ts)
        assert eta_proxy.possible_ts_detach is True
        assert eta_proxy.ais_eta_pod_utc is None

    def test_anti_double_count_anchorage_and_cape_diversion(self) -> None:
        c_cape = _make_container(route_regime=RouteRegime.CAPE, carrier_eta_utc=NOW + timedelta(days=20))
        v_cape = _make_vessel(lat=-34.5, lon=18.0, route_regime=RouteRegime.CAPE)
        cp_suez = ChokepointSignal(
            id="suez", name="Suez Canal", lat=30.585, lon=32.345, radius_km=400.0,
            status="CRITICAL", disruption_score=90.0, avg_delay_days=11.0,
        )
        eta_no_cp = reconcile_eta(c_cape, as_of_utc=NOW, vessel=v_cape, chokepoints=[])
        eta_with_cp = reconcile_eta(c_cape, as_of_utc=NOW, vessel=v_cape, chokepoints=[cp_suez])
        assert eta_with_cp.expected_p50_pod_utc == eta_no_cp.expected_p50_pod_utc

        # Anchorage wait: when live_anch increases by +3d above baseline, P50 rises by <= +3.5d (never +6d double-counted)
        cong_low = PortCongestion(locode="NLRTM", name="Rotterdam", lat=51.95, lon=4.05, anchorage_wait_days=1.0, pod_dwell_days=3.5)
        cong_high = PortCongestion(locode="NLRTM", name="Rotterdam", lat=51.95, lon=4.05, anchorage_wait_days=4.0, pod_dwell_days=3.5)
        e_low = reconcile_eta(_make_container(), as_of_utc=NOW, vessel=_make_vessel(), port_congestion=cong_low)
        e_high = reconcile_eta(_make_container(), as_of_utc=NOW, vessel=_make_vessel(), port_congestion=cong_high)
        delta_d = (e_high.expected_p50_pod_utc - e_low.expected_p50_pod_utc).total_seconds() / 86400.0
        assert 2.0 <= delta_d <= 3.5

    def test_silent_slip_all_three_triggers(self) -> None:
        # Trigger 1: AIS trails Carrier ETA by >2.0d with c_ais >= 0.55
        c1 = _make_container(carrier_eta_utc=NOW + timedelta(days=10))
        v1 = _make_vessel(lat=1.2, lon=103.8, sog_kn=13.0, fix_age_hours=0.5)  # Near Singapore -> >20d away
        e1 = reconcile_eta(c1, as_of_utc=NOW, vessel=v1)
        assert e1.silent_slip is True
        assert e1.pace_status == PaceStatus.SILENT_SLIP
        assert e1.silent_slip_reason and "AIS physics trails Carrier ETA" in e1.silent_slip_reason

        # Trigger 2: T/S connection margin < 18h
        c2 = _make_container(transshipment_ports=["SGSIN"], ts_connection_margin_hours=12.0)
        e2 = reconcile_eta(c2, as_of_utc=NOW, vessel=None)
        assert e2.silent_slip is True
        assert e2.pace_status == PaceStatus.SILENT_SLIP
        assert e2.silent_slip_reason and "18h" in e2.silent_slip_reason

        # Trigger 3: Kinematic impossibility (needs >22 kn even when AIS is stale/low confidence)
        c3 = _make_container(carrier_eta_utc=NOW + timedelta(days=4))
        v3 = _make_vessel(lat=1.2, lon=103.8, sog_kn=16.0, fix_age_hours=180.0)  # low c_ais, ~8300nm > 4d*528nm
        e3 = reconcile_eta(c3, as_of_utc=NOW, vessel=v3)
        assert e3.silent_slip is True
        assert e3.silent_slip_reason and "Kinematic impossibility" in e3.silent_slip_reason


class TestPaceStatesAndSeaRouting:
    def test_all_pace_statuses_and_ghost_position(self) -> None:
        # ON_PACE
        c_on = _make_container(system_eta_utc=NOW + timedelta(days=13), carrier_eta_utc=NOW + timedelta(days=13))
        e_on = reconcile_eta(c_on, as_of_utc=NOW, vessel=None)
        assert e_on.pace_status == PaceStatus.ON_PACE
        assert -90.0 <= e_on.expected_pos_lat <= 90.0
        assert -180.0 <= e_on.expected_pos_lon <= 180.0

        # SLOWER (+1.0..+4.0d)
        c_slow = _make_container(system_eta_utc=NOW + timedelta(days=13), carrier_eta_utc=NOW + timedelta(days=16))
        e_slow = reconcile_eta(c_slow, as_of_utc=NOW, vessel=None)
        assert e_slow.pace_status == PaceStatus.SLOWER

        # LAGGING (> +4.0d)
        c_lag = _make_container(system_eta_utc=NOW + timedelta(days=10), carrier_eta_utc=NOW + timedelta(days=18))
        e_lag = reconcile_eta(c_lag, as_of_utc=NOW, vessel=None)
        assert e_lag.pace_status == PaceStatus.LAGGING

    def test_searoute_suez_vs_cape_distance_delta_and_ghost_arc(self) -> None:
        ports = sr.load_port_catalog()
        sha = (ports["CNSHA"]["lat"], ports["CNSHA"]["lon"])
        rtm = (ports["NLRTM"]["lat"], ports["NLRTM"]["lon"])

        suez_coords, suez_nm = sr.compute_sea_route(sha, rtm, regime="SUEZ")
        cape_coords, cape_nm = sr.compute_sea_route(sha, rtm, regime="CAPE")
        assert len(suez_coords) >= 10
        assert len(cape_coords) >= 10
        assert cape_nm - suez_nm > 2_000.0

        c_cape = _make_container(route_regime=RouteRegime.CAPE)
        eta = reconcile_eta(c_cape, as_of_utc=NOW, vessel=_make_vessel(lat=-34.5, lon=18.0, route_regime=RouteRegime.CAPE))
        geom = build_route_geometry(c_cape, eta, vessel=_make_vessel(lat=-34.5, lon=18.0, route_regime=RouteRegime.CAPE))
        assert len(geom["ghost_route_coords"]) >= 10
        assert geom["diversion_extra_nm"] > 2_000.0
        assert geom["diversion_extra_days"] > 5.0

    def test_cape_routing_from_red_sea_avoids_empty_path_and_overland_fallback(self) -> None:
        from container_tracker.pipeline import run_control_tower

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            coords, total_nm = sr.compute_sea_route((18.03, 40.39), (51.955, 4.055), regime="CAPE", persist=False)
            assert not [w for w in caught if "No path found" in str(w.message)]
            assert len(coords) >= 10
            assert min(lat for _, lat in coords) < -30.0
            assert total_nm > 9_000.0

            fb_cape, fb_cape_nm = sr._fallback_maritime_route((18.03, 40.39), (51.955, 4.055), "CAPE")
            assert len(fb_cape) >= 8
            assert min(lat for _, lat in fb_cape) < -30.0
            assert fb_cape_nm > 9_000.0

            fb_suez, fb_suez_nm = sr._fallback_maritime_route((16.94, 54.00), (51.955, 4.055), "SUEZ")
            assert len(fb_suez) >= 8
            assert fb_suez_nm > 5_000.0

            payload = run_control_tower(source="synthetic", live_feeds=False, scenario="red_sea_escalation")
            assert not [w for w in caught if "No path found" in str(w.message)]
            europa = [c for c in payload.containers if c.input.vessel_name and "EUROPA" in c.input.vessel_name]
            assert europa
            for c in europa:
                assert c.eta.remaining_nm > 9_000.0
                assert c.eta.progress_pct < 35.0
