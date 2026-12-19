"""Permanent QA hardening regression suite locking in all P0/P1/P2 production fixes."""

from __future__ import annotations

import csv
import math
import os
import subprocess
import sys
import time
import warnings
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from container_tracker._pipeline_helpers import export_payload_csvs
from container_tracker.adapters.base import redact_error
from container_tracker.adapters.carrier_byok import (
    ShipsGoAdapter,
    VesselFinderDatalasticAdapter,
    collect_byok_adapters,
)
from container_tracker.adapters.digitraffic_ais import DigitrafficAisAdapter
from container_tracker.adapters.imf_portwatch import ImfPortWatchAdapter
from container_tracker.adapters.maersk import (
    MAERSK_EVENTS_PATH,
    MAERSK_PORT_SCHEDULES_PATH,
    MAERSK_TOKEN_PATH,
    MaerskApiAdapter,
)
from container_tracker.adapters.mock_live import default_chokepoints
from container_tracker.config import AppSettings
from container_tracker.engine.arrival_waves import compute_arrival_waves
from container_tracker.engine.danish_holidays import get_danish_holidays
from container_tracker.engine.eta_reconciler import reconcile_eta
from container_tracker.engine.lane_analytics import (
    export_calibrated_std_lt_csv,
    resolve_lane_std_lt,
)
from container_tracker.engine.tariffs import compute_container_dnd
from container_tracker.inputs.local_files import (
    FileInputAdapter,
    load_std_lt_file,
    parse_container_records,
)
from container_tracker.inputs.snowflake_loader import (
    SnowflakeInputAdapter,
    validate_snowflake_identifier,
)
from container_tracker.models.analytics import CalibrationRecommendation
from container_tracker.models.dcsa import TelemetryMode
from container_tracker.models.domain import (
    ContainerInput,
    LaneStdLT,
    LifecycleStage,
    PaceStatus,
    RouteRegime,
    VesselPosition,
)
from container_tracker.pipeline import run_control_tower
from container_tracker.render.html_builder import build_control_tower_html
from container_tracker.storage.snapshot_db import SnapshotDB

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STREAMLIT_APP = PROJECT_ROOT / "src" / "container_tracker" / "streamlit_app.py"


def _make_container(**overrides: Any) -> ContainerInput:
    base: dict[str, Any] = {
        "shipment_ref": "PO-QA-1",
        "container_id": "MSKU9012340",
        "carrier_scac": "MAEU",
        "pol_locode": "CNSHA",
        "pod_locode": "DKFRC",
        "route_regime": RouteRegime.CAPE,
        "stage": LifecycleStage.S3_IN_TRANSIT,
        "atd_utc": datetime(2026, 6, 1, 0, 0, tzinfo=UTC),
        "system_eta_utc": datetime(2026, 7, 15, 0, 0, tzinfo=UTC),
        "carrier_eta_utc": datetime(2026, 7, 15, 0, 0, tzinfo=UTC),
    }
    base.update(overrides)
    return ContainerInput(**base)


def test_cwe1236_csv_formula_injection_neutralized(tmp_path: Path) -> None:
    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    payload.containers[0].input.shipment_ref = "=SUM(A1:A10)"
    payload.containers[1].input.shipment_ref = "+1+1"
    payload.containers[2].input.shipment_ref = "-1+1"
    payload.containers[3].input.shipment_ref = "  @SUM(1+1)"

    paths = export_payload_csvs(payload, tmp_path)
    shipments_csv = next(p for p in paths if p.name == "fleet_eta_summary.csv")
    with shipments_csv.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    refs = {r["shipment_ref"] for r in rows[:4]}
    assert {"'=SUM(A1:A10)", "'+1+1", "'-1+1", "'  @SUM(1+1)"} <= refs

    cal = CalibrationRecommendation(
        pol_locode="=CNSHA", pod_locode="@DKFRC", carrier_scac="+MAEU", route_regime=RouteRegime.CAPE,
        sample_size=10, current_op_days=40.0, current_buf_days=4.0, observed_p50_days=42.0,
        observed_p80_days=45.0, observed_p90_days=48.0, std_lt_bias_days=2.0,
        recommended_op_days=42.0, recommended_buf_days=4.5, delta_op_days=2.0, delta_buf_days=0.5,
        status="INCREASE_STD_LT", rationale="-1+CMD|' /C calc'!A0",
    )
    cal_csv = export_calibrated_std_lt_csv([cal], tmp_path / "cal.csv")
    cal_row = list(csv.DictReader(cal_csv.splitlines()))[0]
    assert cal_row["pol_locode"].startswith("'=")
    assert cal_row["pod_locode"].startswith("'@")
    assert cal_row["carrier_scac"].startswith("'+")
    assert cal_row["rationale"].startswith("'-")


def test_secret_redaction_breaker_and_byok_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    req = httpx.Request("GET", "https://api.example.test/v1?authCode=TOPSECRET99&userkey=KEY88&imo=999")
    redacted_http = redact_error(httpx.HTTPStatusError("err", request=req, response=httpx.Response(500, request=req)))
    assert "TOPSECRET99" not in redacted_http and "KEY88" not in redacted_http
    redacted_msg = redact_error(RuntimeError("GET https://api.example.test/v1?authCode=TOPSECRET99&userkey=KEY88"))
    assert "TOPSECRET99" not in redacted_msg and "KEY88" not in redacted_msg and "<redacted>" in redacted_msg

    sg = ShipsGoAdapter(api_key="SUPER_SECRET_SG")
    sg_req = httpx.Request("GET", "https://shipsgo.test/v1?authCode=SUPER_SECRET_SG")
    with patch("container_tracker.adapters.carrier_byok.build_corporate_http_client") as mk:
        mk.return_value.__enter__.return_value.get.side_effect = httpx.HTTPStatusError(
            "fail", request=sg_req, response=httpx.Response(401, request=sg_req),
        )
        _, health = sg.fetch_events(["MSKU9012340"])
    assert "SUPER_SECRET_SG" not in health.message

    vf = VesselFinderDatalasticAdapter(vesselfinder_key="VF_SECRET_KEY")
    for _ in range(5):
        vf.breaker.record_failure("upstream error")
    with patch("container_tracker.adapters.carrier_byok.build_corporate_http_client") as mk_vf:
        positions, vf_health = vf.fetch_positions(["9812142"])
    assert positions == [] and not vf_health.ok and "circuit" in vf_health.message.lower() and not mk_vf.called

    for key in ("SAFECUBE_API_KEY", "SHIPSGO_API_KEY", "VESSELFINDER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    settings = AppSettings(
        _env_file=None, SAFECUBE_API_KEY="sc-env", SHIPSGO_API_KEY="sg-env", VESSELFINDER_API_KEY="vf-env",
    )
    carriers, ais = collect_byok_adapters(settings)
    by_name = {a.name: a for a in carriers}
    assert by_name["safecube"].api_key == "sc-env" and by_name["shipsgo"].api_key == "sg-env"
    assert ais.vesselfinder_key == "vf-env"


def test_nan_inf_nat_safe_parsing_and_html_allow_nan_false() -> None:
    headers = [
        "shipment_ref", "container_id", "carrier_scac", "pol_locode",
        "pod_locode", "system_eta_utc", "atd_utc", "cargo_value_usd", "free_days_demurrage",
    ]
    records = [{
        "shipment_ref": "PO-NAN", "container_id": "MSKU9012340", "carrier_scac": "MAEU",
        "pol_locode": "CNSHA", "pod_locode": "DKFRC", "system_eta_utc": "2026-07-15T00:00:00Z",
        "atd_utc": pd.NaT, "cargo_value_usd": float("nan"), "free_days_demurrage": float("inf"),
    }]
    containers, _ = parse_container_records(headers, records)
    assert len(containers) == 1
    assert containers[0].atd_utc is None
    assert math.isfinite(containers[0].cargo_value_usd)
    assert containers[0].free_days_demurrage == 5

    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    dumped = payload.model_dump(mode="json")
    dumped["containers"][0]["risk"]["total_score"] = float("nan")
    dumped["containers"][0]["eta"]["diff_exp_vs_sys_days"] = float("inf")
    html = build_control_tower_html(dumped)
    blob = html.split("window.__CT_PAYLOAD__")[1].split("window.__CT_COASTLINES__")[0]
    assert "NaN" not in blob and "Infinity" not in blob


def test_snowflake_identifier_validation_and_missing_private_key(tmp_path: Path) -> None:
    assert validate_snowflake_identifier("PROD_DB.SC_OPS.V_SHIPMENTS") == "PROD_DB.SC_OPS.V_SHIPMENTS"
    for bad in ("A; DROP TABLE X", "DB.SC TABLE", "DB.SC--comment", "DB.SC/*x*/", "A.B.C.D", ""):
        with pytest.raises(ValueError):
            validate_snowflake_identifier(bad)

    settings = AppSettings(
        _env_file=None, SNOWFLAKE_ACCOUNT="acct", SNOWFLAKE_USER="usr",
        SNOWFLAKE_PRIVATE_KEY_PATH=tmp_path / "does_not_exist.p8",
    )
    with pytest.raises(FileNotFoundError):
        SnowflakeInputAdapter(settings=settings)._connect_params()


def test_snapshot_db_3col_pk_preserves_multi_container_shipment(tmp_path: Path) -> None:
    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    shared_ref = "PO-MULTI-CTN-01"
    payload.containers[0].input.shipment_ref = shared_ref
    payload.containers[1].input.shipment_ref = shared_ref
    payload.containers[0].input.container_id = "MSKU1000001"
    payload.containers[1].input.container_id = "MSKU1000002"

    db = SnapshotDB(tmp_path / "snap.duckdb")
    try:
        db.save_payload_snapshots(payload)
        rows = db._conn.execute(
            "SELECT container_id FROM eta_snapshots WHERE shipment_ref = ? ORDER BY container_id",
            [shared_ref],
        ).fetchall()
    finally:
        db.close()
    assert [r[0] for r in rows] == ["MSKU1000001", "MSKU1000002"]


def test_european_csv_semicolon_decimal_dates_excel_serial_and_trailing_comma(tmp_path: Path) -> None:
    eu_csv = tmp_path / "eu_shipments.csv"
    eu_csv.write_text(
        "shipment_ref;container_id;carrier_scac;pol_locode;pod_locode;atd_utc;system_eta_utc;cargo_value_usd;inland_dray_days\n"
        "PO-EU-1;MSKU9012340;MAEU;CNSHA;DKFRC;05/06/2026;46204;120.000,50;12,5\n",
        encoding="utf-8",
    )
    ds = FileInputAdapter(eu_csv).load()
    assert len(ds.containers) == 1
    c = ds.containers[0]
    assert c.atd_utc is not None and (c.atd_utc.year, c.atd_utc.month, c.atd_utc.day) == (2026, 6, 5)
    assert c.system_eta_utc is not None and c.system_eta_utc.year == 2026
    assert c.cargo_value_usd == pytest.approx(120000.50)
    assert c.inland_dray_days == pytest.approx(12.5)

    std_csv = tmp_path / "std_lt.csv"
    std_csv.write_text(
        "pol_locode,pod_locode,carrier_scac,route_regime,std_lt_op_days,std_lt_buf_days,\n"
        "CNSHA,DKFRC,MAEU,CAPE,42,5,extra_trailing\n",
        encoding="utf-8",
    )
    stds = load_std_lt_file(std_csv)
    assert len(stds) == 1 and stds[0].std_lt_op_days == 42.0 and stds[0].std_lt_buf_days == 5.0


def test_engine_math_regressions_and_arrival_wave_speed() -> None:
    now = datetime(2026, 6, 20, 12, 0, tzinfo=UTC)
    c = _make_container(
        atd_utc=now - timedelta(days=19),
        system_eta_utc=now + timedelta(days=20),
        carrier_eta_utc=now + timedelta(days=20),
    )

    stale_v = VesselPosition(
        imo="9812142", vessel_name="MV STALE", lat=1.26, lon=103.82, sog_kn=12.0, cog_deg=270.0,
        telemetry_mode=TelemetryMode.STALE_DARK, fix_age_hours=200.0, last_updated_utc=now - timedelta(hours=200),
    )
    assert reconcile_eta(c, as_of_utc=now, vessel=stale_v).pace_status != PaceStatus.SILENT_SLIP

    spoof_v = VesselPosition(
        imo="9812142", vessel_name="MV SPOOF", lat=35.0, lon=-12.0, sog_kn=45.0, cog_deg=45.0,
        telemetry_mode=TelemetryMode.SPOOF_SUSPECT, fix_age_hours=1.0, last_updated_utc=now - timedelta(hours=1),
    )
    assert reconcile_eta(c, as_of_utc=now, vessel=spoof_v).pace_status != PaceStatus.FASTER

    same_v = VesselPosition(
        imo="9812142", vessel_name="MV NEAR", lat=55.0, lon=10.5, sog_kn=14.0, cog_deg=90.0,
        telemetry_mode=TelemetryMode.LIVE_COASTAL_AIS, fix_age_hours=0.5, last_updated_utc=now,
    )
    eta_zero = reconcile_eta(_make_container(pol_locode="DKFRC", pod_locode="DKFRC"), as_of_utc=now, vessel=same_v)
    assert eta_zero.total_nm == 0.0 and math.isfinite(eta_zero.diff_exp_vs_sys_days)
    assert eta_zero.expected_p50_pod_utc <= eta_zero.expected_p80_pod_utc <= eta_zero.expected_p90_pod_utc

    cape_maeu = LaneStdLT(
        pol_locode="CNSHA", pod_locode="DKFRC", carrier_scac="MAEU",
        route_regime=RouteRegime.CAPE, std_lt_op_days=44.0, std_lt_buf_days=4.0,
    )
    assert resolve_lane_std_lt([cape_maeu], "CNSHA", "DKFRC", "MAEU", RouteRegime.SUEZ) is None
    assert resolve_lane_std_lt([cape_maeu], "CNSHA", "DKFRC", "MSCU", RouteRegime.CAPE) is None

    delivered = _make_container(
        stage=LifecycleStage.S8_DELIVERED,
        pod_discharge_utc=now - timedelta(days=20),
    )
    assert compute_container_dnd(delivered, as_of_utc=now).daily_burn_rate_usd == 0.0
    assert get_danish_holidays(2028)[date(2028, 6, 5)] == "2. Pinsedag / Grundlovsdag"

    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    ctns_500 = [payload.containers[i % len(payload.containers)] for i in range(500)]
    t0 = time.perf_counter()
    waves = compute_arrival_waves(ctns_500, payload.port_congestions)
    elapsed = time.perf_counter() - t0
    assert waves and elapsed < 0.2, f"500-ctn arrival_waves took {elapsed:.3f}s (>=0.2s)"


def test_maersk_imf_and_digitraffic_adapter_regressions(tmp_path: Path) -> None:
    calls = {"port_sched": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == MAERSK_TOKEN_PATH:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": "3600"})
        if req.url.path == MAERSK_PORT_SCHEDULES_PATH:
            calls["port_sched"] += 1
            return httpx.Response(500, text="upstream 500")
        if req.url.path == MAERSK_EVENTS_PATH:
            return httpx.Response(200, json={"events": None})
        return httpx.Response(404)

    settings = AppSettings(
        _env_file=None, CT_DB_PATH=tmp_path / "m.duckdb",
        MAERSK_CONSUMER_KEY="ck", MAERSK_CLIENT_ID="cid", MAERSK_CLIENT_SECRET="csec",
    )
    mk = MaerskApiAdapter(
        settings=settings, cache_dir=tmp_path / "mk_cache", base_backoff_seconds=0.0,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)), sleep_fn=lambda _s: None,
    )
    assert list(mk.fetch_container_events(container_id="MSKU9012340")) == []
    mk.fetch_vessel_schedule("9812142", pod_locode="DKFRC")
    first_calls = calls["port_sched"]
    mk.fetch_vessel_schedule("9812142", pod_locode="DKFRC")
    assert calls["port_sched"] > first_calls, "HTTP 500 poisoned the 3h port-schedules cache"

    imf = ImfPortWatchAdapter(cache_dir=tmp_path / "imf_cache")
    chokes, _ = imf._apply_chokepoint_rows(
        [{"portname": "Suez Canal", "n_container": 0, "n_total": 50, "date": "2026-06-15"}],
        default_chokepoints(),
    )
    suez = next(c for c in chokes if c.id == "suez")
    assert "0.0 vessel calls/day" in suez.summary

    features = [
        {"mmsi": f"21900{i:04d}", "geometry": {"coordinates": [10.0, 56.0]}, "properties": {"sog": 12.0, "cog": 90.0}}
        for i in range(605)
    ]
    features[600]["mmsi"] = "219999999"
    dg = DigitrafficAisAdapter(cache_dir=tmp_path / "dg_cache")
    with patch("container_tracker.adapters.digitraffic_ais.build_corporate_http_client") as mk_dg:
        mk_resp = mk_dg.return_value.__enter__.return_value.get.return_value
        mk_resp.raise_for_status.return_value = None
        mk_resp.json.return_value = {"features": features}
        positions, health = dg.fetch_positions(mmsi_to_imo={"219999999": "9812142"})
    assert health.ok and len(positions) == 1 and positions[0].imo == "9812142"


def test_cli_cp1252_encoding_doctor_and_delta(tmp_path: Path) -> None:
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "CT_DB_PATH": str(tmp_path / "cli.duckdb")}
    for args in (["doctor", "--offline"], ["delta"]):
        proc = subprocess.run(
            [sys.executable, "-m", "container_tracker", *args],
            cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=30,
        )
        assert proc.returncode == 0, f"{args} failed under cp1252: {proc.stderr}"


def test_streamlit_apptest_zero_deprecation_warnings() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        at = AppTest.from_file(str(STREAMLIT_APP), default_timeout=30)
        at.run()
    assert len(at.exception) == 0, f"Streamlit exceptions: {at.exception}"
    bad_warnings = [
        str(w.message)
        for w in caught
        if "use_container_width" in str(w.message) or "components.v1.html" in str(w.message)
    ]
    assert bad_warnings == [], f"Unexpected Streamlit deprecation warnings: {bad_warnings}"
