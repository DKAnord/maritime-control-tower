"""Zero-install single-file portable HTML builder with Plug-and-Play Launcher."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from container_tracker.models.analytics import ControlTowerPayload
from container_tracker.pipeline import run_control_tower
from container_tracker.render.html_builder import _render_html

DEFAULT_PORTABLE_OUT = Path("dist") / "container_control_tower_portable.html"


def _portable_launcher_html() -> str:
    """Render the optional Plug-and-Play Launcher dialog (closed by default so globe loads live)."""
    return (
        '<div id="ct-portable-launcher" role="dialog" aria-modal="true" '
        'aria-label="Maritime Control Tower Plug-and-Play Launcher">'
        '<div class="ct-launch-card">'
        '<div>'
        '<div class="ct-launch-eyebrow mono">Zero-Install · Zero-CDN · 100% Browser-Local</div>'
        '<h1 class="ct-launch-title">Maritime Container Control Tower</h1>'
        '<p class="ct-launch-sub">'
        'Launch straight into the 5-Clock ETA Radar &amp; 3D Globe with your own ERP/forwarder CSV/TSV '
        'or explore the embedded 42-container synthetic fleet.'
        '</p>'
        '</div>'
        '<div class="ct-launch-actions">'
        '<button type="button" class="ct-launch-tile primary-tile" id="ct-launcher-drop">'
        '<span class="ct-launch-tile-ico">📂</span>'
        '<span class="ct-launch-tile-head">Drop Your Fleet CSV/TSV → Column-Mapping Wizard</span>'
        '<span class="ct-launch-tile-desc">'
        'Auto-detects arbitrary headers, EU ;/, decimals, cp1252 encoding, and saves reusable JSON presets. '
        'Zero data leaves your browser.'
        '</span>'
        '</button>'
        '<button type="button" class="ct-launch-tile" id="ct-launcher-demo">'
        '<span class="ct-launch-tile-ico">🚢</span>'
        '<span class="ct-launch-tile-head">Load 42-Container Demo</span>'
        '<span class="ct-launch-tile-desc">'
        'Explore live WorldMonitor pace tethers, 5-Clock ETA diffs, Red Sea / Cape simulations, '
        '3D Globe, and D&amp;D arrival-wave crunches instantly.'
        '</span>'
        '</button>'
        '</div>'
        '<div class="ct-launch-foot mono">'
        '<span>Drag &amp; drop any .csv / .tsv anywhere on this window</span>'
        '<span>Shortcut: ⌘K Palette · G 3D Globe · T Theme</span>'
        '</div>'
        '</div>'
        '</div>'
    )


def build_portable_html(
    payload: ControlTowerPayload | dict[str, Any] | None = None,
    *,
    coastlines_path: Path | str | None = None,
) -> str:
    """Build deterministic zero-install single-file HTML embedding demo + Mapping Wizard."""
    demo_payload = (
        run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        if payload is None
        else payload
    )
    return _render_html(
        demo_payload,
        coastlines_path=coastlines_path,
        embed_mode=False,
        extra_body_html=_portable_launcher_html(),
        body_extra_cls="portable-mode",
    )


def write_portable_html(
    output_path: Path | str = DEFAULT_PORTABLE_OUT,
    *,
    payload: ControlTowerPayload | dict[str, Any] | None = None,
    coastlines_path: Path | str | None = None,
) -> Path:
    """Generate and write `container_control_tower_portable.html` as UTF-8."""
    dest = Path(output_path)
    doc = build_portable_html(payload=payload, coastlines_path=coastlines_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(doc, encoding="utf-8")
    return dest
