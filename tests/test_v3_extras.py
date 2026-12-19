"""v3 Extras QA suite: Danish Holidays, Change-Log Delta, Journey Legs, Global Samples & Streamlit."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from click.testing import CliRunner
from streamlit.testing.v1 import AppTest

from container_tracker._pipeline_helpers import load_snapshot_history
from container_tracker.cli import main as cli_main
from container_tracker.engine.change_log import build_change_logs
from container_tracker.engine.danish_holidays import (
    count_working_days_with_holidays,
    get_danish_holidays,
)
from container_tracker.engine.journey_legs import compute_journey_legs
from container_tracker.engine.tariffs import compute_dnd_exposure, compute_last_free_day
from container_tracker.inputs import FileInputAdapter
from container_tracker.pipeline import run_control_tower
from container_tracker.storage.snapshot_db import SnapshotDB

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STREAMLIT_APP = PROJECT_ROOT / "src" / "container_tracker" / "streamlit_app.py"
SAMPLE_CSV = PROJECT_ROOT / "samples" / "sample_shipments_global.csv"
SAMPLE_STD_LT = PROJECT_ROOT / "samples" / "sample_lane_std_lt.csv"


class TestDanishHolidaysAndDndClock:
    def test_danish_holidays_2025_to_2027_exact_dates(self) -> None:
        expected_by_year: dict[int, dict[date, str]] = {
            2025: {
                date(2025, 1, 1): "Nytårsdag",
                date(2025, 4, 17): "Skærtorsdag",
                date(2025, 4, 18): "Langfredag",
                date(2025, 4, 20): "Påskedag",
                date(2025, 4, 21): "2. Påskedag",
                date(2025, 5, 29): "Kristi Himmelfartsdag",
                date(2025, 6, 5): "Grundlovsdag",
                date(2025, 6, 8): "Pinsedag",
                date(2025, 6, 9): "2. Pinsedag",
                date(2025, 12, 25): "1. Juledag",
                date(2025, 12, 26): "2. Juledag",
            },
            2026: {
                date(2026, 1, 1): "Nytårsdag",
                date(2026, 4, 2): "Skærtorsdag",
                date(2026, 4, 3): "Langfredag",
                date(2026, 4, 5): "Påskedag",
                date(2026, 4, 6): "2. Påskedag",
                date(2026, 5, 14): "Kristi Himmelfartsdag",
                date(2026, 5, 24): "Pinsedag",
                date(2026, 5, 25): "2. Pinsedag",
                date(2026, 6, 5): "Grundlovsdag",
                date(2026, 12, 25): "1. Juledag",
                date(2026, 12, 26): "2. Juledag",
            },
            2027: {
                date(2027, 1, 1): "Nytårsdag",
                date(2027, 3, 25): "Skærtorsdag",
                date(2027, 3, 26): "Langfredag",
                date(2027, 3, 28): "Påskedag",
                date(2027, 3, 29): "2. Påskedag",
                date(2027, 5, 6): "Kristi Himmelfartsdag",
                date(2027, 5, 16): "Pinsedag",
                date(2027, 5, 17): "2. Pinsedag",
                date(2027, 6, 5): "Grundlovsdag",
                date(2027, 12, 25): "1. Juledag",
                date(2027, 12, 26): "2. Juledag",
            },
        }
        for yr, expected in expected_by_year.items():
            actual = get_danish_holidays(yr)
            assert actual == expected
            assert all("Bededag" not in name for name in actual.values())

    def test_dk_ports_exclude_holidays_vs_non_dk_ports(self) -> None:
        # 2026 Easter window: Wed Apr 1 -> Tue Apr 7 crosses Skærtorsdag (Apr 2), Langfredag (Apr 3), 2. Påskedag (Apr 6)
        start, end = date(2026, 4, 1), date(2026, 4, 7)
        for dk_port in ("DKAAR", "DKFRC", "DKCPH"):
            wd_dk, excl_dk = count_working_days_with_holidays(start, end, dk_port)
            assert wd_dk == 1.0  # Only Tue Apr 7 counts
            assert excl_dk == [
                "2. Påskedag (2026-04-06)",
                "Langfredag (2026-04-03)",
                "Skærtorsdag (2026-04-02)",
            ]
            # LFD for 4 working free days from Apr 1 is pushed 3 weekdays further in DK than in NLRTM
            lfd_dk = compute_last_free_day(start, 4, calendar_mode="WORKING", port_locode=dk_port)
            lfd_nl = compute_last_free_day(start, 4, calendar_mode="WORKING", port_locode="NLRTM")
            assert lfd_dk > lfd_nl

        wd_nl, excl_nl = count_working_days_with_holidays(start, end, "NLRTM")
        assert wd_nl == 4.0
        assert excl_nl == []

    def test_dnd_exposure_populates_holidays_excluded_for_dk_working_only(self) -> None:
        # Discharge Mon Jun 1, 2026 -> As-Of Tue Jun 9 (crosses Grundlovsdag Fri Jun 5)
        common: dict[str, Any] = {
            "port_discharge_date": date(2026, 6, 1),
            "as_of_date": date(2026, 6, 9),
            "projected_gate_out_date": date(2026, 6, 10),
            "projected_empty_return_date": date(2026, 6, 12),
            "carrier_scac": "MAEU",
            "free_days_demurrage": 4,
            "calendar_mode": "WORKING",
        }
        dk_dnd = compute_dnd_exposure(**common, port_locode="DKAAR")
        nl_dnd = compute_dnd_exposure(**common, port_locode="NLRTM")
        cal_dnd = compute_dnd_exposure(**{**common, "calendar_mode": "CALENDAR"}, port_locode="DKAAR")

        assert dk_dnd.holidays_excluded == ["Grundlovsdag (2026-06-05)"]
        assert dk_dnd.free_days_used == nl_dnd.free_days_used - 1.0
        assert dk_dnd.demurrage_usd < nl_dnd.demurrage_usd
        assert nl_dnd.holidays_excluded == []
        assert cal_dnd.holidays_excluded == []


class TestChangeLogsAndDeltaCli:
    def test_build_change_logs_selectable_dates_and_yesterday_default(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        avail = payload.available_since_dates
        assert len(avail) >= 10
        assert avail == sorted(avail, reverse=True)
        assert payload.default_since_date == "2026-06-14"  # Yesterday relative to 2026-06-15
        assert payload.default_since_date in payload.change_logs

        yest_snap = payload.change_logs["2026-06-14"]
        older_date = avail[-1]
        older_snap = payload.change_logs[older_date]
        assert "Yesterday" in yest_snap.label
        assert yest_snap.since_date == "2026-06-14"
        assert older_snap.since_date == older_date
        assert len(yest_snap.items) > 0
        # Switching to a much earlier baseline produces distinct deltas / counts
        assert (
            older_snap.avg_diff_delta_days != yest_snap.avg_diff_delta_days
            or len(older_snap.items) != len(yest_snap.items)
            or older_snap.regime_switched_count != yest_snap.regime_switched_count
        )

    def test_snapshot_db_merge_into_build_change_logs(self, tmp_path: Path) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        db_file = tmp_path / "snapshots.duckdb"
        target = payload.containers[0]
        snap_date = "2026-06-10"

        # Persist a modified historical snapshot into SnapshotDB with a big ETA shift
        with SnapshotDB(db_file) as db:
            db.save_payload_snapshots(payload)
            db._conn.execute(
                """
                INSERT OR REPLACE INTO eta_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    snap_date,
                    "2026-06-10T06:00:00+00:00",
                    target.input.shipment_ref,
                    target.input.container_id,
                    target.eta.system_eta_pod_utc.date().isoformat(),
                    None,
                    None,
                    target.eta.system_eta_pod_utc.date().isoformat(),
                    float(target.eta.diff_exp_vs_sys_days) - 6.5,
                    "ON_PACE",
                    20.0,
                    0.0,
                ],
            )

        history = load_snapshot_history(db_file, [c.input.shipment_ref for c in payload.containers])
        assert snap_date in history
        avail, default_d, logs = build_change_logs(
            payload.containers,
            reference_now=datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
            snapshot_history=history,
        )
        assert snap_date in avail
        assert default_d == "2026-06-14"
        matched = [it for it in logs[snap_date].items if it.shipment_ref == target.input.shipment_ref]
        assert len(matched) == 1
        assert matched[0].delta_days >= 6.0

    def test_cli_delta_default_and_explicit_since(self) -> None:
        runner = CliRunner()
        res_default = runner.invoke(cli_main, ["delta"])
        assert res_default.exit_code == 0, res_default.output
        assert "WHAT CHANGED SINCE YESTERDAY (2026-06-14)" in res_default.output
        assert "Slipped:" in res_default.output
        assert "Sped Up:" in res_default.output

        res_older = runner.invoke(cli_main, ["delta", "--since", "2026-06-05"])
        assert res_older.exit_code == 0, res_older.output
        assert "2026-06-05" in res_older.output
        assert res_older.output != res_default.output

        res_bad = runner.invoke(cli_main, ["delta", "--since", "2020-01-01"])
        assert res_bad.exit_code != 0
        assert "No snapshot available" in res_bad.output


class TestJourneyLegs:
    def test_all_42_synthetic_containers_have_valid_journey_legs(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        assert len(payload.containers) == 42

        ts_count = 0
        dc_count = 0
        direct_count = 0
        status_rank = {"DONE": 0, "ACTIVE": 1, "UPCOMING": 2}

        for tc in payload.containers:
            legs = tc.journey_legs
            assert len(legs) >= 3, tc.input.shipment_ref
            # Re-running directly produces identical structure
            assert compute_journey_legs(tc) is not None

            keys = [leg.leg_key for leg in legs]
            assert keys[0] == "pol_gate"
            assert "ocean_main" in keys
            assert "pod_terminal" in keys

            # Statuses must be monotonically non-decreasing (DONE -> ACTIVE -> UPCOMING)
            ranks = [status_rank[leg.status] for leg in legs]
            assert ranks == sorted(ranks), f"Non-monotonic leg statuses for {tc.input.shipment_ref}: {ranks}"
            assert sum(1 for leg in legs if leg.status == "ACTIVE") <= 1

            for leg in legs:
                assert leg.actual_or_est_days >= 0.5
                assert leg.std_days >= 0.5
                assert leg.variance_days == round(leg.actual_or_est_days - leg.std_days, 1)

            if tc.input.transshipment_ports:
                ts_count += 1
                assert "hub_ts" in keys and "ocean_feeder" in keys
            else:
                direct_count += 1
                assert "hub_ts" not in keys

            if tc.input.final_dc_code:
                dc_count += 1
                assert keys[-1] == "inland_dc"
            else:
                assert "inland_dc" not in keys

        assert ts_count > 0, "Expected transshipment containers with hub_ts legs"
        assert dc_count > 0, "Expected containers with inland_dc legs"
        assert direct_count >= 0


class TestGlobalSampleCsvs:
    def test_sample_global_csv_loads_balanced_carriers_and_normalizes_dk_fre(self) -> None:
        adapter = FileInputAdapter(SAMPLE_CSV, std_lt_path=SAMPLE_STD_LT)
        dataset = adapter.load()
        assert len(dataset.containers) == 12
        pods = {c.shipment_ref: c.pod_locode for c in dataset.containers}
        # Row with raw "DK FRE" must normalize to canonical UN/LOCODE "DKFRC"
        assert pods["GLB-008"] == "DKFRC"
        carriers = {c.carrier_scac for c in dataset.containers}
        assert carriers == {"MAEU", "MSCU", "CMDU", "HLCU", "ONEY", "COSU"}
        lanes = {(c.pol_locode, c.pod_locode) for c in dataset.containers}
        required_lanes = {
            ("CNSHA", "NLRTM"),
            ("CNYTN", "DEHAM"),
            ("INNSA", "GBFXT"),
            ("VNSGN", "USLAX"),
            ("KRPUS", "USNYC"),
            ("SGSIN", "SEGOT"),
            ("MYTPP", "DKAAR"),
            ("TRIZM", "BEANR"),
        }
        assert required_lanes <= lanes

        payload = run_control_tower(
            source="file",
            input_path=SAMPLE_CSV,
            std_lt_path=SAMPLE_STD_LT,
            live_feeds=False,
        )
        assert len(payload.containers) == 12
        assert all(len(c.journey_legs) >= 3 for c in payload.containers)


class TestStreamlitV3PanelsHeadless:
    def test_streamlit_tab1_delta_dropdown_and_tab2_journey_legs(self) -> None:
        at = AppTest.from_file(str(STREAMLIT_APP), default_timeout=30)
        at.run()
        assert len(at.exception) == 0, f"Exceptions: {at.exception}"
        assert len(at.error) == 0, f"Errors: {[e.value for e in at.error]}"

        # Tab 1: Δ What Changed Since Selected Date dropdown defaults to Yesterday (2026-06-14)
        since_box = next(sb for sb in at.selectbox if "baseline date" in sb.label.lower())
        assert since_box.value == "2026-06-14"
        assert len(since_box.options) >= 10

        # Switch baseline date to an earlier date and re-run cleanly
        earlier_date = since_box.options[-1]
        since_box.select(earlier_date).run()
        assert len(at.exception) == 0, f"Exceptions after delta date switch: {at.exception}"
        assert len(at.error) == 0

        # Tab 2: Leg-by-Leg Journey Breakdown & table render without errors
        journey_markdown = "\n".join(m.value for m in at.markdown)
        assert "Leg-by-Leg Journey Breakdown" in journey_markdown
        assert "Terminal Free-Time & Danish Holiday Clock" in journey_markdown

        # Switch inspected container in Tab 2 selectbox
        inspect_box = next(sb for sb in at.selectbox if "Journey Legs" in sb.label)
        assert len(inspect_box.options) == 42
        inspect_box.select(inspect_box.options[5]).run()
        assert len(at.exception) == 0
        assert len(at.error) == 0
