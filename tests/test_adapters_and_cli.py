"""Tests for Live/Offline Adapters, Circuit Breakers, CLI Commands, and DuckDB SnapshotDB."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
from click.testing import CliRunner

from container_tracker.adapters.base import CircuitBreaker, FileTTLCache
from container_tracker.adapters.carrier_byok import (
    DirectDCSACarrierAdapter,
    SafeCubeAdapter,
    ShipsGoAdapter,
    VesselFinderDatalasticAdapter,
)
from container_tracker.adapters.digitraffic_ais import DigitrafficAisAdapter
from container_tracker.adapters.imf_portwatch import ImfPortWatchAdapter
from container_tracker.adapters.mock_live import MockLiveAdapter
from container_tracker.adapters.noaa_weather import NoaaWeatherAdapter
from container_tracker.cli import main
from container_tracker.pipeline import VALID_SCENARIOS, run_control_tower
from container_tracker.storage.snapshot_db import SnapshotDB


class TestAdaptersAndCircuitBreaker:
    def test_mock_live_adapter_determinism(self) -> None:
        a1 = MockLiveAdapter()
        a2 = MockLiveAdapter()
        c1, p1, w1, h1 = a1.fetch_risk_signals()
        c2, p2, w2, h2 = a2.fetch_risk_signals()
        assert [x.model_dump() for x in c1] == [x.model_dump() for x in c2]
        assert [x.model_dump() for x in p1] == [x.model_dump() for x in p2]
        assert [x.model_dump() for x in w1] == [x.model_dump() for x in w2]
        assert h1.ok and h2.ok and h1.mode == "fallback"

        v1, vh1 = a1.fetch_positions()
        v2, vh2 = a2.fetch_positions()
        assert len(v1) == 1 and v1[0].model_dump() == v2[0].model_dump()
        assert vh1.ok and vh2.ok

    def test_circuit_breaker_and_timeout_fallback(self, tmp_path: Path) -> None:
        breaker = CircuitBreaker(name="test_feed", failure_threshold=2, reset_timeout_seconds=60.0)
        assert breaker.allow_request() is True
        breaker.record_failure("timeout 1")
        assert breaker.allow_request() is True
        breaker.record_failure("timeout 2")
        assert breaker.is_open() is True
        assert breaker.allow_request() is False
        assert "open" in breaker.status_summary()

        # Simulate network timeout across all 3 keyless HTTPS adapters
        err_client = MagicMock()
        err_client.__enter__.return_value.get.side_effect = httpx.ConnectTimeout("simulated timeout")

        imf_breaker = CircuitBreaker(name="imf", failure_threshold=2)
        imf = ImfPortWatchAdapter(cache=FileTTLCache(tmp_path / "imf"), breaker=imf_breaker)
        with patch("container_tracker.adapters.imf_portwatch.build_corporate_http_client", return_value=err_client):
            chokes, ports, _, h1 = imf.fetch_risk_signals()
            assert h1.mode == "fallback" and h1.ok is False
            assert len(chokes) >= 2 and len(ports) >= 10
            _, _, _, h2 = imf.fetch_risk_signals()
            assert imf_breaker.is_open() is True
            # Third call blocked immediately by open circuit
            _, _, _, h3 = imf.fetch_risk_signals()
            assert "Circuit open" in h3.message

        noaa = NoaaWeatherAdapter(cache=FileTTLCache(tmp_path / "noaa"))
        with patch("container_tracker.adapters.noaa_weather.build_corporate_http_client", return_value=err_client):
            alerts, nh = noaa.fetch_weather_alerts()
            assert nh.mode == "fallback" and nh.ok is False and len(alerts) >= 1

        digi = DigitrafficAisAdapter(cache=FileTTLCache(tmp_path / "digi"))
        with patch("container_tracker.adapters.digitraffic_ais.build_corporate_http_client", return_value=err_client):
            pos, dh = digi.fetch_positions()
            assert dh.mode == "fallback" and dh.ok is False and pos == []

    def test_byok_adapters_unconfigured_health(self) -> None:
        clean_env = {
            k: ""
            for k in (
                "DCSA_CARRIER_API_BASE_URL",
                "DCSA_BASE_URL",
                "DCSA_API_KEY",
                "DCSA_CLIENT_ID",
                "DCSA_CLIENT_SECRET",
                "DCSA_TOKEN_URL",
                "SAFECUBE_API_KEY",
                "SHIPSGO_API_KEY",
                "VESSELFINDER_API_KEY",
                "DATALASTIC_API_KEY",
            )
        }
        with patch.dict(os.environ, clean_env, clear=False):
            for adapter in (DirectDCSACarrierAdapter(), SafeCubeAdapter(), ShipsGoAdapter()):
                evs, health = adapter.fetch_events(["CSQU3054383"])
                assert evs == []
                assert health.mode == "unconfigured"
                assert health.ok is True
                assert health.setup_hint

            pos, ais_h = VesselFinderDatalasticAdapter().fetch_positions(["9074729"])
            assert pos == []
            assert ais_h.mode == "unconfigured"
            assert ais_h.ok is True
            assert ais_h.setup_hint


class TestCliAndSnapshotDb:
    def test_cli_demo_run_all_scenarios_calibrate_and_doctor(self, tmp_path: Path) -> None:
        runner = CliRunner()

        # 1. demo
        demo_html = tmp_path / "demo.html"
        res_demo = runner.invoke(main, ["demo", "--output", str(demo_html)])
        assert res_demo.exit_code == 0, res_demo.output
        assert demo_html.exists() and demo_html.stat().st_size > 50_000
        assert "MARITIME CONTROL TOWER SUMMARY" in res_demo.output

        # 2. run across all 4 scenarios + CSV export
        for sc in VALID_SCENARIOS:
            out_html = tmp_path / f"{sc}.html"
            csv_dir = tmp_path / f"csv_{sc}"
            res = runner.invoke(
                main,
                ["run", "--source", "synthetic", "--offline", "--scenario", sc, "--output", str(out_html), "--export-csv", str(csv_dir)],
            )
            assert res.exit_code == 0, f"{sc} failed: {res.output}"
            assert out_html.exists()
            assert (csv_dir / "fleet_eta_summary.csv").exists()
            assert (csv_dir / "calibrated_std_lt.csv").exists()

        # 3. calibrate
        cal_csv = tmp_path / "cal.csv"
        res_cal = runner.invoke(main, ["calibrate", "--source", "synthetic", "--output", str(cal_csv)])
        assert res_cal.exit_code == 0, res_cal.output
        assert cal_csv.exists()
        assert "ERP STANDARD LEAD-TIME CALIBRATION AUDIT" in res_cal.output

        # 4. doctor --offline
        res_doc = runner.invoke(main, ["doctor", "--offline"])
        assert res_doc.exit_code == 0, res_doc.output
        assert "ENVIRONMENT & TLS DOCTOR" in res_doc.output
        assert "Network checks skipped (--offline)" in res_doc.output

    def test_duckdb_snapshot_db_persistence_and_ttl_cache(self, tmp_path: Path) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        db_file = tmp_path / "test_ct.duckdb"
        with SnapshotDB(db_file) as db:
            saved = db.save_payload_snapshots(payload)
            assert saved == 42

            first_ref = payload.containers[0].input.shipment_ref
            hist = db.get_slip_history(first_ref, days=14)
            assert len(hist) == 1
            assert hist[0].diff_vs_sys_days == payload.containers[0].eta.diff_exp_vs_sys_days

            # Cache put/get
            db.put_cache("portwatch_test", {"ok": True, "count": 8}, ttl_hours=2.0)
            val, ts = db.get_cache("portwatch_test")
            assert val == {"ok": True, "count": 8}
            assert ts is not None

            # Expired cache returns None unless allow_stale=True
            db.put_cache("expired_key", {"old": 1}, ttl_hours=-1.0)
            val_exp, ts_exp = db.get_cache("expired_key", allow_stale=False)
            assert val_exp is None and ts_exp is not None
            val_stale, _ = db.get_cache("expired_key", allow_stale=True)
            assert val_stale == {"old": 1}

            # Verify upsert on second day grows history cleanly
            payload2 = payload.model_copy(
                update={"generated_at_utc": payload.generated_at_utc + timedelta(days=1)}
            )
            assert db.save_payload_snapshots(payload2) == 42
            hist2 = db.get_slip_history(first_ref, days=14)
            assert len(hist2) == 2
            assert hist2[0].date < hist2[1].date
            assert datetime.now(UTC).year >= 2026
