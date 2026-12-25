"""Tests for Zero-CDN HTML Builder, XSS Escaping, and Headless Streamlit AppTest."""

from __future__ import annotations

import re
from pathlib import Path

from streamlit.testing.v1 import AppTest

from container_tracker.pipeline import run_control_tower
from container_tracker.render import build_control_tower_html, build_map_embed_html

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STREAMLIT_APP = PROJECT_ROOT / "src" / "container_tracker" / "streamlit_app.py"


class TestHtmlBuilderZeroCdnAndXss:
    def test_standalone_and_embed_html_zero_cdn(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        full_html = build_control_tower_html(payload)
        embed_html = build_map_embed_html(payload, height_px=640)

        for name, doc in (("standalone", full_html), ("embed", embed_html)):
            assert "<!DOCTYPE html>" in doc
            assert '<meta name="theme-color" id="ct-theme-color" content="#faf8f5"/>' in doc
            assert "viewport-fit=cover" in doc
            assert "window.__CT_PAYLOAD__" in doc
            assert "window.__CT_COASTLINES__" in doc
            assert 'id="ct-map-canvas"' in doc
            # Strictly ZERO external CDN script/stylesheet links
            assert not re.search(r"<script[^>]+src\s*=\s*['\"]https?://", doc, re.IGNORECASE), name
            assert not re.search(r"<link[^>]+href\s*=\s*['\"]https?://", doc, re.IGNORECASE), name
            for cdn in ("unpkg.com", "cdnjs.cloudflare.com", "cdn.jsdelivr.net", "fonts.googleapis.com"):
                assert cdn not in doc.lower(), f"Found CDN {cdn} in {name}"

        assert 'class="embed-mode"' in embed_html
        assert "height:640px" in embed_html
        assert 'id="ct-toggle-rail"' in full_html
        assert 'id="ct-toggle-rail"' not in embed_html

    def test_xss_script_breakout_is_safely_escaped(self) -> None:
        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        poison = "</script><script>window.__XSS_PWNED__=1;</script><!--evil-->"
        dumped = payload.model_dump(mode="json")
        dumped["containers"][0]["input"]["notes"] = poison
        dumped["containers"][0]["input"]["vessel_name"] = poison

        doc = build_control_tower_html(dumped)
        # Extract the payload assignment script block
        match = re.search(
            r"window\.__CT_PAYLOAD__\s*=\s*(.*?);\s*window\.__CT_COASTLINES__",
            doc,
            re.DOTALL,
        )
        assert match is not None
        payload_blob = match.group(1)
        assert "</script>" not in payload_blob.lower()
        assert "<!--" not in payload_blob
        assert "<\\/script>" in payload_blob
        assert "\\u003c!--evil-->" in payload_blob


class TestStreamlitAppHeadless:
    def test_streamlit_app_runs_cleanly_and_switches_scenario(self) -> None:
        at = AppTest.from_file(str(STREAMLIT_APP), default_timeout=30)
        at.run()

        assert len(at.exception) == 0, f"Streamlit exceptions: {at.exception}"
        assert len(at.error) == 0, f"Streamlit errors: {[e.value for e in at.error]}"
        assert len(at.title) == 1
        assert "Maritime Container Control Tower" in at.title[0].value

        # Verify all 6 top-level KPI metrics render
        assert len(at.metric) == 6
        labels = [m.label for m in at.metric]
        assert any("Faster" in lbl for lbl in labels)
        assert any("Silent Slips" in lbl for lbl in labels)
        assert any("D&D Exposure" in lbl for lbl in labels)

        # Switch scenario to red_sea_escalation via sidebar selectbox and re-run
        scenario_box = next(sb for sb in at.sidebar.selectbox if "Scenario" in sb.label)
        scenario_box.select("red_sea_escalation").run()
        assert len(at.exception) == 0, f"Streamlit exceptions after scenario switch: {at.exception}"
        assert len(at.error) == 0

        # Switch pace filter to Silent Slip and re-run
        pace_radio = next(r for r in at.sidebar.radio if "Pace Filter" in r.label)
        pace_radio.set_value("Silent Slip").run()
        assert len(at.exception) == 0
        assert len(at.error) == 0
