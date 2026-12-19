"""Regression tests for audit hardening fixes across JS, Python, DCSA, and TLS doctor."""

from __future__ import annotations

import csv
import io
import json
import math
import shutil
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from click.testing import CliRunner

from container_tracker.adapters.carrier_byok import DirectDCSACarrierAdapter
from container_tracker.cli import main as cli_main
from container_tracker.engine.arrival_waves import compute_arrival_waves
from container_tracker.engine.change_log import _normalize_snapshot_history, build_change_logs
from container_tracker.engine.danish_holidays import to_local_date
from container_tracker.engine.eta_reconciler import reconcile_eta
from container_tracker.engine.risk_scorer import score_container_risk
from container_tracker.engine.tariffs import compute_container_dnd
from container_tracker.inputs.local_files import (
    FileInputAdapter,
    _parse_dt,
    load_std_lt_file,
)
from container_tracker.inputs.snowflake_loader import SnowflakeInputAdapter
from container_tracker.models.dcsa import DCSAEvent, EventClassifier, EventType
from container_tracker.models.domain import (
    ContainerInput,
    EtaSlipPoint,
    LifecycleStage,
    MilestoneScope,
    RouteRegime,
)
from container_tracker.pipeline import _apply_arri_eta_events, run_control_tower
from container_tracker.render.html_builder import _safe_json_for_script

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RENDER_DIR = PROJECT_ROOT / "src" / "container_tracker" / "render"


def _strict_json_loads(raw: str) -> object:
    def _reject(val: str) -> object:
        raise ValueError(f"Non-RFC-8259 constant: {val}")

    return json.loads(raw, parse_constant=_reject)


def _make_ctn(**overrides: object) -> ContainerInput:
    base: dict[str, object] = {
        "shipment_ref": "BL-AUDIT-1",
        "container_id": "MSKU9012340",
        "carrier_scac": "MAEU",
        "pol_locode": "CNSHA",
        "pod_locode": "DKAAR",
        "pod_timezone": "Europe/Copenhagen",
        "route_regime": RouteRegime.SUEZ,
        "stage": LifecycleStage.S6_DISCHARGED_POD,
        "free_day_calendar": "WORKING",
        "free_days_demurrage": 2,
        "system_eta_utc": datetime(2026, 4, 7, 22, 30, tzinfo=UTC),
        "carrier_eta_utc": datetime(2026, 4, 7, 22, 30, tzinfo=UTC),
        "pod_discharge_actual_utc": datetime(2026, 4, 7, 22, 30, tzinfo=UTC),
    }
    base.update(overrides)
    return ContainerInput(**base)


def test_js_csv_export_cwe1236_and_rfc4180() -> None:
    if shutil.which("node") is None:
        pytest.skip("node not available")
    script = r"""
const fs = require("fs");
const vm = require("vm");
let captured = "";
const fakeA = { href: "", download: "", click() {}, remove() {} };
const ctx = {
  window: {}, console, Date, Math, Number, String, Array, Object, Set, RegExp, JSON,
  Blob: function (parts) { captured = parts.join(""); this.parts = parts; },
  URL: { createObjectURL: () => "blob:test", revokeObjectURL: () => {} },
  document: { createElement: () => fakeA, body: { appendChild: () => {} }, documentElement: null },
  setTimeout: () => 0,
};
ctx.window = ctx;
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
ctx.CTDock.exportCalibratedCsv({
  calibrations: [{
    pol_locode: "=CMD|' /C calc'!A0", pod_locode: "DK,AAR", carrier_scac: "  @MAEU",
    route_regime: 'CAPE"X', sample_size: 10, current_op_days: 35.0, current_buf_days: 4.0,
    observed_p50_days: 37.0, observed_p80_days: 40.0, recommended_op_days: 37.0,
    recommended_buf_days: 4.0, status: "+INCREASE",
  }]
}, {});
process.stdout.write(captured);
"""
    proc = subprocess.run(
        ["node", "-e", script, str(RENDER_DIR / "analytics_dock.js")],
        capture_output=True, text=True, check=True, timeout=15,
    )
    rows = list(csv.reader(io.StringIO(proc.stdout)))
    assert len(rows) == 2 and len(rows[0]) == 14 and len(rows[1]) == 14
    assert rows[1][0] == "'=CMD|' /C calc'!A0"
    assert rows[1][1] == "DK,AAR"
    assert rows[1][2] == "'  @MAEU"
    assert rows[1][3] == 'CAPE"X'
    assert rows[1][13] == "'+INCREASE"


def test_js_byod_delimiter_dates_decimals_no_fabrication_and_cp1252() -> None:
    if shutil.which("node") is None:
        pytest.skip("node not available")
    script = r"""
const fs = require("fs");
const vm = require("vm");
const els = {};
const mk = (id) => (els[id] = els[id] || {
  id, value: "", innerHTML: "", textContent: "", disabled: false, style: {},
  classList: { add() {}, remove() {}, toggle() {} },
  listeners: {}, addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); },
  querySelectorAll: () => [],
});
let winDrop = null, loaded = null;
const ctx = {
  window: {}, console, Date, Math, Number, String, Array, Object, Set, RegExp, JSON,
  ArrayBuffer, Uint8Array, TextDecoder, setTimeout: () => 0,
  addEventListener(t, fn) { if (t === "drop") winDrop = fn; },
  FileReader: function () { this.readAsArrayBuffer = (f) => { this.result = f.buf; this.onload(); }; },
  document: { activeElement: null, getElementById: (id) => mk(id), querySelectorAll: () => [], addEventListener() {} },
};
ctx.window = ctx;
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const parsed = ctx.CTFancy.parseCsvText('"Port, Origin";pod_locode;system_eta;carrier_eta;std_lt_days;lat;lon\r\n"Århus, DK";DKAAR;26.12.2026;;34,5;56,15;10,22\r\nCNSHA;DKFRC;15-06-2026 14:30;46204;1.234,50;;\r\nCNSHA;DKCPH;not-a-date;;;');
ctx.CTFancy.init({
  getState: () => ({ demoPayload: { port_congestions: [], chokepoints: [] } }),
  loadCustomPayload: (p) => { loaded = p; },
  closeInspector() {}, getMap: () => ({}),
});
const csv = 'shipment_ref;pod_locode;system_eta;carrier_eta;std_lt_days;lat;lon;vessel_name\nR1;DKAAR;26.12.2026;;34,5;56,15;10,22;MV Århus\nR2;DKFRC;15-06-2026 14:30;20-06-2026 14:30;40,5;55,56;9,76;MV Test\nR3;DKCPH;bad-date;;;;;\n';
winDrop({ preventDefault() {}, dataTransfer: { files: [{ name: "eu.csv", buf: new Uint8Array(Buffer.from(csv, "latin1")).buffer }] } });
els["ct-csv-apply"].listeners.click[0]();
process.stdout.write(JSON.stringify({ headers: parsed.headers, records: parsed.records, loaded }));
"""
    proc = subprocess.run(
        ["node", "-e", script, str(RENDER_DIR / "mapping_wizard.js"), str(RENDER_DIR / "fancy_extras.js")],
        capture_output=True, text=True, check=True, timeout=15,
    )
    out = json.loads(proc.stdout)
    assert len(out["headers"]) == 7 and out["headers"][0] == "Port, Origin"
    assert len(out["records"]) == 3
    payload = out["loaded"]
    assert payload["skipped_rows"] == 1
    assert len(payload["containers"]) == 2
    r1, r2 = payload["containers"]
    assert r1["input"]["vessel_name"] == "MV Århus"
    assert r1["eta"]["system_eta_pod_utc"] == "2026-12-26T00:00:00.000Z"
    assert r1["eta"]["carrier_eta_target_utc"] is None
    assert r1["eta"]["ais_eta_target_utc"] is None
    assert r1["eta"]["silent_slip"] is False
    assert r1["vessel"]["lat"] == pytest.approx(56.15)
    assert r1["vessel"]["lon"] == pytest.approx(10.22)
    assert r2["eta"]["system_eta_pod_utc"] == "2026-06-15T14:30:00.000Z"
    assert r2["eta"]["carrier_eta_target_utc"] == "2026-06-20T14:30:00.000Z"
    assert r2["eta"]["diff_exp_vs_sys_days"] == 5.0
    assert r2["eta"]["silent_slip"] is False


def test_cp1252_csv_eu_datetime_and_std_lt_validation(tmp_path: Path) -> None:
    dt = _parse_dt("15-06-2026 14:30")
    assert dt == datetime(2026, 6, 15, 14, 30, tzinfo=UTC)

    ansi_csv = tmp_path / "nordic_ansi.csv"
    ansi_csv.write_bytes(
        "shipment_ref;container_id;pol_locode;pod_locode;system_eta_utc;vessel_name\n"
        "PO-ANSI;MSKU9012340;CNSHA;DKAAR;15-06-2026 14:30;MV Århus København\n".encode("cp1252")
    )
    ds = FileInputAdapter(ansi_csv).load()
    assert len(ds.containers) == 1
    assert ds.containers[0].vessel_name == "MV Århus København"
    assert ds.containers[0].system_eta_utc == datetime(2026, 6, 15, 14, 30, tzinfo=UTC)

    std_csv = tmp_path / "bad_std.csv"
    std_csv.write_text(
        "pol_locode,pod_locode,carrier_scac,route_regime,std_lt_op_days,std_lt_buf_days,pod_dwell_days,inland_dray_days\n"
        "CNSHA,DKAAR,MAEU,CAPE,0,4,3,2\n"
        "CNSHA,DKFRC,MAEU,SUEZ,-5,4,3,2\n"
        "CNSHA,DKCPH,MAEU,CAPE,38,-2,-1,-3\n",
        encoding="utf-8",
    )
    warns: list[str] = []
    loaded = load_std_lt_file(std_csv, warnings=warns)
    assert len(loaded) == 1 and loaded[0].std_lt_op_days == 38.0
    assert loaded[0].std_lt_buf_days == 0.0 and loaded[0].pod_dwell_days == 0.0 and loaded[0].inland_dray_days == 0.0
    assert len(warns) >= 2

    sf_warns: list[str] = []
    sf_loaded = SnowflakeInputAdapter()._parse_std_lt_rows(
        [
            {"pol_locode": "CNSHA", "pod_locode": "DKAAR", "std_lt_op_days": 0},
            {"pol_locode": "CNSHA", "pod_locode": "DKFRC", "std_lt_op_days": -5},
            {"pol_locode": "CNSHA", "pod_locode": "DKCPH", "std_lt_op_days": 40, "std_lt_buf_days": -1},
        ],
        warnings=sf_warns,
    )
    assert len(sf_loaded) == 1 and sf_loaded[0].std_lt_op_days == 40.0 and sf_loaded[0].std_lt_buf_days == 0.0
    assert len(sf_warns) >= 2


def test_composite_grain_in_change_log_and_ui_sources() -> None:
    raw = {
        "2026-06-14": [
            {"shipment_ref": "BL-SHARED-001", "container_id": "MSKU1000001", "diff_vs_sys_days": 0.0},
            {"shipment_ref": "BL-SHARED-001", "container_id": "MSKU1000002", "diff_vs_sys_days": 4.0},
        ]
    }
    norm = _normalize_snapshot_history(raw)
    assert set(norm["2026-06-14"].keys()) == {
        ("BL-SHARED-001", "MSKU1000001"),
        ("BL-SHARED-001", "MSKU1000002"),
    }

    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    c1, c2 = payload.containers[0], payload.containers[1]
    c1.input.shipment_ref = c2.input.shipment_ref = "BL-SHARED-001"
    c1.input.container_id, c2.input.container_id = "MSKU1000001", "MSKU1000002"
    c1.eta.silent_slip = c2.eta.silent_slip = False
    c1.risk.dnd.total_exposure_usd = c2.risk.dnd.total_exposure_usd = 0.0
    c1.eta.diff_exp_vs_sys_days, c2.eta.diff_exp_vs_sys_days = 0.0, 6.0
    _, _, logs = build_change_logs([c1, c2], datetime(2026, 6, 15, 9, 0, tzinfo=UTC), snapshot_history=raw)
    by_cid = {it.container_id: it.delta_days for it in logs["2026-06-14"].items}
    assert by_cid == {"MSKU1000002": 2.0}

    for fname in ("components_ui.js", "analytics_dock.js", "inspector_ui.js"):
        assert "data-cid=" in (RENDER_DIR / fname).read_text(encoding="utf-8")
    assert "c.input.container_id" in (RENDER_DIR / "fancy_extras.js").read_text(encoding="utf-8")


def test_pod_timezone_zoneinfo_across_all_four_engine_modules() -> None:
    dt_2230z = datetime(2026, 4, 7, 22, 30, tzinfo=UTC)
    assert to_local_date(dt_2230z, "Europe/Copenhagen") == date(2026, 4, 8)
    assert to_local_date(dt_2230z, "UTC") == date(2026, 4, 7)

    c_cph = _make_ctn(pod_timezone="Europe/Copenhagen", stockout_date=date(2026, 4, 7))
    c_utc = _make_ctn(pod_timezone="UTC", stockout_date=date(2026, 4, 7))
    as_of = datetime(2026, 4, 8, 12, 0, tzinfo=UTC)
    dnd_cph = compute_container_dnd(c_cph, as_of_utc=as_of)
    dnd_utc = compute_container_dnd(c_utc, as_of_utc=as_of)
    assert dnd_cph.free_days_used == 0.0 and dnd_utc.free_days_used == 1.0

    # Easter boundary check: 2026-04-01T22:30Z is Skærtorsdag (2026-04-02) in CEST
    c_easter = _make_ctn(pod_discharge_actual_utc=datetime(2026, 4, 1, 22, 30, tzinfo=UTC))
    dnd_e = compute_container_dnd(c_easter, as_of_utc=dt_2230z)
    assert dnd_e.free_days_used == 2.0 and dnd_e.free_days_remaining == 0.0
    assert not any("Skærtorsdag" in h for h in dnd_e.holidays_excluded)

    eta = reconcile_eta(c_cph, as_of_utc=as_of)
    risk = score_container_risk(c_cph, eta, as_of_utc=as_of)
    assert any("STOCKOUT_BREACH" in pb for pb in risk.playbooks)

    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    tc = payload.containers[0].model_copy(deep=True)
    tc.input.pod_timezone = "Europe/Copenhagen"
    tc.input.pod_discharge_actual_utc = dt_2230z
    tc.eta.expected_p50_pod_utc = dt_2230z
    tc.eta.expected_p50_target_utc = dt_2230z
    tc.eta.system_eta_target_utc = dt_2230z
    tc.eta.slip_history = [EtaSlipPoint(date="2026-04-07", system_eta="2026-04-07", expected_p50="2026-04-07", diff_vs_sys_days=0.0)]
    waves = compute_arrival_waves([tc], payload.port_congestions)
    assert waves[0].date == "2026-04-08"

    tc.eta.diff_exp_vs_sys_days = 2.0
    _, _, cl = build_change_logs([tc], as_of, snapshot_history=None)
    assert cl["2026-04-07"].items[0].curr_eta == "2026-04-08"


def test_cross_adapter_dcsa_location_pod_filter_and_milestone_reset() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"events": [{
            "eventID": "ev-tc-1", "eventType": "TRANSPORT", "eventClassifierCode": "EST",
            "eventDateTime": "2026-12-30T10:00:00Z", "transportEventTypeCode": "ARRI",
            "equipmentReference": "MSKU9012340",
            "transportCall": {"location": {"UNLocationCode": "DKAAR"}},
        }]})

    adapter = DirectDCSACarrierAdapter(base_url="https://dcsa.example.test/v2", api_key="k")
    with patch("container_tracker.adapters.carrier_byok.build_corporate_http_client") as mk:
        mk.return_value = httpx.Client(transport=httpx.MockTransport(handler))
        evs, health = adapter.fetch_events(["MSKU9012340"])
    assert health.ok and len(evs) == 1 and evs[0].location_locode == "DKAAR"

    c = _make_ctn(
        pod_locode="DKAAR",
        carrier_eta_utc=datetime(2027, 1, 5, 10, 0, tzinfo=UTC),
        carrier_eta_milestone=MilestoneScope.DC_DELIVERY,
        inland_dray_days=3.0,
    )
    ev_hub = DCSAEvent(
        event_id="ev-hub", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.EST,
        event_datetime_utc=datetime(2027, 1, 15, 0, 0, tzinfo=UTC), event_code="ARRI",
        equipment_reference="MSKU9012340", location_locode="OMSLL",
    )
    ev_pod = DCSAEvent(
        event_id="ev-pod", event_type=EventType.TRANSPORT, event_classifier=EventClassifier.PLN,
        event_datetime_utc=datetime(2026, 12, 30, 10, 0, tzinfo=UTC), event_code="ARRI",
        equipment_reference="MSKU9012340", location_locode="DKAAR",
    )
    _apply_arri_eta_events(c, [ev_hub, ev_pod, ev_pod])
    assert len(c.events) == 2
    assert c.carrier_eta_utc == datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    assert c.carrier_eta_milestone == MilestoneScope.VESSEL_POD_BERTH

    eta = reconcile_eta(c, as_of_utc=datetime(2026, 12, 19, 12, 0, tzinfo=UTC))
    assert eta.carrier_eta_pod_utc == datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


def test_doctor_exits_nonzero_on_fail_and_safe_json() -> None:
    with patch.dict(sys.modules, {"searoute": None}):
        res = CliRunner().invoke(cli_main, ["doctor", "--offline"])
    assert res.exit_code == 1 and "[FAIL]" in res.output

    encoded = _safe_json_for_script({"nan": math.nan, "inf": math.inf, "xss": "</script><!--\u2028\u2029"})
    assert _strict_json_loads(encoded) == {"nan": None, "inf": None, "xss": "</script><!--\u2028\u2029"}
    for forbidden in ("</script>", "<!--", "\u2028", "\u2029"):
        assert forbidden not in encoded


def test_streamlit_eta_explorer_composite_selectbox_options() -> None:
    from contextlib import nullcontext

    from container_tracker import _streamlit_panels as panels

    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
    c1, c2 = payload.containers[0].model_copy(deep=True), payload.containers[1].model_copy(deep=True)
    c1.input.shipment_ref = c2.input.shipment_ref = "BL-SHARED-UI"
    c1.input.container_id, c2.input.container_id = "MSKU1000001", "MSKU1000002"
    captured: list[list[str]] = []
    with (
        patch.object(panels.st, "dataframe"),
        patch.object(panels.st, "markdown"),
        patch.object(panels.st, "caption"),
        patch.object(panels.st, "info"),
        patch.object(panels.st, "write"),
        patch.object(panels.st, "line_chart"),
        patch.object(panels.st, "columns", side_effect=lambda _spec: (nullcontext(), nullcontext())),
        patch.object(panels.st, "selectbox", side_effect=lambda _lbl, opts: (captured.append(list(opts)) or opts[1])),
    ):
        panels.render_eta_explorer_tab([c1, c2])
    assert captured == [["BL-SHARED-UI · MSKU1000001", "BL-SHARED-UI · MSKU1000002"]]
