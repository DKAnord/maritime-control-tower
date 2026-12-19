"""Tests for 7-factor Soft-Veto Risk Scorer, D&D Tariffs, and Priority Triage."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from container_tracker.engine.eta_reconciler import reconcile_eta
from container_tracker.engine.risk_scorer import score_container_risk
from container_tracker.engine.tariffs import (
    compute_dnd_exposure,
    compute_last_free_day,
    count_elapsed_days,
    resolve_carrier_tariff,
)
from container_tracker.models.dcsa import TelemetryMode
from container_tracker.models.domain import (
    ChokepointSignal,
    ContainerInput,
    LifecycleStage,
    PortCongestion,
    RouteRegime,
    VesselPosition,
    WeatherAlert,
)
from container_tracker.pipeline import run_control_tower

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


class TestSoftVetoRiskScorer:
    def test_soft_veto_bounds_and_exact_additive_driver_sum_across_fleet(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        assert len(payload.containers) == 42
        assert payload.kpis.total_dnd_exposure_usd > 0.0
        for tc in payload.containers:
            r = tc.risk
            assert 0.0 <= r.total_score <= 100.0
            assert 0.0 <= r.priority_score <= 100.0
            assert len(r.drivers) >= 1
            for drv in r.drivers:
                assert drv.contribution_pts == pytest.approx(drv.base_pts + drv.veto_pts, abs=0.02)
            driver_sum = sum(d.contribution_pts for d in r.drivers)
            assert driver_sum == pytest.approx(r.total_score, abs=0.05)

            veto_drivers = [d for d in r.drivers if d.veto_pts > 0.0]
            assert len(veto_drivers) <= 1

    def test_single_extreme_factor_triggers_soft_veto_lift(self) -> None:
        c = ContainerInput(
            shipment_ref="CT-VETO",
            container_id="CSQU3054383",
            carrier_scac="MAEU",
            pol_locode="CNSHA",
            pod_locode="NLRTM",
            route_regime=RouteRegime.SUEZ,
            stage=LifecycleStage.S3_IN_TRANSIT,
            atd_utc=NOW - timedelta(days=15),
            system_eta_utc=NOW + timedelta(days=15),
            carrier_eta_utc=NOW + timedelta(days=15),
            transshipment_ports=["SGSIN"],
            ts_connection_margin_hours=10.0,  # Critical T/S -> raw=90
        )
        eta = reconcile_eta(c, as_of_utc=NOW)
        storm = WeatherAlert(
            id="WX-1", name="Typhoon Alpha", lat=20.0, lon=118.0, radius_km=600.0,
            severity="EXTREME", max_wave_m=10.5, max_wind_kn=110.0,
        )
        cp = ChokepointSignal(
            id="bab_el_mandeb", name="Bab el-Mandeb", lat=12.6, lon=43.3, radius_km=300.0,
            status="CRITICAL", disruption_score=90.0, avg_delay_days=11.0,
        )
        rem = [(118.0, 20.0), (43.3, 12.6)]
        risk = score_container_risk(
            c, eta, as_of_utc=NOW, chokepoints=[cp], weather_alerts=[storm], remaining_coords=rem
        )
        assert risk.total_score >= 50.0
        top = risk.drivers[0]
        assert top.veto_pts > 25.0
        assert sum(d.contribution_pts for d in risk.drivers) == pytest.approx(risk.total_score, abs=0.05)

    def test_priority_triage_ordering_favors_critical_stockout_breach(self) -> None:
        c_crit = ContainerInput(
            shipment_ref="CT-CRIT",
            container_id="CSQU3054383",
            carrier_scac="MAEU",
            pol_locode="CNSHA",
            pod_locode="NLRTM",
            route_regime=RouteRegime.CAPE,
            stage=LifecycleStage.S3_IN_TRANSIT,
            atd_utc=NOW - timedelta(days=20),
            system_eta_utc=NOW + timedelta(days=10),
            carrier_eta_utc=NOW + timedelta(days=18),
            criticality_tier="CRITICAL",
            cargo_value_usd=350_000.0,
            stockout_date=(NOW + timedelta(days=12)).date(),
        )
        c_low = ContainerInput(
            shipment_ref="CT-LOW",
            container_id="CSQU3054383",
            carrier_scac="MAEU",
            pol_locode="CNSHA",
            pod_locode="NLRTM",
            route_regime=RouteRegime.DIRECT,
            stage=LifecycleStage.S3_IN_TRANSIT,
            atd_utc=NOW - timedelta(days=20),
            system_eta_utc=NOW + timedelta(days=10),
            carrier_eta_utc=NOW + timedelta(days=10),
            criticality_tier="LOW",
            cargo_value_usd=25_000.0,
            stockout_date=None,
        )
        r_crit = score_container_risk(c_crit, reconcile_eta(c_crit, as_of_utc=NOW), as_of_utc=NOW)
        r_low = score_container_risk(c_low, reconcile_eta(c_low, as_of_utc=NOW), as_of_utc=NOW)
        assert r_crit.priority_score > r_low.priority_score + 25.0
        assert any("STOCKOUT_BREACH" in pb for pb in r_crit.playbooks)

    def test_ais_spoof_and_congestion_contribute_to_risk(self) -> None:
        c = ContainerInput(
            shipment_ref="CT-SPOOF",
            carrier_scac="MAEU",
            pol_locode="CNSHA",
            pod_locode="NLRTM",
            system_eta_utc=NOW + timedelta(days=12),
            carrier_eta_utc=NOW + timedelta(days=12),
        )
        v = VesselPosition(
            imo="9074729", vessel_name="MV SPOOF", lat=30.0, lon=32.0,
            sog_kn=36.0, cog_deg=315.0, telemetry_mode=TelemetryMode.SPOOF_SUSPECT,
        )
        cong = PortCongestion(
            locode="NLRTM", name="Rotterdam", lat=51.95, lon=4.05,
            anchorage_wait_days=5.2, vessels_waiting=30, congestion_index=90.0,
            trend="WORSENING", pod_dwell_days=6.0,
        )
        eta = reconcile_eta(c, as_of_utc=NOW, vessel=v, port_congestion=cong)
        risk = score_container_risk(c, eta, as_of_utc=NOW, vessel=v, port_congestion=cong)
        codes = {d.code: d for d in risk.drivers}
        assert codes["AIS_BEHAVIOR"].raw_score >= 62.0
        assert codes["PORT_CONGESTION"].raw_score >= 90.0


class TestDndTariffs:
    def test_40rf_reefer_1_5x_multiplier_and_20ft_0_75x(self) -> None:
        disc = date(2026, 6, 1)
        as_of = date(2026, 6, 8)
        gate_out = date(2026, 6, 10)  # 9 calendar days -> 5 chargeable days (free=4)
        empty_ret = date(2026, 6, 12)

        std_40hc = compute_dnd_exposure(
            port_discharge_date=disc, as_of_date=as_of,
            projected_gate_out_date=gate_out, projected_empty_return_date=empty_ret,
            equipment_type="40HC", carrier_scac="MAEU", free_days_demurrage=4,
        )
        rf_40rf = compute_dnd_exposure(
            port_discharge_date=disc, as_of_date=as_of,
            projected_gate_out_date=gate_out, projected_empty_return_date=empty_ret,
            equipment_type="40RF", carrier_scac="MAEU", free_days_demurrage=4,
        )
        dry_20ft = compute_dnd_exposure(
            port_discharge_date=disc, as_of_date=as_of,
            projected_gate_out_date=gate_out, projected_empty_return_date=empty_ret,
            equipment_type="20FT", carrier_scac="MAEU", free_days_demurrage=4,
        )
        assert std_40hc.demurrage_usd > 0
        assert rf_40rf.demurrage_usd == pytest.approx(std_40hc.demurrage_usd * 1.5, rel=1e-3)
        assert rf_40rf.port_storage_usd == pytest.approx(std_40hc.port_storage_usd * 1.5, rel=1e-3)
        assert dry_20ft.demurrage_usd == pytest.approx(std_40hc.demurrage_usd * 0.75, rel=1e-3)

    def test_combined_vs_split_dnd(self) -> None:
        disc = date(2026, 6, 1)
        as_of = date(2026, 6, 5)
        gate_out = date(2026, 6, 8)   # 7 days at port
        empty_ret = date(2026, 6, 17) # 9 days detention, 16 days total

        split = compute_dnd_exposure(
            port_discharge_date=disc, as_of_date=as_of,
            projected_gate_out_date=gate_out, projected_empty_return_date=empty_ret,
            carrier_scac="MAEU", combined_dnd=False, free_days_demurrage=4, free_days_detention=6,
        )
        comb = compute_dnd_exposure(
            port_discharge_date=disc, as_of_date=as_of,
            projected_gate_out_date=gate_out, projected_empty_return_date=empty_ret,
            carrier_scac="MAEU", combined_dnd=True, free_days_demurrage=4, free_days_detention=6,
        )
        assert split.combined_dnd is False
        assert split.demurrage_usd > 0
        assert split.detention_usd > 0
        assert comb.combined_dnd is True
        assert comb.detention_usd == 0.0
        assert comb.projected_demurrage_days > split.projected_demurrage_days

    def test_calendar_vs_working_days_and_multicurrency(self) -> None:
        # 2026-06-05 is Friday; 2026-06-08 is Monday -> 3 calendar days vs 1 working day
        fri = date(2026, 6, 5)
        mon = date(2026, 6, 8)
        assert count_elapsed_days(fri, mon, "CALENDAR") == 3
        assert count_elapsed_days(fri, mon, "WORKING") == 1
        assert compute_last_free_day(fri, 2, "CALENDAR") == date(2026, 6, 7)
        assert compute_last_free_day(fri, 2, "WORKING") == date(2026, 6, 9)

        usd_t = resolve_carrier_tariff("MAEU", currency="USD")
        eur_t = resolve_carrier_tariff("MAEU", currency="EUR")
        assert usd_t.currency == "USD"
        assert eur_t.currency == "EUR"
        assert eur_t.demurrage_tiers[0].rate_per_day < usd_t.demurrage_tiers[0].rate_per_day

        exp_eur = compute_dnd_exposure(
            port_discharge_date=date(2026, 6, 1), as_of_date=date(2026, 6, 8),
            projected_gate_out_date=date(2026, 6, 10), carrier_scac="MAEU", currency="EUR",
            calendar_mode="WORKING",
        )
        assert exp_eur.currency == "EUR"
        assert exp_eur.calendar_mode == "WORKING"
