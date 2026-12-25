"""Tests for Plug-and-Play Column-Mapping Wizard, Portable Single-File HTML & Demo Build."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from container_tracker._streamlit_mapper import _write_canonical_csv
from container_tracker.cli import main as cli_main
from container_tracker.inputs.column_mapper import (
    REQUIRED_KEYS,
    apply_mapping_to_records,
    auto_map_headers,
    export_preset_json,
    import_preset_json,
    preview_and_validate,
    read_tabular_bytes,
)
from container_tracker.models.domain import MilestoneScope
from container_tracker.pipeline import run_control_tower
from container_tracker.render.portable_builder import build_portable_html

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WIZARD_JS = PROJECT_ROOT / "src" / "container_tracker" / "render" / "mapping_wizard.js"
BUILD_DEMO_SCRIPT = PROJECT_ROOT / "scripts" / "build_demo.py"


def _load_demo_builder() -> Any:
    spec = importlib.util.spec_from_file_location("build_demo", BUILD_DEMO_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fuzzy_column_mapping_synonyms_matrix() -> None:
    cases = [
        (["CNTR_NR", "Load Port", "Discharge", "Planned Arrival", "SCAC"], {
            "container_id": "CNTR_NR",
            "pol_locode": "Load Port",
            "pod_locode": "Discharge",
            "system_eta_utc": "Planned Arrival",
            "carrier_scac": "SCAC",
        }),
        (["Container #", "PO #", "Origin", "Dest", "ETA", "Line", "Lead Time", "Colli", "ETD", "ATD", "Updated ETA", "ATA"], {
            "container_id": "Container #",
            "shipment_ref": "PO #",
            "pol_locode": "Origin",
            "pod_locode": "Dest",
            "system_eta_utc": "ETA",
            "carrier_scac": "Line",
            "std_lt_days": "Lead Time",
            "quantity": "Colli",
            "etd_utc": "ETD",
            "atd_utc": "ATD",
            "carrier_eta_utc": "Updated ETA",
            "pod_arrival_actual_utc": "ATA",
        }),
        (["Unit", "Shipment", "POL", "POD", "System ETA", "Carrier", "Std LT", "TEU"], {
            "container_id": "Unit",
            "shipment_ref": "Shipment",
            "pol_locode": "POL",
            "pod_locode": "POD",
            "system_eta_utc": "System ETA",
            "carrier_scac": "Carrier",
            "std_lt_days": "Std LT",
            "quantity": "TEU",
        }),
        (["Box", "Ref", "From Port", "To Port", "Target ETA", "Qty"], {
            "container_id": "Box",
            "shipment_ref": "Ref",
            "pol_locode": "From Port",
            "pod_locode": "To Port",
            "system_eta_utc": "Target ETA",
            "quantity": "Qty",
        }),
    ]
    for headers, expected in cases:
        mapped = auto_map_headers(headers)
        for key, raw_hdr in expected.items():
            assert mapped.get(key) == raw_hdr, f"headers={headers}: expected {key}->{raw_hdr}, got {mapped}"


def test_preset_json_roundtrip_and_validation() -> None:
    headers = ["CNTR_NR", "Load Port", "Discharge", "Planned Arrival", "SCAC", "Colli"]
    mapping = auto_map_headers(headers)
    raw_json = export_preset_json(mapping, name="Forwarder DK", scope="DC_DELIVERY", delimiter=";")
    parsed_obj = json.loads(raw_json)
    assert parsed_obj["schema_version"] == 1
    assert parsed_obj["name"] == "Forwarder DK"
    assert parsed_obj["scope"] == "DC_DELIVERY"
    assert parsed_obj["delimiter"] == ";"

    loaded = import_preset_json(raw_json, headers=headers)
    assert loaded["mapping"] == mapping
    assert loaded["missing_headers"] == []

    partial = import_preset_json(raw_json, headers=["CNTR_NR", "Load Port"])
    assert set(partial["mapping"].values()) == {"CNTR_NR", "Load Port"}
    assert len(partial["missing_headers"]) >= 3

    with pytest.raises(ValueError):
        import_preset_json('{"name": "broken"}')


def test_cp1252_semicolon_eu_decimal_normalization_and_preview() -> None:
    csv_text = (
        "CNTR_NR;PO;Load Port;Discharge;Planned Arrival;Updated ETA;SCAC;Std LT;Colli;Cargo Value\n"
        "MSKU4128905;PO-1;Chittagong;DK FRE;15.07.2026;19.07.2026;maeu;34,5;12,5;120.000,50\n"
        "BADCNTR999;PO-2;Karachi;Århus;2026-07-20;;MSCU;32,0;8;45.500,00\n"
        "MSKU4128905;PO-3;Shanghai;Hamburg;NOT-A-DATE;;HLCU;28;4;1000\n"
    )
    raw_bytes = csv_text.encode("cp1252")
    headers, records, meta = read_tabular_bytes(raw_bytes, "forwarder_export.csv")
    assert meta["encoding"] == "cp1252"
    assert meta["delimiter"] == ";"
    assert len(records) == 3

    mapping = auto_map_headers(headers)
    assert all(mapping.get(req) for req in REQUIRED_KEYS)

    report = preview_and_validate(headers, records, mapping, sample_size=5)
    st = report["stats"]
    assert st["total_rows"] == 3
    assert st["matched_rows"] == 2
    assert st["skipped_invalid_dates"] == 1
    assert st["valid_iso6346"] == 2
    assert st["invalid_iso6346"] == 1
    assert st["eu_decimal_hits"] >= 4
    assert report["preview_rows"][0]["pod_locode"] == "DKFRC"
    assert report["preview_rows"][0]["std_lt_days"] == pytest.approx(34.5)
    assert report["preview_rows"][0]["quantity"] == pytest.approx(12.5)
    assert report["preview_rows"][1]["pod_locode"] == "DKAAR"
    assert report["preview_rows"][2]["system_eta_utc"] == "INVALID"

    containers, warnings = apply_mapping_to_records(
        headers, records, mapping, default_milestone=MilestoneScope.VESSEL_POD_BERTH
    )
    assert len(containers) == 2
    assert containers[0].pod_locode == "DKFRC"
    assert containers[0].cargo_value_usd == pytest.approx(120000.50)
    assert any("skipped" in w.lower() for w in warnings)

    mapped_path, mapped_sig = _write_canonical_csv(records, mapping, "test-sig")
    assert mapped_path.is_file() and len(mapped_sig) == 16


def test_portable_cli_zero_cdn_rfc8259_and_determinism(tmp_path: Path) -> None:
    out_a = tmp_path / "portable_a.html"
    out_b = tmp_path / "portable_b.html"
    runner = CliRunner()
    res_a = runner.invoke(cli_main, ["portable", "--output", str(out_a)])
    res_b = runner.invoke(cli_main, ["portable", "--output", str(out_b)])
    assert res_a.exit_code == 0, res_a.output
    assert res_b.exit_code == 0, res_b.output

    doc_a = out_a.read_text(encoding="utf-8")
    doc_b = out_b.read_text(encoding="utf-8")
    assert doc_a == doc_b, "Portable HTML build must be deterministic"
    assert 'id="ct-portable-launcher"' in doc_a
    assert 'id="ct-launcher-drop"' in doc_a
    assert 'id="ct-launcher-demo"' in doc_a
    assert 'id="ct-wizard-mount"' in doc_a
    assert "CTWizard" in doc_a

    # Zero CDN / external URLs
    assert not re.search(r"<(?:script|link|img)[^>]+(?:src|href)\s*=\s*['\"]https?://", doc_a, re.IGNORECASE)
    for cdn in ("unpkg.com", "cdnjs.cloudflare.com", "cdn.jsdelivr.net", "fonts.googleapis.com"):
        assert cdn not in doc_a.lower()

    # Check RFC-8259 XSS escaping with poisoned payload
    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline").model_dump(mode="json")
    payload["containers"][0]["input"]["notes"] = "</script><!--poison-->"
    payload["containers"][0]["risk"]["total_score"] = float("nan")
    poisoned_doc = build_portable_html(payload=payload)
    blob = poisoned_doc.split("window.__CT_PAYLOAD__")[1].split("window.__CT_COASTLINES__")[0]
    assert "</script>" not in blob.lower()
    assert "<!--" not in blob
    assert "\\u003c!--poison-->" in blob
    assert "NaN" not in blob


def test_mapping_wizard_js_executes_in_node() -> None:
    node_script = r"""
const assert = require("assert");
const wiz = require(process.argv[1]);

const semiCsv = "\uFEFFCNTR_NR;PO;Load Port;Discharge;Planned Arrival;Updated ETA;SCAC;Lead Time;Colli;ETD\n"
  + "MSKU4128905;PO-10;Chittagong;DK FRE;15.07.2026;19.07.2026;maeu;34,5;12,5;10.06.2026\n"
  + "MSKU4128905;PO-11;Karachi;Aarhus;2026-07-20;;MSCU;32;1.250,50;2026-06-18\n"
  + "INVALID123;PO-12;Shanghai;Hamburg;BAD-DATE;;HLCU;28;2;2026-06-20\n";

const parsed = wiz.parseCsvText(semiCsv);
assert.strictEqual(parsed.delimiter, ";");
assert.strictEqual(parsed.records.length, 3);

const colMap = wiz.mapColumns(parsed.headers);
assert.strictEqual(colMap.container_id, "CNTR_NR");
assert.strictEqual(colMap.pol_locode, "Load Port");
assert.strictEqual(colMap.pod_locode, "Discharge");
assert.strictEqual(colMap.system_eta, "Planned Arrival");
assert.strictEqual(colMap.carrier_scac, "SCAC");
assert.strictEqual(colMap.std_lt_days, "Lead Time");
assert.strictEqual(colMap.quantity, "Colli");

const stats = wiz.computeStatsAndPreview(parsed, colMap);
assert.strictEqual(stats.matched, 2);
assert.strictEqual(stats.skippedDates, 1);
assert.strictEqual(stats.validIso, 2);
assert.strictEqual(stats.invalidIso, 1);
assert.ok(stats.euHits >= 3);
assert.strictEqual(stats.preview[0].pod, "DKFRC");
assert.strictEqual(stats.preview[0].stdLt, "34.5");

// TSV parsing check
const tsv = "Container #\tOrigin\tDest\tETA\tTEU\nMSKU4128905\tBDCGP\tDKAAR\t2026-07-15\t2,5\n";
const pt = wiz.parseCsvText(tsv);
assert.strictEqual(pt.delimiter, "\t");
assert.strictEqual(wiz.mapColumns(pt.headers).quantity, "TEU");

// Preset JSON export/import roundtrip
const pJson = wiz.exportPreset(colMap, "dk-erp", "DC_DELIVERY", ";");
const imported = wiz.importPreset(pJson, parsed.headers);
assert.strictEqual(imported.name, "dk-erp");
assert.strictEqual(imported.scope, "DC_DELIVERY");
assert.deepStrictEqual(imported.mapping, colMap);

// Build BYOD payload preserving composite (shipment_ref, container_id) grain
const payload = wiz.buildByodPayload(parsed.records, colMap, "POD_BERTH", { chokepoints: [], port_congestions: [] }, "erp.csv");
assert.strictEqual(payload.containers.length, 2);
assert.strictEqual(payload.containers[0].input.shipment_ref, "PO-10");
assert.strictEqual(payload.containers[1].input.shipment_ref, "PO-11");
assert.strictEqual(payload.containers[0].input.quantity, 12.5);
assert.strictEqual(payload.containers[1].input.quantity, 1250.5);
assert.ok(payload.containers[0].eta.std_lt_eta_target_utc);

// CWE-1236 RFC-4180 CSV neutralization + XSS esc
assert.strictEqual(wiz.csvCell("=SUM(A1)", false), "'=SUM(A1)");
assert.strictEqual(wiz.csvCell('a,"b"', false), '"a,""b""' + '"');
assert.strictEqual(wiz.csvCell(-5, true), "-5");
assert.strictEqual(wiz.esc('<script>"x"</script>'), "&lt;script&gt;&quot;x&quot;&lt;/script&gt;");
console.log("NODE_WIZARD_OK");
"""
    proc = subprocess.run(
        ["node", "-e", node_script, str(WIZARD_JS)],
        capture_output=True, text=True, timeout=20,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "NODE_WIZARD_OK" in proc.stdout


def test_build_demo_script_outputs_live_globe_without_blocking_modal(tmp_path: Path) -> None:
    builder = _load_demo_builder()
    out_html = tmp_path / "index.html"
    dest = builder.build_demo(out_html)
    assert dest.is_file()
    doc = dest.read_text(encoding="utf-8")
    assert 'id="ct-portable-launcher" class="open"' not in doc
    assert 'data-region="global"' in doc
    assert "window.__CT_PAYLOAD__" in doc
    assert "CTGlobe" in doc


def test_live_scenario_shock_waves_scorecards_and_byod_moderate_vessel_avg(tmp_path: Path) -> None:
    render_dir = PROJECT_ROOT / "src" / "container_tracker" / "render"
    payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline").model_dump(mode="json")
    payload_file = tmp_path / "baseline_payload.json"
    payload_file.write_text(json.dumps(payload), encoding="utf-8")

    node_script = r"""
const assert = require("assert");
const fs = require("fs");
const [renderDir, payloadPath] = process.argv.slice(1);
const dock = require(renderDir + "/analytics_dock.js");
const sim = require(renderDir + "/map_sim.js");
const wiz = require(renderDir + "/mapping_wizard.js");
const fancy = require(renderDir + "/fancy_extras.js");

const raw = JSON.parse(fs.readFileSync(payloadPath, "utf8"));
const origWaveDates = raw.arrival_waves.map((w) => `${w.pod_locode}:${w.date}:${w.container_count}`).join("|");
const origMaeu = raw.carrier_scorecards.find((s) => s.carrier_scac === "MAEU");

// 1. Named scenario shifts expected_p50_pod_utc and recomputes waves, scorecards, tabs & brief
const redSea = sim.applyScenario(raw, "red_sea_escalation", {});
assert.notStrictEqual(redSea.arrival_waves, raw.arrival_waves);
assert.notStrictEqual(redSea.carrier_scorecards, raw.carrier_scorecards);
assert.strictEqual(raw.arrival_waves.map((w) => `${w.pod_locode}:${w.date}:${w.container_count}`).join("|"), origWaveDates);

const shiftedCtns = redSea.containers.filter((c, i) => c.eta.expected_p50_pod_utc !== raw.containers[i].eta.expected_p50_pod_utc);
assert.ok(shiftedCtns.length >= 5, "Expected scenario to shift container expected_p50_pod_utc timestamps");
const rsWaveDates = dock.computeArrivalWavesClient(redSea).map((w) => `${w.pod_locode}:${w.date}:${w.container_count}`).join("|");
assert.notStrictEqual(rsWaveDates, origWaveDates, "Arrival waves must shift under Red Sea scenario");

const rsMaeu = dock.computeCarrierScorecardsClient(redSea).find((s) => s.carrier_scac === "MAEU");
assert.ok(rsMaeu.avg_diff_vs_sys_days > origMaeu.avg_diff_vs_sys_days || rsMaeu.total_dnd_usd > origMaeu.total_dnd_usd);
assert.notStrictEqual(dock.renderCongestionTab(redSea), dock.renderCongestionTab(raw));
assert.notStrictEqual(dock.renderScorecardTab(redSea), dock.renderScorecardTab(raw));
const briefBase = fancy.buildBriefData(raw, { shock: {} });
const briefRs = fancy.buildBriefData(redSea, { shock: {} });
assert.notStrictEqual(briefRs.html, briefBase.html);
assert.notStrictEqual(briefRs.markdown, briefBase.markdown);

// 2. Baseline + custom What-If shock also shifts expected_p50_pod_utc, waves, scorecards & brief
const shocked = sim.applyScenario(raw, "baseline", {
  speed_delta_kn: -3.0,
  pod_congestion_extra_days: 3.5,
  free_time_delta_days: -2,
  chokepoint_extra_days: 0,
});
const shWaveDates = dock.computeArrivalWavesClient(shocked).map((w) => `${w.pod_locode}:${w.date}:${w.container_count}`).join("|");
assert.notStrictEqual(shWaveDates, origWaveDates, "Custom shock must shift arrival wave dates");
const shDndSum = dock.computeCarrierScorecardsClient(shocked).reduce((s, c) => s + c.total_dnd_usd, 0);
const baseDndSum = raw.carrier_scorecards.reduce((s, c) => s + c.total_dnd_usd, 0);
assert.ok(shDndSum > baseDndSum, "Custom shock must increase carrier scorecard D&D burn");

// 3. BYOD wizard emits MODERATE (not MEDIUM) and recalculates multi-container vessel avg_diff_vs_sys_days
const csv = "CNTR_NR,PO,POL,POD,Planned Arrival,Updated ETA,SCAC,IMO,Vessel\n"
  + "MSKU4128905,PO-A,CNSHA,DKAAR,2026-07-10,2026-07-11,MAEU,9812142,MV SHARED\n"
  + "MSKU9012340,PO-B,CNSHA,DKAAR,2026-07-10,2026-07-16,MAEU,9812142,MV SHARED\n";
const p = wiz.parseCsvText(csv);
const cm = wiz.mapColumns(p.headers);
const byod = wiz.buildByodPayload(p.records, cm, "POD_BERTH", { chokepoints: [], port_congestions: [] }, "multi.csv");
assert.strictEqual(byod.containers.length, 2);
assert.ok(!byod.containers.some((c) => c.risk.band === "MEDIUM"), "Risk band must use MODERATE, never MEDIUM");
assert.strictEqual(byod.containers[0].risk.band, "MODERATE");
assert.strictEqual(byod.vessels.length, 1);
assert.strictEqual(byod.vessels[0].container_count, 2);
assert.strictEqual(byod.vessels[0].avg_diff_vs_sys_days, 3.5);
assert.strictEqual(byod.vessels[0].worst_diff_vs_sys_days, 6.0);
console.log("LIVE_SCENARIO_AND_BYOD_OK");
"""
    proc = subprocess.run(
        ["node", "-e", node_script, str(render_dir), str(payload_file)],
        capture_output=True, text=True, timeout=25,
    )
    assert proc.returncode == 0, f"Node scenario/BYOD test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "LIVE_SCENARIO_AND_BYOD_OK" in proc.stdout
