"""Self-contained zero-CDN WorldMonitor HTML Control Tower builder."""

from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Any

from container_tracker.models.analytics import ControlTowerPayload

_RENDER_DIR = Path(__file__).resolve().parent
_DEFAULT_COASTLINES = _RENDER_DIR.parent.parent.parent / "assets" / "world_coastlines_110m.json"
_CTN_POLYLINE_KEYS = ("route_coords", "completed_coords", "remaining_coords", "ghost_route_coords")
_MAX_CHANGE_LOG_ITEMS = 200


def _sanitize_json(obj: Any) -> Any:
    """Replace non-finite floats (NaN/Inf) with None for strict RFC-8259 JSON."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    return obj


def _round_coords(coords: Any) -> list[list[float]]:
    if not isinstance(coords, list):
        return []
    out: list[list[float]] = []
    for pt in coords:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            x, y = float(pt[0]), float(pt[1])
            if math.isfinite(x) and math.isfinite(y):
                out.append([round(x, 3), round(y, 3)])
    return out


def _safe_json_for_script(data: Any) -> str:
    """Serialize JSON safely for inline <script> embedding (XSS-safe, RFC-8259)."""
    kw: dict[str, Any] = {"separators": (",", ":"), "ensure_ascii": False, "default": str, "allow_nan": False}
    try:
        raw = json.dumps(data, **kw)
    except ValueError:
        raw = json.dumps(_sanitize_json(data), **kw)
    return raw.replace("</", "<\\/").replace("<!--", "\\u003c!--").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _load_asset(name: str, *, optional: bool = False) -> str:
    path = _RENDER_DIR / name
    return "" if (optional and not path.is_file()) else path.read_text(encoding="utf-8")


def _load_coastlines_json(coastlines_path: Path | str | None = None) -> str:
    """Load bundled Natural Earth 110m vector coastlines JSON."""
    candidates = [Path(coastlines_path)] if coastlines_path is not None else []
    candidates.extend([_DEFAULT_COASTLINES, Path.cwd() / "assets" / "world_coastlines_110m.json", _RENDER_DIR / "world_coastlines_110m.json"])
    for candidate in candidates:
        if candidate.is_file():
            return _safe_json_for_script(json.loads(candidate.read_text(encoding="utf-8")))
    return '{"type":"FeatureCollection","features":[]}'


def _compact_container(c: Any) -> Any:
    if not isinstance(c, dict):
        return c
    cc = {k: v for k, v in c.items() if k not in _CTN_POLYLINE_KEYS}
    if isinstance(cc.get("input"), dict) and "events" in cc["input"]:
        cc["input"] = {k: v for k, v in cc["input"].items() if k != "events"}
    return cc


def _compact_vessel(v: Any) -> Any:
    if not isinstance(v, dict):
        return v
    return {k: (_round_coords(val) if k in _CTN_POLYLINE_KEYS and isinstance(val, list) else val) for k, val in v.items()}


def _compact_payload(dumped: dict[str, Any]) -> dict[str, Any]:
    """Strip unused container polylines/events, round vessel polylines, cap change_logs."""
    out = dict(dumped)
    if isinstance(out.get("containers"), list):
        out["containers"] = [_compact_container(c) for c in out["containers"]]
    if isinstance(out.get("vessels"), list):
        out["vessels"] = [_compact_vessel(v) for v in out["vessels"]]
    if isinstance(out.get("change_logs"), dict):
        out["change_logs"] = {
            dt: ({**snap, "items": snap["items"][:_MAX_CHANGE_LOG_ITEMS]} if isinstance(snap, dict) and isinstance(snap.get("items"), list) and len(snap["items"]) > _MAX_CHANGE_LOG_ITEMS else snap)
            for dt, snap in out["change_logs"].items()
        }
    return out


def _serialize_payload(payload: ControlTowerPayload | dict[str, Any]) -> tuple[str, str]:
    """Return (escaped_json, scenario_name) from a ControlTowerPayload or dict."""
    if isinstance(payload, ControlTowerPayload):
        return _safe_json_for_script(_compact_payload(payload.model_dump(mode="json"))), payload.scenario_name
    dumped = _compact_payload(dict(payload))
    return _safe_json_for_script(dumped), str(dumped.get("scenario_name", "baseline"))


def _ico(d: str) -> str:
    return f'<svg class="ct-ico" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{d}</svg>'


def _scenario_btn(key: str, label: str, active: str) -> str:
    cls = "ct-btn scenario-active" if key == active else "ct-btn"
    return f'<button class="{cls}" data-scenario="{html.escape(key)}">{html.escape(label)}</button>'


def _modals_html() -> str:
    """Render Command Palette, Shortcuts Help, BYOD CSV & Printable Brief modals."""
    up_svg = _ico('<path d="M8 10V3m0 0L5.5 5.5M8 3l2.5 2.5M3 11v1.5A1.5 1.5 0 0 0 4.5 14h7a1.5 1.5 0 0 0 1.5-1.5V11"/>')
    doc_svg = _ico('<path d="M4 2.5h5.5L12.5 5.5v8H4z"/><path d="M9.5 2.5v3h3M6 8.5h4M6 11h4"/>')
    return (
        '<div class="ct-modal-backdrop" id="ct-cmdk-modal"><div class="ct-modal">'
        '<input type="search" id="ct-cmdk-input" class="ct-cmdk-input" placeholder="Search containers, vessels, ports, chokepoints, scenarios, actions..."/>'
        '<div class="ct-cmdk-list" id="ct-cmdk-list"></div>'
        '<div class="ct-cmdk-foot mono"><span><kbd>↑</kbd><kbd>↓</kbd> Navigate · <kbd>Enter</kbd> Select · <kbd>Esc</kbd> Close</span><span>WorldMonitor Tactical Palette</span></div>'
        '</div></div>'
        '<div class="ct-modal-backdrop" id="ct-help-modal"><div class="ct-modal">'
        '<div class="ct-modal-head"><span class="ct-modal-title">Tactical Keyboard Shortcuts</span><button class="ct-btn ct-btn-icon ct-modal-close" aria-label="Close">&times;</button></div>'
        '<div class="ct-modal-body"><div class="ct-kbd-grid">'
        '<div class="ct-kbd-row"><span>Command Palette</span><span><kbd>⌘K</kbd> / <kbd>/</kbd></span></div>'
        '<div class="ct-kbd-row"><span>Play / Pause Timeline</span><kbd>Space</kbd></div>'
        '<div class="ct-kbd-row"><span>Solar Day/Night Overlay</span><kbd>D</kbd></div>'
        '<div class="ct-kbd-row"><span>3D Globe / Flat Map</span><kbd>G</kbd></div>'
        '<div class="ct-kbd-row"><span>Ocean NM Ruler</span><kbd>R</kbd></div>'
        '<div class="ct-kbd-row"><span>Nordic / Dark Theme</span><kbd>T</kbd></div>'
        '<div class="ct-kbd-row"><span>Close Modals / Ruler</span><kbd>Esc</kbd></div>'
        '<div class="ct-kbd-row"><span>Shortcuts Cheat Sheet</span><kbd>?</kbd></div>'
        '<div class="ct-kbd-row"><span>BYOD Fleet CSV</span><span>Drag &amp; Drop</span></div>'
        '</div></div></div></div>'
        '<div class="ct-modal-backdrop" id="ct-delta-modal"><div class="ct-modal wide">'
        '<div class="ct-modal-head ct-delta-head">'
        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">'
        '<span class="ct-modal-title">Δ Morning Change-Log</span>'
        '<select id="ct-delta-modal-select" class="ct-since-select mono" aria-label="Compare since date"></select>'
        '</div>'
        '<button class="ct-btn ct-btn-icon ct-modal-close" aria-label="Close">&times;</button>'
        '</div>'
        '<div class="ct-modal-body">'
        '<div class="ct-delta-kpis mono" id="ct-delta-kpis"></div>'
        '<div class="ct-delta-list" id="ct-delta-list"></div>'
        '</div></div></div>'
        '<div class="ct-modal-backdrop" id="ct-csv-modal"><div class="ct-modal wizard">'
        f'<div class="ct-modal-head"><span class="ct-modal-title">{up_svg} Browser-Local Column-Mapping Wizard</span><button class="ct-btn ct-btn-icon ct-modal-close" aria-label="Close">&times;</button></div>'
        '<div class="ct-modal-body"><div id="ct-csv-summary" class="ct-section"></div>'
        '<div id="ct-wizard-mount" style="display:flex;flex-direction:column;gap:9px"></div>'
        '<div class="ct-section-title"><span>Select ERP ETA Target Milestone Scope</span></div>'
        '<div class="ct-scope-cards">'
        '<div class="ct-scope-card selected" data-scope="POD_BERTH"><strong>POD Berth Arrival</strong><div style="font-size:10.5px;color:var(--text-secondary);margin-top:3px">ERP ETA represents ocean vessel discharge at destination port.</div></div>'
        '<div class="ct-scope-card" data-scope="DC_DELIVERY"><strong>DC / Warehouse Delivery</strong><div style="font-size:10.5px;color:var(--text-secondary);margin-top:3px">ERP ETA includes port dwell + inland drayage (+3.5d bridge).</div></div>'
        '</div><div style="display:flex;justify-content:flex-end;gap:8px;margin-top:4px">'
        '<button class="ct-btn ct-modal-close">Cancel</button>'
        '<button class="ct-btn primary" id="ct-csv-apply">Launch Into 5-Clock Radar &amp; Globe</button>'
        '</div></div></div></div>'
        '<div class="ct-modal-backdrop" id="ct-brief-modal"><div class="ct-modal wide">'
        f'<div class="ct-modal-head ct-no-print"><span class="ct-modal-title">{doc_svg} Executive Maritime Standup Brief</span>'
        '<div style="display:flex;gap:6px"><button class="ct-btn primary" id="ct-brief-print">Print / Save PDF</button>'
        '<button class="ct-btn" id="ct-brief-copy">Copy Standup Markdown</button>'
        '<button class="ct-btn ct-btn-icon ct-modal-close" aria-label="Close">&times;</button></div></div>'
        '<div class="ct-modal-body" id="ct-brief-body"></div></div></div>'
        f'<div id="ct-csv-drop-overlay"><div class="ct-drop-box"><div style="margin-bottom:6px">{up_svg}</div>'
        '<strong style="font-size:15px">Drop Fleet CSV/TSV Anywhere</strong>'
        '<div style="color:var(--text-secondary);margin-top:4px">100% browser-local · Fuzzy Column-Mapping Wizard · ISO 6346 Mod-11 check</div>'
        '</div></div><input type="file" id="ct-csv-file" accept=".csv,.tsv,.txt,text/csv,text/tab-separated-values" style="display:none"/>'
    )


def _render_html(
    payload: ControlTowerPayload | dict[str, Any],
    *,
    coastlines_path: Path | str | None = None,
    embed_mode: bool = False,
    height_px: int | None = None,
    extra_body_html: str = "",
    body_extra_cls: str = "",
) -> str:
    payload_json, active_scenario = _serialize_payload(payload)
    coastlines_json = _load_coastlines_json(coastlines_path)
    css = "\n".join([_load_asset("styles.css"), _load_asset("styles_extras.css"), _load_asset("styles_wizard.css", optional=True)])
    js_names = ("map_sim.js", "map_extras.js", "map_globe.js", "map_canvas.js", "inspector_ui.js", "analytics_dock.js", "mapping_wizard.js", "components_ui.js", "fancy_extras.js")
    js_blocks = "\n".join(f"<script>{_load_asset(n, optional=(n in ('map_extras.js', 'map_globe.js', 'mapping_wizard.js')))}</script>" for n in js_names)
    body_cls = " ".join(c for c in ("embed-mode" if embed_mode else "", body_extra_cls) if c)
    extra_css = f"html,body,.ct-shell{{height:{int(height_px)}px;max-height:{int(height_px)}px;}}" if embed_mode and height_px else ""
    scenario_buttons = "\n".join(
        _scenario_btn(k, lbl, active_scenario)
        for k, lbl in (("baseline", "Baseline"), ("red_sea_escalation", "Red Sea"), ("rotterdam_strike", "Rotterdam Strike"), ("panama_drought", "Panama Drought"), ("us_east_port_strike", "US East Strike"), ("typhoon_south_china_sea", "SCS Typhoon"))
    )
    menu_svg = _ico('<path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h7.5"/>')
    up_svg = _ico('<path d="M8 10V3m0 0L5.5 5.5M8 3l2.5 2.5M3 11v1.5A1.5 1.5 0 0 0 4.5 14h7a1.5 1.5 0 0 0 1.5-1.5V11"/>')
    doc_svg = _ico('<path d="M4 2.5h5.5L12.5 5.5v8H4z"/><path d="M9.5 2.5v3h3M6 8.5h4"/>')
    rss_svg = _ico('<circle cx="4.5" cy="11.5" r="1"/><path d="M3.5 7.5a5 5 0 0 1 5 5M3.5 4a8.5 8.5 0 0 1 8.5 8.5"/>')
    moon_svg = _ico('<path d="M12.8 9.8A5.5 5.5 0 0 1 6.2 3.2a5.5 5.5 0 1 0 6.6 6.6Z"/>')
    rail_toggle = "" if embed_mode else f'<button class="ct-btn" id="ct-toggle-rail" title="Toggle Triage Rail">{menu_svg}<span>Fleet</span></button>'

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"/>
<meta name="color-scheme" content="light dark"/>
<meta name="theme-color" id="ct-theme-color" content="#faf8f5"/>
<title>Maritime Control Tower — Northern Simplicity Fleet Pace &amp; Congestion</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Ccircle cx='16' cy='16' r='14' fill='%231D1A17'/%3E%3Ccircle cx='16' cy='16' r='9' fill='none' stroke='%232D6A4F' stroke-width='2.5'/%3E%3Cpath d='M9 17 L16 11 L23 17 L16 21 Z' fill='%23FAF8F5'/%3E%3C/svg%3E"/>
<style>{css}\n{extra_css}</style>
</head>
<body class="{body_cls}">
<div class="ct-shell">
  <header class="ct-topbar">
    <div class="ct-brand">
      {rail_toggle}
      <span class="ct-brand-dot"></span>
      <div>
        <div class="ct-brand-title">Maritime Control Tower</div>
        <div class="ct-brand-sub mono">5-Clock ETA · Zero-CDN</div>
      </div>
    </div>
    <div class="ct-kpi-strip mono">
      <button class="ct-kpi-pill faster" data-filter="FASTER" title="Filter Faster vessels"><span class="ct-dot dot-emerald"></span><span>Faster</span><span class="val" id="kpi-faster">0</span></button>
      <button class="ct-kpi-pill on-pace" data-filter="ALL" title="Show All vessels"><span class="ct-dot dot-cyan"></span><span>On Pace</span><span class="val" id="kpi-onpace">0</span></button>
      <button class="ct-kpi-pill slower" data-filter="SLOWER" title="Filter Slower / Lagging"><span class="ct-dot dot-amber"></span><span>Slower</span><span class="val" id="kpi-slower">0</span></button>
      <button class="ct-kpi-pill slip" data-filter="SILENT_SLIP" title="Filter Silent Slips"><span class="ct-dot dot-crimson"></span><span>Slip</span><span class="val" id="kpi-slip">0</span></button>
      <div class="ct-kpi-pill" title="Active Chokepoint Alerts"><span class="ct-dot dot-amber"></span><span>Alerts</span><span class="val" id="kpi-alerts">0</span></div>
      <div class="ct-kpi-pill" title="Projected D&D Exposure"><span>D&amp;D</span><span class="val" id="kpi-dnd">$0k</span></div>
      <div class="ct-since-pill" id="ct-since-pill" title="Compare fleet ETA drift since selected date">
        <span class="ct-since-lbl mono">Δ Since</span>
        <select id="ct-since-select" class="ct-since-select mono" aria-label="Changes since date"></select>
        <button class="ct-delta-btn mono" id="ct-delta-btn" title="Open Morning Change-Log">Δ 0</button>
      </div>
    </div>
    <div class="ct-top-actions">
      <div id="ct-byod-banner" class="mono"><span id="ct-byod-label">CSV Active</span><button class="ct-btn" id="ct-byod-reset" style="padding:1px 5px;font-size:10px">Reset Demo</button></div>
      <button class="ct-btn mono" id="ct-cmdk-btn" title="Command Palette (⌘K or /)">⌘K</button>
      <button class="ct-btn" id="ct-csv-btn" title="Load Your Own CSV/TSV — Browser-Local Column-Mapping Wizard">{up_svg}<span>Import CSV</span></button>
      <button class="ct-btn" id="ct-brief-btn" title="Printable Executive Standup Brief">{doc_svg}<span>Brief</span></button>
      <button class="ct-btn" id="ct-health-btn" title="Feed Freshness">{rss_svg}<span>Feeds</span></button>
      <button class="ct-btn" id="ct-theme-btn" title="Toggle Nordic Light / Obsidian Dark (T)">{moon_svg}<span>Dark</span></button>
      <button class="ct-btn ct-btn-icon mono" id="ct-help-btn" title="Keyboard Shortcuts (?)" aria-label="Keyboard Shortcuts">?</button>
      <div class="ct-popover" id="ct-health-popover"></div>
    </div>
  </header>
  <div class="ct-ticker">
    <span class="ct-ticker-label"><span class="ct-dot dot-crimson"></span>Live Intel</span>
    <div class="ct-ticker-items" id="ct-ticker-items"></div>
  </div>
  <div class="ct-stage">
    <aside class="ct-rail" id="ct-rail">
      <div class="ct-rail-head">
        <div class="ct-rail-title-row">
          <span class="ct-rail-title">Priority Fleet Triage</span>
          <span class="mono" id="ct-rail-count" style="font-size:10px;color:var(--text-muted)">0 / 0</span>
        </div>
        <input type="search" id="ct-search" class="ct-search" placeholder="Search container, vessel, carrier, POL/POD, notes..."/>
        <div class="ct-filter-row">
          <button class="ct-btn active" data-filter="ALL">All</button>
          <button class="ct-btn" data-filter="WATCH">Watch</button>
          <button class="ct-btn" data-filter="FASTER"><span class="ct-dot dot-emerald"></span>Faster</button>
          <button class="ct-btn" data-filter="SLOWER"><span class="ct-dot dot-amber"></span>Slower</button>
          <button class="ct-btn" data-filter="SILENT_SLIP"><span class="ct-dot dot-crimson"></span>Slip</button>
          <button class="ct-btn" data-filter="CRITICAL"><span class="ct-dot dot-crimson"></span>Crit</button>
        </div>
      </div>
      <div class="ct-rail-list" id="ct-rail-list"></div>
    </aside>
    <main class="ct-map-wrap">
      <canvas id="ct-map-canvas"></canvas>
      <div class="ct-hud-top-left">
        <div class="ct-hud-row">
          <button class="ct-btn active" data-layer="tethers">Pace Tethers</button>
          <button class="ct-btn active" data-layer="lanes">Sea Lanes</button>
          <button class="ct-btn active" data-layer="chokepoints">Chokepoints</button>
          <button class="ct-btn active" data-layer="congestion">Congestion</button>
          <button class="ct-btn active" data-layer="storms">Storms</button>
          <button class="ct-btn active" data-layer="diversions">Cape Diversions</button>
        </div>
        <div class="ct-hud-row">{scenario_buttons}</div>
      </div>
      <div class="ct-hud-top-right">
        <div class="ct-pill-group">
          <button class="ct-btn" data-region="asia_eu">Asia → Europe</button>
          <button class="ct-btn" data-region="south_asia">PK / BD / IN</button>
          <button class="ct-btn" data-region="nordics_dk">Nordics &amp; DK</button>
          <button class="ct-btn" data-region="cape_route">Cape Route</button>
          <button class="ct-btn active" data-region="global">Global</button>
        </div>
        <div class="ct-pill-group ct-shock-wrap">
          <button class="ct-btn globe-on" id="ct-globe-btn" title="Toggle 3D Orthographic Globe / Flat Map (G)">Flat</button>
          <button class="ct-btn tool-on" id="ct-btn-daynight" title="Toggle Solar Day/Night Terminator (D)">Day/Night</button>
          <button class="ct-btn" id="ct-btn-ruler" title="Ocean Nautical-Mile Ruler (R)">Ruler</button>
          <button class="ct-btn" id="ct-btn-tour" title="Wallboard Auto-Tour">Tour</button>
          <button class="ct-btn" id="ct-btn-shocks" title="Custom What-If Shock Sliders">Shocks</button>
          <button class="ct-btn ct-btn-icon" id="ct-zoom-in" title="Zoom In" aria-label="Zoom In">+</button>
          <button class="ct-btn ct-btn-icon" id="ct-zoom-out" title="Zoom Out" aria-label="Zoom Out">−</button>
          <div class="ct-shock-popover" id="ct-shock-popover">
            <div class="ct-section-title"><span>Custom What-If Shocks</span><button class="ct-btn" id="ct-shock-reset" style="padding:1px 6px;font-size:10px">Reset</button></div>
            <div class="ct-slider-row"><div class="ct-slider-head"><span>Fleet Speed Δ</span><strong class="mono" id="ct-shock-speed-val">0.0 kn</strong></div><input type="range" id="ct-shock-speed" min="-5" max="4" step="0.5" value="0"/></div>
            <div class="ct-slider-row"><div class="ct-slider-head"><span>POD Anchorage Wait +</span><strong class="mono" id="ct-shock-wait-val">+0.0 d</strong></div><input type="range" id="ct-shock-wait" min="0" max="8" step="0.5" value="0"/></div>
            <div class="ct-slider-row"><div class="ct-slider-head"><span>Free-Time Allowance Δ</span><strong class="mono" id="ct-shock-ft-val">0 d</strong></div><input type="range" id="ct-shock-ft" min="-3" max="5" step="1" value="0"/></div>
          </div>
        </div>
      </div>
      <div id="ct-tour-banner"></div>
      <div id="ct-cursor-coords" class="mono">24.0°N 048.0°E · Z 1.9x</div>
      <div class="ct-legend mono">
        <div class="ct-legend-row"><span class="ct-swatch" style="background:var(--emerald)"></span>FASTER (-Xd ahead + tether)</div>
        <div class="ct-legend-row"><span class="ct-swatch" style="background:var(--cyan)"></span>ON PACE (±1d)</div>
        <div class="ct-legend-row"><span class="ct-swatch" style="background:var(--amber)"></span>SLOWER (+1d..+4d lag)</div>
        <div class="ct-legend-row"><span class="ct-swatch" style="background:var(--crimson)"></span>LAGGING / SILENT SLIP</div>
      </div>
      <div class="ct-hud-bottom">
        <div class="ct-wave-spark-wrap">
          <span class="ct-wave-spark-label mono" title="Daily Port Arrival Waves (amber/crimson = >=3 CTN crunch)">Waves</span>
          <div class="ct-wave-spark" id="ct-wave-spark"></div>
        </div>
        <div class="ct-scrubber-row">
          <button class="ct-btn ct-btn-icon" id="ct-scrub-play" title="Play / Pause Timeline (Space)" aria-label="Play or pause timeline">▶</button>
          <div class="ct-scrubber">
            <span class="mono" style="font-size:10px;color:var(--text-muted)">-14d</span>
            <input type="range" id="ct-scrub-range" min="-14" max="14" step="0.5" value="0" aria-label="Timeline day offset"/>
            <span class="mono" style="font-size:10px;color:var(--text-muted)">+14d</span>
            <span class="ct-scrub-val mono" id="ct-scrub-val">NOW (T+0d)</span>
          </div>
        </div>
      </div>
      <aside class="ct-inspector" id="ct-inspector">
        <div class="ct-insp-head">
          <div id="ct-insp-head-content" style="flex:1;min-width:0"></div>
          <button class="ct-btn ct-btn-icon" id="ct-insp-close" title="Close Inspector (Esc)" aria-label="Close Inspector">&times;</button>
        </div>
        <div class="ct-insp-body" id="ct-insp-body"></div>
      </aside>
    </main>
  </div>
  <section class="ct-dock collapsed" id="ct-dock">
    <div class="ct-dock-bar">
      <div class="ct-dock-tabs">
        <button class="ct-btn active" data-dock-tab="lanes">Lane Matrix</button>
        <button class="ct-btn" data-dock-tab="calibration">ERP Std-LT Calibrator</button>
        <button class="ct-btn" data-dock-tab="congestion">Congestion &amp; Waves</button>
        <button class="ct-btn" data-dock-tab="dnd">D&amp;D Burn Board</button>
        <button class="ct-btn" data-dock-tab="scorecard">Carrier Scorecard</button>
      </div>
      <button class="ct-btn" id="ct-toggle-dock">Analytics Dock</button>
    </div>
    <div class="ct-dock-body" id="ct-dock-body"></div>
  </section>
</div>
<div id="ct-map-tooltip"></div>
{_modals_html()}
{extra_body_html}
<script>
window.__CT_PAYLOAD__ = {payload_json};
window.__CT_COASTLINES__ = {coastlines_json};
</script>
{js_blocks}
</body>
</html>
"""


def build_control_tower_html(payload: ControlTowerPayload | dict[str, Any], coastlines_path: Path | str | None = None) -> str:
    """Assemble a standalone, zero-CDN WorldMonitor Control Tower HTML document."""
    return _render_html(payload, coastlines_path=coastlines_path, embed_mode=False)


def build_map_embed_html(payload: ControlTowerPayload | dict[str, Any], height_px: int = 620, coastlines_path: Path | str | None = None) -> str:
    """Assemble a compact zero-CDN WorldMonitor map + HUD embed for Streamlit."""
    return _render_html(payload, coastlines_path=coastlines_path, embed_mode=True, height_px=height_px)
