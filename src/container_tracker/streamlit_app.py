"""Thin Streamlit Control Tower v2 embedding the zero-CDN WorldMonitor HTML engine."""

from __future__ import annotations

import hashlib
import logging
import math
import tempfile
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from container_tracker._pipeline_helpers import _ASIA_PREFIXES, _EU_PREFIXES, _SCS_PORTS, _TPAC_PODS
from container_tracker._streamlit_mapper import render_column_mapping_wizard
from container_tracker._streamlit_panels import (
    NORDIC_CSS,
    render_brief_and_doctor_tab,
    render_change_log_panel,
    render_eta_explorer_tab,
    render_lane_calibrator_tab,
    render_waves_and_carriers_tab,
)
from container_tracker.engine import (
    build_exec_brief_html,
    build_exec_brief_markdown,
    export_calibrated_std_lt_csv,
    resolve_lane_std_lt,
)
from container_tracker.inputs import build_default_std_lts, load_std_lt_file
from container_tracker.models.analytics import ControlTowerPayload, WhatIfShock
from container_tracker.models.domain import LaneStdLT, MilestoneScope, PaceStatus, RouteRegime
from container_tracker.pipeline import VALID_SCENARIOS, run_control_tower
from container_tracker.render import build_control_tower_html, build_map_embed_html

logger = logging.getLogger(__name__)
_UPLOAD_DIR = Path(tempfile.gettempdir()) / "container_tracker_uploads"

st.set_page_config(
    page_title="Maritime Container Control Tower", page_icon="🚢", layout="wide", initial_sidebar_state="expanded"
)

_SCENARIO_LABELS: dict[str, str] = {
    "baseline": "Baseline (Current Live/Seeded State)",
    "red_sea_escalation": "Red Sea Escalation (Full Cape Reroute)",
    "rotterdam_strike": "Rotterdam 4d Terminal Strike",
    "panama_drought": "Panama Gatun Lake Drought (+6d)",
    "us_east_port_strike": "US East Coast Port Strike (USNYC/USSAV)",
    "typhoon_south_china_sea": "Cat-4 Typhoon South China Sea (HAIKUI-SIM)",
}


def _save_upload(uploaded: Any) -> tuple[Path | None, str | None]:
    """Persist uploaded bytes under a content-hash filename to avoid temp-file leaks."""
    if uploaded is None:
        return None, None
    raw = uploaded.getvalue()
    digest = hashlib.sha256(raw).hexdigest()[:16]
    suffix = Path(uploaded.name).suffix.lower() or ".csv"
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = _UPLOAD_DIR / f"{digest}{suffix}"
    if not dest.exists() or dest.stat().st_size != len(raw):
        dest.write_bytes(raw)
    return dest, digest


def _render_html_embed(html: str, height: int = 655) -> None:
    """Render embedded HTML using `st.iframe` (Streamlit >=1.55) with legacy fallback."""
    if hasattr(st, "iframe"):
        st.iframe(html, width="stretch", height=height)
    else:
        components.html(html, height=height, scrolling=False)


def _std_lts_to_rows(std_lts: list[LaneStdLT]) -> list[dict[str, Any]]:
    return [
        {
            "pol_locode": s.pol_locode, "pod_locode": s.pod_locode, "carrier_scac": s.carrier_scac,
            "route_regime": s.route_regime.value, "std_lt_op_days": s.std_lt_op_days,
            "std_lt_buf_days": s.std_lt_buf_days, "pod_dwell_days": s.pod_dwell_days,
            "inland_dray_days": s.inland_dray_days,
        }
        for s in std_lts
    ]


def _seed_std_lt_rows_from_payload(payload: ControlTowerPayload) -> list[dict[str, Any]]:
    """Build initial Std-LT editor rows from active dataset lanes or containers."""
    defaults = build_default_std_lts()
    if payload.lanes:
        return [
            {
                "pol_locode": m.pol_locode, "pod_locode": m.pod_locode, "carrier_scac": m.carrier_scac,
                "route_regime": m.route_regime.value, "std_lt_op_days": m.std_lt_op_days,
                "std_lt_buf_days": m.std_lt_buf_days, "pod_dwell_days": m.pod_dwell_p50 or 3.5,
                "inland_dray_days": 3.0,
            }
            for m in payload.lanes
        ]
    seen: set[tuple[str, str, str, RouteRegime]] = set()
    rows: list[dict[str, Any]] = []
    for tc in payload.containers:
        c = tc.input
        key = (c.pol_locode.upper(), c.pod_locode.upper(), c.carrier_scac.upper(), c.route_regime)
        if key in seen:
            continue
        seen.add(key)
        res = resolve_lane_std_lt(defaults, c.pol_locode, c.pod_locode, c.carrier_scac, c.route_regime)
        rows.append({
            "pol_locode": key[0], "pod_locode": key[1], "carrier_scac": key[2], "route_regime": key[3].value,
            "std_lt_op_days": res.std_lt_op_days if res else 30.0,
            "std_lt_buf_days": res.std_lt_buf_days if res else 4.0,
            "pod_dwell_days": res.pod_dwell_days if res else 3.5,
            "inland_dray_days": res.inland_dray_days if res else c.inland_dray_days,
        })
    return rows or _std_lts_to_rows(defaults)


def _rows_to_std_lt_overrides(rows: list[dict[str, Any]]) -> tuple[list[LaneStdLT], list[str]]:
    overrides: list[LaneStdLT] = []
    warnings: list[str] = []
    for idx, row in enumerate(rows, start=1):
        try:
            op, buf = float(row["std_lt_op_days"]), float(row["std_lt_buf_days"])
            dwell, dray = float(row.get("pod_dwell_days", 3.5)), float(row.get("inland_dray_days", 3.0))
            if not all(math.isfinite(v) for v in (op, buf, dwell, dray)):
                raise ValueError("lead-time values must be finite numbers")
            if op <= 0.0 or buf < 0.0 or dwell < 0.0 or dray < 0.0:
                raise ValueError("std_lt_op_days must be > 0 and buffer/dwell/dray >= 0")
            overrides.append(LaneStdLT(
                pol_locode=str(row["pol_locode"]).strip().upper(), pod_locode=str(row["pod_locode"]).strip().upper(),
                carrier_scac=str(row["carrier_scac"]).strip().upper(),
                route_regime=RouteRegime(str(row["route_regime"]).strip().upper()),
                std_lt_op_days=op, std_lt_buf_days=buf, pod_dwell_days=dwell, inland_dray_days=dray,
            ))
        except Exception as exc:
            msg = f"Row {idx} ({row.get('pol_locode', '?')}->{row.get('pod_locode', '?')}): {exc}"
            warnings.append(msg)
            logger.warning("Skipping invalid Std-LT override %s", msg)
    return overrides, warnings


def _overrides_cache_key(overrides: list[LaneStdLT]) -> tuple[tuple[Any, ...], ...]:
    return tuple(
        (s.pol_locode, s.pod_locode, s.carrier_scac, s.route_regime.value,
         s.std_lt_op_days, s.std_lt_buf_days, s.pod_dwell_days, s.inland_dray_days)
        for s in overrides
    )


@st.cache_data(ttl=120, show_spinner=False)
def _cached_run_control_tower(
    source: str, input_path: str | None, input_sig: str | None, std_lt_path: str | None,
    std_lt_sig: str | None, live_feeds: bool, scenario: str,
    shock_key: tuple[float, float, int, float], target_ms_value: str,
    overrides_key: tuple[tuple[Any, ...], ...] | None,
) -> ControlTowerPayload:
    _ = (input_sig, std_lt_sig)
    shock = WhatIfShock(
        speed_delta_kn=shock_key[0], pod_congestion_extra_days=shock_key[1],
        free_time_delta_days=shock_key[2], chokepoint_extra_days=shock_key[3],
    )
    overrides = [
        LaneStdLT(
            pol_locode=r[0], pod_locode=r[1], carrier_scac=r[2], route_regime=RouteRegime(r[3]),
            std_lt_op_days=r[4], std_lt_buf_days=r[5], pod_dwell_days=r[6], inland_dray_days=r[7],
        )
        for r in overrides_key
    ] if overrides_key else None
    return run_control_tower(
        source=source, input_path=input_path, std_lt_path=std_lt_path, live_feeds=live_feeds,
        scenario=scenario, shock=shock, target_milestone=MilestoneScope(target_ms_value),
        std_lt_overrides=overrides,
    )


@st.cache_data(ttl=120, show_spinner=False)
def _cached_control_tower_html(cache_key: tuple[Any, ...], _payload: ControlTowerPayload) -> str:
    _ = cache_key
    return build_control_tower_html(_payload)


@st.cache_data(ttl=120, show_spinner=False)
def _cached_map_embed_html(cache_key: tuple[Any, ...], _payload: ControlTowerPayload, height_px: int = 640) -> str:
    _ = cache_key
    return build_map_embed_html(_payload, height_px=height_px)


@st.cache_data(ttl=120, show_spinner=False)
def _cached_exec_briefs(cache_key: tuple[Any, ...], _payload: ControlTowerPayload) -> tuple[str, str]:
    _ = cache_key
    return build_exec_brief_markdown(_payload), build_exec_brief_html(_payload)


def _count_scenario_affected(scenario: str, containers: list[Any]) -> int | None:
    """Count fleet containers directly impacted by the selected disruption scenario."""
    if scenario == "baseline":
        return None
    if scenario == "panama_drought":
        return sum(1 for t in containers if t.input.route_regime == RouteRegime.PANAMA)
    if scenario == "us_east_port_strike":
        return sum(1 for t in containers if t.input.pod_locode.upper() in {"USNYC", "USSAV"})
    if scenario == "rotterdam_strike":
        return sum(1 for t in containers if t.input.pod_locode.upper() in {"NLRTM", "BEANR", "DEHAM", "DEBRV", "DKAAR", "DKFRC"})
    if scenario == "red_sea_escalation":
        return sum(
            1 for t in containers
            if t.input.pol_locode[:2].upper() in _ASIA_PREFIXES and t.input.pod_locode[:2].upper() in _EU_PREFIXES
            and t.input.route_regime in (RouteRegime.SUEZ, RouteRegime.CAPE)
        )
    if scenario == "typhoon_south_china_sea":
        return sum(
            1 for t in containers
            if t.input.pol_locode.upper() in _SCS_PORTS or t.input.pod_locode.upper() in _TPAC_PODS
            or bool({p.upper() for p in t.input.transshipment_ports} & {"SGSIN", "MYTPP"})
        )
    return None


def _filter_containers(containers: list[Any], pace_filter: str) -> list[Any]:
    if pace_filter == "Faster":
        return [c for c in containers if c.eta.pace_status == PaceStatus.FASTER]
    if pace_filter == "Slower":
        return [c for c in containers if c.eta.pace_status in (PaceStatus.SLOWER, PaceStatus.LAGGING)]
    if pace_filter == "Silent Slip":
        return [c for c in containers if c.eta.silent_slip]
    return containers


def _sync_dataset_overrides(src_key: str, ds_key: tuple[Any, ...], std_lt_path: Path | None) -> None:
    if st.session_state.get("std_lt_dataset_key") == ds_key:
        return
    st.session_state["std_lt_dataset_key"] = ds_key
    st.session_state.pop("std_lt_editor", None)
    if src_key == "synthetic":
        st.session_state["std_lt_overrides"] = _std_lts_to_rows(build_default_std_lts())
    elif src_key == "file" and std_lt_path is not None:
        try:
            loaded_std = load_std_lt_file(std_lt_path)
        except Exception as exc:
            logger.warning("Could not pre-seed Std-LT editor from %s: %s", std_lt_path, exc)
            loaded_std = []
        st.session_state["std_lt_overrides"] = _std_lts_to_rows(loaded_std) if loaded_std else None
    else:
        st.session_state["std_lt_overrides"] = None


def render_app() -> None:
    """Render the Streamlit Control Tower v2 UI in the Nordic Editorial default theme."""
    st.markdown(NORDIC_CSS, unsafe_allow_html=True)
    st.title("🚢 Maritime Container Control Tower")
    st.caption("Northern Simplicity · WorldMonitor Ship Pace Intelligence · 5-Clock ETA · Arrival Waves · Zero-CDN")

    with st.sidebar:
        st.header("Control Tower Inputs")
        source_choice = st.radio("Data Source", ["Synthetic Fleet", "Upload CSV/Excel", "Snowflake View"], index=0)
        uploaded_fleet, uploaded_std = None, None
        if source_choice == "Upload CSV/Excel":
            uploaded_fleet = st.file_uploader("Fleet File (CSV / TSV / XLSX / Parquet)", type=["csv", "tsv", "txt", "xlsx", "parquet"])
            uploaded_std = st.file_uploader("Optional Lane Std-LT File", type=["csv", "xlsx", "parquet"])
        milestone_label = st.selectbox("Milestone Alignment", ["POD Berth (VESSEL_POD_BERTH)", "DC Delivery (DC_DELIVERY)"])
        target_ms = MilestoneScope.DC_DELIVERY if "DC_DELIVERY" in milestone_label else MilestoneScope.VESSEL_POD_BERTH
        live_feeds = st.toggle(
            "Live Public Feeds (IMF PortWatch / NOAA / Digitraffic)", value=False,
            help="OFF by default for instant offline load. Turn ON to fetch live HTTPS public feeds.",
        )
        scenario = st.selectbox(
            "What-If Disruption Scenario", list(VALID_SCENARIOS), index=0,
            format_func=lambda k: _SCENARIO_LABELS.get(k, k),
        )
        with st.expander("🎛️ Custom Stress Shocks", expanded=False):
            speed_delta = st.slider("Speed Δ (kn)", min_value=-6.0, max_value=4.0, value=0.0, step=0.5)
            pod_delay = st.slider("POD Congestion (+d)", min_value=0.0, max_value=10.0, value=0.0, step=0.5)
            free_time_delta = st.slider("Free-Time Δ (d)", min_value=-4, max_value=4, value=0, step=1)
            chokepoint_delay = st.slider("Chokepoint Delay (+d)", min_value=0.0, max_value=10.0, value=0.0, step=0.5)
        pace_filter = st.radio("Pace Filter", ["All", "Faster", "Slower", "Silent Slip"], horizontal=True)

    src_key, input_path, input_sig, std_lt_path, std_lt_sig = "synthetic", None, None, None, None
    if source_choice == "Upload CSV/Excel":
        if uploaded_fleet is None:
            st.info("Upload a CSV, TSV, Excel (.xlsx), or Parquet fleet file in the sidebar (or switch to Synthetic Fleet).")
            return
        src_key = "file"
        scope_tag = "DC_DELIVERY" if target_ms == MilestoneScope.DC_DELIVERY else "POD_BERTH"
        input_path, input_sig = render_column_mapping_wizard(uploaded_fleet, scope=scope_tag)
        if input_path is None:
            return
        std_lt_path, std_lt_sig = _save_upload(uploaded_std)
    elif source_choice == "Snowflake View":
        src_key = "snowflake"

    _sync_dataset_overrides(src_key, (src_key, input_sig, std_lt_sig), std_lt_path)
    raw_overrides = st.session_state.get("std_lt_overrides")
    overrides, override_warnings = _rows_to_std_lt_overrides(raw_overrides) if raw_overrides else ([], [])
    shock_key = (float(speed_delta), float(pod_delay), int(free_time_delta), float(chokepoint_delay))
    run_key = (
        src_key, str(input_path) if input_path else None, input_sig,
        str(std_lt_path) if std_lt_path else None, std_lt_sig,
        bool(live_feeds), scenario, shock_key, target_ms.value,
        _overrides_cache_key(overrides) if overrides else None,
    )
    try:
        payload = _cached_run_control_tower(*run_key)
    except Exception as exc:
        st.error(f"Could not load `{source_choice}`: {exc}")
        return

    if st.session_state.get("std_lt_overrides") is None:
        st.session_state["std_lt_overrides"] = _seed_std_lt_rows_from_payload(payload)

    html_key = (*run_key, payload.generated_at_utc.isoformat())
    brief_md, brief_html = _cached_exec_briefs(html_key, payload)
    affected_ctns = _count_scenario_affected(scenario, payload.containers)

    with st.sidebar:
        if affected_ctns == 0:
            st.caption(f"ℹ️ `{scenario}` affects **0 containers** in the current fleet.")
        st.divider()
        st.download_button(
            "⬇️ 1-Click Download Shareable HTML", data=_cached_control_tower_html(html_key, payload),
            file_name=f"control_tower_{scenario}.html", mime="text/html", width="stretch",
        )
        b_col1, b_col2 = st.columns(2)
        b_col1.download_button(
            "📄 Brief (MD)", data=brief_md, file_name=f"exec_brief_{scenario}.md", mime="text/markdown", width="stretch"
        )
        b_col2.download_button(
            "🖨️ Brief (HTML)", data=brief_html, file_name=f"exec_brief_{scenario}.html", mime="text/html", width="stretch"
        )
        st.download_button(
            "🎯 Download Calibrated Std-LT CSV", data=export_calibrated_std_lt_csv(payload.calibrations),
            file_name="calibrated_std_lt.csv", mime="text/csv", width="stretch",
        )

    k = payload.kpis
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("🟢 Faster", k.faster_count)
    c2.metric("🔵 On Pace", k.on_pace_count)
    c3.metric("🟠 Slower / Lag", k.slower_count + k.lagging_count)
    c4.metric("⚡ Silent Slips", k.silent_slip_count)
    c5.metric("Avg Diff vs ERP", f"{k.avg_diff_vs_sys_days:+.1f}d")
    c6.metric("D&D Exposure", f"${k.total_dnd_exposure_usd:,.0f}")
    if affected_ctns == 0:
        st.info(
            f"Scenario **{_SCENARIO_LABELS.get(scenario, scenario)}** affects **0 containers** in the current "
            "fleet (port & chokepoint disruption signals are still updated)."
        )

    filtered = _filter_containers(payload.containers, pace_filter)
    tab_map, tab_eta, tab_waves, tab_lane, tab_brief = st.tabs([
        "🗺️ Live WorldMonitor Map & Triage", "⏱️ 5-Clock ETA Diff & Journey Explorer",
        "🌊 Arrival Waves & Carrier Scorecard", "📊 Lane Performance & Inline Std-LT Calibrator",
        "📄 Morning Brief & Snowflake / Adapter Doctor",
    ])
    with tab_map:
        render_change_log_panel(payload)
        _render_html_embed(_cached_map_embed_html(html_key, payload, height_px=640), height=655)
        st.subheader(f"Priority Triage Queue ({len(filtered)} / {len(payload.containers)} containers)")
        triage_rows = [
            {
                "Ref": t.input.shipment_ref, "Container": t.input.container_id or "(vessel-only)",
                "Vessel": t.vessel.vessel_name if t.vessel else (t.input.vessel_name or ""),
                "Lane": f"{t.input.pol_locode} → {t.input.pod_locode}", "Regime": t.input.route_regime.value,
                "Pace": t.eta.pace_status.value, "Diff vs ERP (d)": t.eta.diff_exp_vs_sys_days,
                "Risk": f"{t.risk.total_score:.0f} ({t.risk.band})", "Priority": t.risk.priority_score,
                "D&D ($)": t.risk.dnd.total_exposure_usd,
                "Top Playbook": t.risk.playbooks[0] if t.risk.playbooks else "",
            }
            for t in filtered
        ]
        st.dataframe(triage_rows, width="stretch", hide_index=True)
    with tab_eta:
        render_eta_explorer_tab(filtered)
    with tab_waves:
        render_waves_and_carriers_tab(payload)
    with tab_lane:
        edited = render_lane_calibrator_tab(payload, st.session_state["std_lt_overrides"], override_warnings)
        if edited != st.session_state["std_lt_overrides"]:
            st.session_state["std_lt_overrides"] = edited
            st.rerun()
    with tab_brief:
        render_brief_and_doctor_tab(payload, brief_md, brief_html)


if __name__ == "__main__":
    render_app()
