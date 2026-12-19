"""Comprehensive v2 feature verification: corridors, waves, scorecards, briefs, shocks, CLI, Streamlit."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from click.testing import CliRunner
from streamlit.testing.v1 import AppTest

from container_tracker.cli import main
from container_tracker.engine import (
    build_exec_brief_html,
    build_exec_brief_markdown,
    compute_arrival_waves,
    compute_carrier_scorecards,
    compute_sea_route,
    load_port_catalog,
)
from container_tracker.engine.arrival_waves import resolve_carrier_name
from container_tracker.inputs.base import PORT_ALIASES, normalize_locode
from container_tracker.models.analytics import LaneMetrics, WhatIfShock
from container_tracker.models.domain import PortCongestion, RouteRegime
from container_tracker.pipeline import VALID_SCENARIOS, run_control_tower

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STREAMLIT_APP = PROJECT_ROOT / "src" / "container_tracker" / "streamlit_app.py"


class TestSouthAsiaTurkeyDenmarkCorridors:
    def test_corridor_ports_present_in_catalog(self) -> None:
        catalog = load_port_catalog()
        required_origins = ("PKKHI", "PKBQM", "BDCGP", "INNSA", "INMUN", "VNSGN", "TRIZM")
        required_dests = ("DKAAR", "DKCPH", "DKFRC", "DEHAM", "NLRTM")
        for code in (*required_origins, *required_dests):
            assert code in catalog, f"Missing port {code} in ports_unlocode_core.json"
            assert -90.0 <= float(catalog[code]["lat"]) <= 90.0
            assert -180.0 <= float(catalog[code]["lon"]) <= 180.0

    def test_unlocode_aliases_for_south_asia_turkey_denmark(self) -> None:
        cases = {
            "Chattogram": "BDCGP",
            "Chittagong": "BDCGP",
            "København": "DKCPH",
            "Copenhagen": "DKCPH",
            "Karachi": "PKKHI",
            "Port Qasim": "PKBQM",
            "Nhava Sheva": "INNSA",
            "JNPT": "INNSA",
            "Mundra": "INMUN",
            "Cat Lai": "VNSGN",
            "Ho Chi Minh": "VNSGN",
            "Aliaga": "TRIZM",
            "Izmir": "TRIZM",
            "Aarhus": "DKAAR",
            "Fredericia": "DKFRC",
        }
        for raw, expected in cases.items():
            assert normalize_locode(raw) == expected, f"Alias {raw!r} did not resolve to {expected}"
        assert "CHATTOGRAM" in PORT_ALIASES
        assert "KØBENHAVN" in PORT_ALIASES

    def test_real_searoute_paths_for_fashion_corridors(self) -> None:
        catalog = load_port_catalog()
        corridors = [
            ("PKKHI", "DKAAR", RouteRegime.CAPE),
            ("PKKHI", "DKAAR", RouteRegime.SUEZ),
            ("BDCGP", "DKAAR", RouteRegime.CAPE),
            ("INNSA", "DKCPH", RouteRegime.SUEZ),
            ("VNSGN", "DEHAM", RouteRegime.CAPE),
            ("TRIZM", "NLRTM", RouteRegime.DIRECT),
        ]
        for pol, pod, regime in corridors:
            p_pol = (float(catalog[pol]["lat"]), float(catalog[pol]["lon"]))
            p_pod = (float(catalog[pod]["lat"]), float(catalog[pod]["lon"]))
            coords_lonlat, total_nm = compute_sea_route(p_pol, p_pod, regime=regime)
            assert len(coords_lonlat) >= 15, f"Too few searoute waypoints for {pol}->{pod} ({regime})"
            assert total_nm > 1000.0
            if regime == RouteRegime.CAPE:
                # Cape reroute must dip into southern hemisphere near South Africa
                assert min(lat for _, lat in coords_lonlat) < -20.0

    def test_synthetic_fleet_covers_global_multi_corridors(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        pols = {c.input.pol_locode for c in payload.containers}
        pods = {c.input.pod_locode for c in payload.containers}
        assert {"CNSHA", "CNYTN", "INNSA", "VNSGN", "KRPUS", "SGSIN", "MYTPP", "TRIZM"}.issubset(pols)
        assert {"NLRTM", "DEHAM", "GBFXT", "USLAX", "USNYC", "SEGOT", "DKAAR", "DKFRC", "BEANR"}.issubset(pods)
        assert len(payload.containers) == 42
        assert len(payload.vessels) >= 12


class TestArrivalWavesAndCarrierScorecards:
    def test_arrival_waves_48h_crunch_detection_and_extra_dd(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        assert compute_arrival_waves([], []) == []
        assert len(payload.arrival_waves) > 0

        # Craft 3 containers arriving at DKAAR within 36 hours across 2 calendar days
        base_dt = datetime(2026, 7, 1, 18, 0, tzinfo=UTC)
        sample = [c.model_copy(deep=True) for c in payload.containers[:4]]
        offsets_h = [0, 14, 30, 140]  # first 3 within 48h -> CRUNCH; 4th isolated -> NORMAL
        for idx, (ctn, hrs) in enumerate(zip(sample, offsets_h, strict=True)):
            ctn.input.shipment_ref = f"WAVE-{idx + 1}"
            ctn.input.pod_locode = "DKAAR"
            ctn.eta.expected_p50_pod_utc = base_dt + timedelta(hours=hrs)
            ctn.risk.dnd.daily_burn_rate_usd = 200.0

        high_cong = [
            PortCongestion(
                locode="DKAAR",
                name="Aarhus",
                lat=56.15,
                lon=10.22,
                anchorage_wait_days=2.8,
                ships_at_anchor=11,
                congestion_index=72.0,
                trend="WORSENING",
            )
        ]
        low_cong = [high_cong[0].model_copy(update={"anchorage_wait_days": 0.4, "congestion_index": 20.0})]

        waves_hi = compute_arrival_waves(sample, high_cong)
        waves_lo = compute_arrival_waves(sample, low_cong)

        crunch_days_hi = [w for w in waves_hi if w.is_crunch]
        assert len(crunch_days_hi) == 3  # July 1, 2, 3 all sit inside the 30h (<=48h) 3-CTN crunch window
        assert all(w.crunch_severity == "CRUNCH" for w in crunch_days_hi)
        assert all(w.estimated_extra_dd_usd > 0.0 for w in crunch_days_hi)

        # Higher port congestion must amplify the estimated extra D&D surge cost
        hi_sum = sum(w.estimated_extra_dd_usd for w in crunch_days_hi)
        lo_sum = sum(w.estimated_extra_dd_usd for w in waves_lo if w.is_crunch)
        assert hi_sum > lo_sum > 0.0

        # Isolated 4th container with low congestion should be NORMAL with $0 extra D&D
        isolated = [w for w in waves_lo if "WAVE-4" in w.container_refs]
        assert len(isolated) == 1
        assert isolated[0].is_crunch is False
        assert isolated[0].crunch_severity == "NORMAL"
        assert isolated[0].estimated_extra_dd_usd == 0.0

    def test_carrier_scorecards_grades_human_names_and_active_fallback(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        cards = payload.carrier_scorecards
        assert len(cards) >= 4
        for card in cards:
            assert card.grade in {"A", "B", "C", "D"}
            assert card.carrier_name != ""
            if card.carrier_scac == "MAEU":
                assert card.carrier_name == "Maersk"
            if card.carrier_scac == "MSCU":
                assert card.carrier_name == "MSC"

        assert resolve_carrier_name("CMDU") == "CMA CGM"
        assert resolve_carrier_name("HLCU") == "Hapag-Lloyd"
        assert resolve_carrier_name("ONEY") == "ONE"

        # Active-fleet fallback when completed_shipments == 0 (no historical lanes)
        fallback_cards = compute_carrier_scorecards(payload.containers, lanes=[])
        assert len(fallback_cards) >= 4
        assert all(c.completed_shipments == 0 for c in fallback_cards)
        assert any(c.reliability_pm2_pct > 0.0 for c in fallback_cards)

        # Verify Grade A vs Grade D separation under synthetic extremes
        good = payload.containers[0].model_copy(deep=True)
        good.input.carrier_scac = "MAEU"
        good.eta.diff_exp_vs_sys_days = -0.5
        good.eta.silent_slip = False
        good.risk.total_score = 12.0

        bad = payload.containers[1].model_copy(deep=True)
        bad.input.carrier_scac = "ZIMU"
        bad.eta.diff_exp_vs_sys_days = 11.5
        bad.eta.silent_slip = True
        bad.risk.total_score = 88.0

        bad_lane = LaneMetrics(
            lane_id="PKKHI-DKAAR-ZIMU-CAPE",
            pol_locode="PKKHI",
            pod_locode="DKAAR",
            carrier_scac="ZIMU",
            route_regime=RouteRegime.CAPE,
            sample_size=12,
            otr_pm1_pct=15.0,
            otr_pm2_pct=25.0,
            p10_days=34.0,
            p50_days=44.0,
            p80_days=51.0,
            p90_days=55.0,
            std_lt_op_days=35.0,
            std_lt_buf_days=4.0,
            std_lt_bias_days=9.0,
            tail_ratio=1.25,
            ts_roll_rate_pct=30.0,
            pod_dwell_p50=5.0,
            dd_breach_rate_pct=40.0,
            quadrant="BROKEN_LANE",
            verdict="Broken",
        )
        extreme = {c.carrier_scac: c for c in compute_carrier_scorecards([good, bad], [bad_lane])}
        assert extreme["MAEU"].grade == "A"
        assert extreme["ZIMU"].grade == "D"


class TestExecBriefGenerators:
    def test_markdown_and_html_exec_brief_zero_cdn_and_print_ready(self) -> None:
        shock = WhatIfShock(speed_delta_kn=-2.0, pod_congestion_extra_days=1.5, free_time_delta_days=-1)
        payload = run_control_tower(
            source="synthetic",
            live_feeds=False,
            scenario="typhoon_south_china_sea",
            shock=shock,
        )
        md = build_exec_brief_markdown(payload)
        doc = build_exec_brief_html(payload)

        for heading in (
            "## 1. Fleet Pace Balance",
            "## 2. Top 5 Urgent Containers",
            "## 3. Active Chokepoints & Arrival Wave Crunches",
            "## 4. Carrier Scorecard",
            "## 5. Top ERP Std-LT Calibration Actions",
        ):
            assert heading in md
        assert "Active What-If Shock" in md
        assert "Speed -2.0 kn" in md
        assert "typhoon_south_china_sea" in md

        assert "<!DOCTYPE html>" in doc
        assert "@media print" in doc
        assert "@page" in doc
        assert "Active What-If Shock" in doc
        assert "#FAF8F5" in doc.upper() and "#1D1A17" in doc.upper()
        # Strictly zero external CDN URLs or remote tags
        assert not re.search(r"https?://", doc, re.IGNORECASE)

        # Verify Streamlit Nordic Editorial config exists and uses warm alabaster light theme
        st_cfg = (PROJECT_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
        assert 'base = "light"' in st_cfg and "#FAF8F5" in st_cfg.upper()


class TestScenariosAndCustomShocks:
    def test_all_six_scenarios_execute_with_distinct_impacts(self) -> None:
        assert len(VALID_SCENARIOS) == 6
        expected = {
            "baseline",
            "red_sea_escalation",
            "rotterdam_strike",
            "panama_drought",
            "us_east_port_strike",
            "typhoon_south_china_sea",
        }
        assert set(VALID_SCENARIOS) == expected

        results = {
            sc: run_control_tower(source="synthetic", live_feeds=False, scenario=sc)
            for sc in VALID_SCENARIOS
        }
        base = results["baseline"]

        # US East Port Strike increases USNYC/USSAV anchorage waits & injects strike ticker
        us_strike = results["us_east_port_strike"]
        base_nyc = next(p for p in base.port_congestions if p.locode == "USNYC")
        strike_nyc = next(p for p in us_strike.port_congestions if p.locode == "USNYC")
        assert strike_nyc.anchorage_wait_days >= base_nyc.anchorage_wait_days + 4.0
        assert any("STRIKE" in str(ev).upper() for ev in us_strike.ticker_events)

        # Typhoon South China Sea injects Cat-4 HAIKUI-SIM alert & slows fleet / raises risk
        typhoon = results["typhoon_south_china_sea"]
        assert any("HAIKUI" in w.name.upper() or "TYPHOON" in w.name.upper() for w in typhoon.weather_alerts)
        assert typhoon.kpis.avg_diff_vs_sys_days > base.kpis.avg_diff_vs_sys_days

        # Red Sea escalation increases avg diff vs ERP across Asia-EU share and triggers critical risk
        red_sea = results["red_sea_escalation"]
        assert red_sea.kpis.avg_diff_vs_sys_days > base.kpis.avg_diff_vs_sys_days + 1.5
        assert red_sea.kpis.critical_risk_count > base.kpis.critical_risk_count

        # Rotterdam strike increases NLRTM dwell and fleet D&D burn
        rtm = results["rotterdam_strike"]
        assert rtm.kpis.total_dnd_exposure_usd > base.kpis.total_dnd_exposure_usd

    def test_custom_what_if_shock_overrides_shift_etas_and_dnd(self) -> None:
        base = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        stressed = run_control_tower(
            source="synthetic",
            live_feeds=False,
            scenario="baseline",
            shock=WhatIfShock(
                speed_delta_kn=-3.0,
                pod_congestion_extra_days=3.0,
                free_time_delta_days=-2,
                chokepoint_extra_days=2.0,
            ),
        )
        assert stressed.active_shock.speed_delta_kn == -3.0
        assert stressed.active_shock.pod_congestion_extra_days == 3.0
        assert stressed.active_shock.free_time_delta_days == -2
        assert stressed.kpis.avg_diff_vs_sys_days > base.kpis.avg_diff_vs_sys_days + 1.0
        assert stressed.kpis.total_dnd_exposure_usd > base.kpis.total_dnd_exposure_usd

        # Speeding up fleet reduces average delay vs ERP
        boosted = run_control_tower(
            source="synthetic",
            live_feeds=False,
            scenario="baseline",
            shock=WhatIfShock(speed_delta_kn=3.0),
        )
        assert boosted.kpis.avg_diff_vs_sys_days < base.kpis.avg_diff_vs_sys_days


class TestCliBriefAndStreamlitV2:
    def test_cli_brief_and_run_with_shock_flags(self, tmp_path: Path) -> None:
        runner = CliRunner()
        brief_dir = tmp_path / "brief_out"
        res_brief = runner.invoke(
            main,
            ["brief", "--source", "synthetic", "--scenario", "typhoon_south_china_sea", "--out-dir", str(brief_dir)],
        )
        assert res_brief.exit_code == 0, res_brief.output
        md_file = brief_dir / "exec_brief.md"
        html_file = brief_dir / "exec_brief.html"
        assert md_file.exists() and "Morning Standup Brief" in md_file.read_text(encoding="utf-8")
        html_txt = html_file.read_text(encoding="utf-8")
        assert html_file.exists() and "@media print" in html_txt
        assert not re.search(r"https?://", html_txt, re.IGNORECASE)

        shock_html = tmp_path / "shocked.html"
        res_run = runner.invoke(
            main,
            [
                "run",
                "--source",
                "synthetic",
                "--offline",
                "--scenario",
                "us_east_port_strike",
                "--speed-delta",
                "-2.0",
                "--pod-delay",
                "2.0",
                "--free-time-delta",
                "-1",
                "--chokepoint-delay",
                "1.5",
                "--output",
                str(shock_html),
            ],
        )
        assert res_run.exit_code == 0, res_run.output
        assert shock_html.exists() and shock_html.stat().st_size > 100_000

    def test_streamlit_v2_five_tabs_scenarios_and_shocks(self) -> None:
        at = AppTest.from_file(str(STREAMLIT_APP), default_timeout=40)
        at.run()
        assert len(at.exception) == 0, f"Exceptions: {at.exception}"
        assert len(at.error) == 0, f"Errors: {[e.value for e in at.error]}"

        # Verify 5-tab layout including Arrival Waves & Carrier Scorecard + Morning Brief
        tab_labels = [t.label for t in at.tabs]
        assert len(tab_labels) == 5
        assert any("Arrival Waves" in lbl and "Carrier Scorecard" in lbl for lbl in tab_labels)
        assert any("Morning Brief" in lbl for lbl in tab_labels)

        # Verify all 6 scenarios exposed in sidebar selectbox
        scenario_box = next(sb for sb in at.sidebar.selectbox if "Scenario" in sb.label)
        assert len(scenario_box.options) == 6
        assert any("Typhoon" in opt for opt in scenario_box.options)
        assert any("US East" in opt for opt in scenario_box.options)

        # Switch to typhoon_south_china_sea and apply shock sliders
        scenario_box.select("typhoon_south_china_sea").run()
        assert len(at.exception) == 0 and len(at.error) == 0

        speed_slider = next(s for s in at.sidebar.slider if "Speed" in s.label)
        pod_slider = next(s for s in at.sidebar.slider if "POD Congestion" in s.label)
        ft_slider = next(s for s in at.sidebar.slider if "Free-Time" in s.label)
        speed_slider.set_value(-2.5)
        pod_slider.set_value(2.0)
        ft_slider.set_value(-1).run()
        assert len(at.exception) == 0, f"Exceptions after shock sliders: {at.exception}"
        assert len(at.error) == 0

        # Switch to us_east_port_strike as well
        scenario_box = next(sb for sb in at.sidebar.selectbox if "Scenario" in sb.label)
        scenario_box.select("us_east_port_strike").run()
        assert len(at.exception) == 0 and len(at.error) == 0
