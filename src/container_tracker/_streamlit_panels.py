"""Modular Streamlit v2 tab panels for Arrival Waves, Carrier Scorecards, Brief, and Doctor."""

from __future__ import annotations

import html as html_lib
import importlib.util
import os
from collections import defaultdict
from typing import Any

import streamlit as st

from container_tracker.config import configure_corporate_tls, get_settings
from container_tracker.models.analytics import ControlTowerPayload

_GRADE_BADGE = {"A": "🟢 A", "B": "🔵 B", "C": "🟠 C", "D": "🔴 D"}
_CRUNCH_BADGE = {"CRUNCH": "🔴 CRUNCH", "ELEVATED": "🟠 ELEVATED", "NORMAL": "🟢 NORMAL"}
_CHANGE_BADGE = {
    "SLIPPED": "🟠 SLIPPED",
    "SPED_UP": "🟢 SPED UP",
    "REGIME_SWITCH": "🧭 REGIME",
    "NEW_SILENT_SLIP": "⚡ SILENT SLIP",
    "NEW_DND_BURN": "🔥 D&D BURN",
}
_LEG_BADGE = {"DONE": "✅ DONE", "ACTIVE": "🔵 ACTIVE", "UPCOMING": "⏳ UPCOMING"}
NORDIC_CSS = (
    "<style>html,body,[class*='css']{font-family:'Helvetica Neue','Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#1D1A17;}"
    ".stApp{background-color:#FAF8F5;}section[data-testid='stSidebar']{background-color:#F2EEE8;border-right:1px solid #DDD4C8;}"
    "h1,h2,h3{letter-spacing:-0.02em;color:#1D1A17;font-weight:600;}[data-testid='stCaptionContainer']{color:#6B6259;letter-spacing:0.02em;}"
    "[data-testid='stMetric']{background:#FFF;border:1px solid #DDD4C8;border-radius:6px;padding:0.75rem 0.9rem;box-shadow:0 4px 18px rgba(29,26,23,0.05);font-variant-numeric:tabular-nums;}"
    "[data-testid='stMetricLabel']{color:#6B6259;font-size:0.76rem;text-transform:uppercase;letter-spacing:0.08em;}[data-testid='stMetricValue']{color:#1D1A17;font-weight:600;}"
    ".stDownloadButton button,.stButton button{background-color:#FFF;color:#1D1A17;border:1px solid #C8BEB0;border-radius:5px;}"
    ".stDownloadButton button:hover,.stButton button:hover{background-color:#EAE3D9;border-color:#8C6D4F;color:#1D1A17;}"
    ".stTabs [data-baseweb='tab-list']{gap:0.35rem;border-bottom:1px solid #DDD4C8;}.stTabs [data-baseweb='tab']{color:#6B6259;border-radius:4px 4px 0 0;padding:0.5rem 0.9rem;}"
    ".stTabs [aria-selected='true']{color:#1D1A17;background-color:#FFF;border-bottom:2px solid #8C6D4F;}iframe{border:1px solid #DDD4C8;border-radius:6px;}</style>"
)


def render_change_log_panel(payload: ControlTowerPayload) -> None:
    """Render 'Δ What Changed Since...' interactive baseline selector and container delta feed."""
    dates = payload.available_since_dates
    if not dates or not payload.change_logs:
        return

    default_date = payload.default_since_date if payload.default_since_date in dates else dates[0]
    default_idx = dates.index(default_date)

    with st.expander("Δ What Changed Since Selected Date", expanded=True):
        top_l, top_r = st.columns([2, 3])
        with top_l:
            selected_date = st.selectbox(
                "Compare current fleet against baseline date",
                options=dates,
                index=default_idx,
                format_func=lambda d: payload.change_logs[d].label if d in payload.change_logs else d,
                key="delta_since_date_select",
            )
        snap = payload.change_logs.get(selected_date)
        if snap is None:
            st.info("No delta snapshot available for selected date.")
            return
        with top_r:
            st.caption(
                f"Baseline: **{snap.label}** · Avg Δ vs ERP: **`{snap.avg_diff_delta_days:+.2f}d`** · "
                f"{len(snap.items)} container event(s) flagged"
            )

        kpi_cards = [
            ("🟠 Slipped", str(snap.slipped_count), "#B45309"),
            ("🟢 Sped Up", str(snap.sped_up_count), "#2F6F4E"),
            ("🧭 Regime Switch", str(snap.regime_switched_count), "#8C6D4F"),
            ("⚡ New Silent Slip", str(snap.new_silent_slips), "#A63A3A"),
            ("🔥 New D&D Burn", str(snap.new_dnd_entries), "#A63A3A"),
        ]
        cards_html = "".join(
            f'<div style="flex:1;min-width:110px;background:#FFFFFF;border:1px solid #DDD4C8;border-radius:6px;'
            f'padding:8px 10px;"><div style="font-size:11px;color:#6B6259;text-transform:uppercase;'
            f'letter-spacing:.05em">{html_lib.escape(lbl)}</div>'
            f'<div style="font-size:20px;font-weight:600;color:{color};font-variant-numeric:tabular-nums">'
            f'{html_lib.escape(val)}</div></div>'
            for lbl, val, color in kpi_cards
        )
        st.markdown(f'<div style="display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 10px">{cards_html}</div>', unsafe_allow_html=True)

        if not snap.items:
            st.success(f"No material schedule, regime, silent-slip, or D&D changes since {snap.since_date}.")
            return

        delta_rows = [
            {
                "Change": _CHANGE_BADGE.get(it.change_type, it.change_type),
                "Container": it.container_id,
                "Ref": it.shipment_ref,
                "Lane": it.lane,
                "Carrier": it.carrier_scac,
                "Vessel": it.vessel_name,
                "Prev Diff (d)": it.prev_diff_days,
                "Curr Diff (d)": it.curr_diff_days,
                "Δ (d)": it.delta_days,
                "ETA Shift": f"{it.prev_eta} → {it.curr_eta}" if it.prev_eta and it.curr_eta else "—",
                "Summary": it.summary,
            }
            for it in snap.items
        ]
        st.dataframe(delta_rows, width="stretch", hide_index=True)


def render_eta_explorer_tab(filtered: list[Any]) -> None:
    """Render Tab 2: 5-Clock ETA Diff table, Journey Leg breakdown, DK Holiday D&D & Slip Curve."""
    eta_rows = [
        {
            "Ref": t.input.shipment_ref,
            "Container": t.input.container_id or "(vessel-only)",
            "Carrier": t.input.carrier_scac,
            "Pace": t.eta.pace_status.value,
            "Std-LT ETA": t.eta.std_lt_eta_target_utc.date().isoformat(),
            "ERP ETA": t.eta.system_eta_target_utc.date().isoformat(),
            "Carrier ETA": t.eta.carrier_eta_target_utc.date().isoformat()
            if t.eta.carrier_eta_target_utc
            else "—",
            "AIS ETA": t.eta.ais_eta_target_utc.date().isoformat() if t.eta.ais_eta_target_utc else "—",
            "Expected P50": t.eta.expected_p50_target_utc.date().isoformat(),
            "Expected P80": t.eta.expected_p80_target_utc.date().isoformat(),
            "Diff vs ERP": t.eta.diff_exp_vs_sys_days,
            "Diff vs Std-LT": t.eta.diff_vs_std_lt_days,
            "Silent Slip": "⚡ YES" if t.eta.silent_slip else "No",
        }
        for t in filtered
    ]
    st.dataframe(eta_rows, width="stretch", hide_index=True)

    if not filtered:
        st.info("No containers match the active pace filter.")
        return

    seen_keys: dict[str, int] = {}
    option_map: dict[str, Any] = {}
    for t in filtered:
        base_lbl = f"{t.input.shipment_ref} · {t.input.container_id}" if t.input.container_id else t.input.shipment_ref
        seen_keys[base_lbl] = seen_keys.get(base_lbl, 0) + 1
        label = base_lbl if seen_keys[base_lbl] == 1 else f"{base_lbl} #{seen_keys[base_lbl]}"
        option_map[label] = t
    chosen_label = st.selectbox("Inspect Journey Legs, DK Holiday Clock, Slip Curve & Risk Drivers", list(option_map))
    chosen = option_map[chosen_label]

    if chosen.journey_legs:
        st.markdown(
            f"**🧭 Leg-by-Leg Journey Breakdown — `{chosen.input.container_id or chosen.input.shipment_ref}` "
            f"({chosen.input.pol_locode} → {chosen.input.pod_locode})**"
        )
        stamps_html = "".join(
            f'<div style="flex:1;min-width:130px;background:#FFFFFF;border:1px solid #DDD4C8;'
            f'border-top:3px solid {"#2F6F4E" if leg.status == "DONE" else ("#8C6D4F" if leg.status == "ACTIVE" else "#C8BEB0")};'
            f'border-radius:6px;padding:8px 10px;">'
            f'<div style="font-size:10px;color:#6B6259;letter-spacing:.04em">{html_lib.escape(_LEG_BADGE.get(leg.status, leg.status))}</div>'
            f'<div style="font-weight:600;font-size:13px;color:#1D1A17;margin:2px 0">{html_lib.escape(leg.label)}</div>'
            f'<div style="font-size:11px;color:#6B6259">{html_lib.escape(leg.location)}</div>'
            f'<div style="font-size:13px;font-weight:600;margin-top:4px;color:'
            f'{"#A63A3A" if leg.variance_days > 0.5 else ("#2F6F4E" if leg.variance_days < -0.5 else "#1D1A17")}">'
            f'{leg.actual_or_est_days:.1f}d <span style="font-weight:400;font-size:11px;color:#6B6259">'
            f'({leg.variance_days:+.1f}d vs {leg.std_days:.1f}d std)</span></div></div>'
            for leg in chosen.journey_legs
        )
        st.markdown(f'<div style="display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 10px">{stamps_html}</div>', unsafe_allow_html=True)
        leg_rows = [
            {
                "Leg": leg.label,
                "Location": leg.location,
                "Status": _LEG_BADGE.get(leg.status, leg.status),
                "Actual / Est (d)": round(leg.actual_or_est_days, 1),
                "Std (d)": round(leg.std_days, 1),
                "Variance (d)": round(leg.variance_days, 1),
            }
            for leg in chosen.journey_legs
        ]
        st.dataframe(leg_rows, width="stretch", hide_index=True)

    dnd = chosen.risk.dnd
    st.markdown(
        f"**⏱️ Terminal Free-Time & Danish Holiday Clock** — "
        f"Calendar: `{dnd.calendar_mode}` · Free Days: `{dnd.free_days_used:.1f} / {dnd.free_days_total}` "
        f"(`{dnd.free_days_remaining:.1f}d` left) · Exposure: **`${dnd.total_exposure_usd:,.0f}`**"
    )
    if dnd.holidays_excluded:
        st.success(
            "🇩🇰 **DK Public Holidays Excluded from Demurrage Clock:** "
            + ", ".join(dnd.holidays_excluded)
        )
    elif chosen.input.pod_locode.upper().startswith("DK") and dnd.calendar_mode == "WORKING":
        st.caption(
            "🇩🇰 Danish working-day terminal calendar active (weekends & DK public holidays excluded; "
            "0 public holidays fall inside the current dwell window)."
        )

    left, right = st.columns([3, 2])
    with left:
        st.markdown("**14-Day ETA Slip vs ERP (days)**")
        slip_chart = {pt.date: pt.diff_vs_sys_days for pt in chosen.eta.slip_history}
        st.line_chart(slip_chart)
    with right:
        st.markdown(f"**Soft-Veto Risk Breakdown — Total `{chosen.risk.total_score}` ({chosen.risk.band})**")
        for drv in chosen.risk.drivers:
            veto_tag = f" (+{drv.veto_pts:.1f} veto)" if drv.veto_pts > 0 else ""
            st.write(f"- **{drv.label}**: `{drv.contribution_pts:.1f} pts`{veto_tag} — {drv.detail}")
        st.markdown("**Mitigation Playbooks**")
        for pb in chosen.risk.playbooks:
            st.info(pb)


def render_waves_and_carriers_tab(payload: ControlTowerPayload) -> None:
    """Render Tab 3: POD Arrival Wave Crunches, Daily Arrival Bar Summary & Carrier Scorecard."""
    st.subheader("🌊 Port Arrival Wave Bunching & Crunch Radar")
    waves = payload.arrival_waves
    crunches = [w for w in waves if w.is_crunch]
    extra_dd_total = sum(w.estimated_extra_dd_usd for w in crunches)

    if crunches:
        top = max(crunches, key=lambda w: (w.container_count, w.estimated_extra_dd_usd))
        st.warning(
            f"**{len(crunches)} Arrival Wave Crunch Window(s) Detected** — Peak surge at "
            f"**{top.pod_locode} ({top.pod_name})** on **{top.date}** "
            f"({top.container_count} containers / {top.vessel_count} vessels) · "
            f"Incremental D&D/drayage surge risk: **${extra_dd_total:,.0f}**."
        )
    else:
        st.success("No severe 48h POD arrival bunching crunches detected across current schedule.")

    left, right = st.columns([3, 2])
    with left:
        st.markdown("**POD Arrival Wave Schedule (48h Bunching Detection)**")
        wave_rows = [
            {
                "Date": w.date,
                "POD": w.pod_locode,
                "Port Name": w.pod_name,
                "Containers": w.container_count,
                "Vessels": w.vessel_count,
                "Severity": _CRUNCH_BADGE.get(w.crunch_severity, w.crunch_severity),
                "Surge D&D ($)": round(w.estimated_extra_dd_usd, 0),
                "Shipment Refs": ", ".join(w.container_refs[:5]) + ("…" if len(w.container_refs) > 5 else ""),
            }
            for w in waves
        ]
        st.dataframe(wave_rows, width="stretch", hide_index=True)

    with right:
        st.markdown("**Daily Fleet Container Arrivals (by Expected P50 Date)**")
        daily_totals: dict[str, int] = defaultdict(int)
        for w in waves:
            daily_totals[w.date] += w.container_count
        if daily_totals:
            chart_data = {d: daily_totals[d] for d in sorted(daily_totals)}
            st.bar_chart(chart_data)
        else:
            st.info("No scheduled arrival waves in current payload.")

    st.divider()
    st.subheader("🏆 Carrier Head-to-Head Scorecard (Grade A–D)")
    st.caption(
        "Combines historical ±2d schedule reliability with live fleet pace, silent-slip rate, and D&D burn."
    )
    score_rows = [
        {
            "Grade": _GRADE_BADGE.get(sc.grade, sc.grade),
            "SCAC": sc.carrier_scac,
            "Carrier": sc.carrier_name,
            "Active CTN": sc.active_containers,
            "Hist N": sc.completed_shipments,
            "OTR ±2d %": round(sc.reliability_pm2_pct, 1),
            "Avg Diff vs ERP (d)": round(sc.avg_diff_vs_sys_days, 2),
            "Silent Slip %": round(sc.silent_slip_rate_pct, 1),
            "Faster %": round(sc.faster_rate_pct, 1),
            "D&D Burn ($)": round(sc.total_dnd_usd, 0),
            "Avg Risk": round(sc.avg_risk_score, 1),
        }
        for sc in payload.carrier_scorecards
    ]
    st.dataframe(score_rows, width="stretch", hide_index=True)


def render_brief_and_doctor_tab(
    payload: ControlTowerPayload,
    brief_md: str,
    brief_html: str,
) -> None:
    """Render Tab 5: Live Morning Standup Brief Preview + Snowflake & Adapter Doctor."""
    st.subheader("📄 Morning Standup Executive Brief")
    b1, b2 = st.columns(2)
    with b1:
        st.download_button(
            "📋 Download Standup Brief (.md)",
            data=brief_md,
            file_name=f"exec_brief_{payload.scenario_name}.md",
            mime="text/markdown",
            width="stretch",
            key="tab_dl_brief_md",
        )
    with b2:
        st.download_button(
            "🖨️ Download Printable 1-Page Brief (.html)",
            data=brief_html,
            file_name=f"exec_brief_{payload.scenario_name}.html",
            mime="text/html",
            width="stretch",
            key="tab_dl_brief_html",
        )

    st.markdown(brief_md)
    with st.expander("📋 Copyable Raw Markdown (Paste to Teams / Slack)", expanded=False):
        st.code(brief_md, language="markdown")

    st.divider()
    st.subheader("📡 Adapter Freshness & Mode")
    health_rows = [
        {
            "Adapter": h.name,
            "Provider": h.provider,
            "Mode": h.mode,
            "OK": "✅" if h.ok else "⚠️",
            "Latency (ms)": h.latency_ms,
            "Data As Of": h.data_as_of.isoformat() if h.data_as_of else "offline/seeded",
            "Message": h.message,
            "Setup Hint": h.setup_hint or "",
        }
        for h in payload.adapters_health
    ]
    st.dataframe(health_rows, width="stretch", hide_index=True)

    settings = get_settings()
    tls_ok, tls_msg = configure_corporate_tls()
    sf_installed = (
        importlib.util.find_spec("snowflake") is not None
        and importlib.util.find_spec("snowflake.connector") is not None
    )
    st.subheader("🩺 Environment & TLS Doctor")
    st.write(f"- **OS TLS Truststore:** {'✅' if tls_ok else '⚠️'} {tls_msg}")
    st.write(f"- **HTTPS_PROXY:** `{os.getenv('HTTPS_PROXY') or '(direct)'}`")
    sf_status = "✅ installed" if sf_installed else 'ℹ️ optional (`pip install -e ".[snowflake]"`)'
    sf_cfg_txt = "yes" if settings.snowflake_configured() else "no"
    st.write(f"- **Snowflake Extra:** {sf_status} | Configured: `{sf_cfg_txt}`")


def render_lane_calibrator_tab(
    payload: ControlTowerPayload,
    override_rows: list[dict[str, Any]],
    validation_warnings: list[str],
) -> list[dict[str, Any]]:
    """Render Tab 4: Regime-Stratified Lane Matrix and validated Inline Std-LT Calibrator."""
    st.subheader("Regime-Stratified Lane Performance Matrix")
    lane_rows = [
        {
            "Lane": f"{m.pol_locode} → {m.pod_locode}", "Carrier": m.carrier_scac,
            "Regime": m.route_regime.value, "N": m.sample_size, "OTR ±2d %": m.otr_pm2_pct,
            "P50 (d)": m.p50_days, "P80 (d)": m.p80_days, "Std Op (d)": m.std_lt_op_days,
            "Bias (d)": m.std_lt_bias_days, "Quadrant": m.quadrant, "Rec Op (d)": m.recommended_op_days,
        }
        for m in payload.lanes
    ]
    st.dataframe(lane_rows, width="stretch", hide_index=True)

    st.subheader("Inline ERP Standard Lead-Time Calibrator")
    st.caption(
        "Edit `std_lt_op_days`, `std_lt_buf_days`, `pod_dwell_days`, or `inland_dray_days` below — "
        "applies immediately across Synthetic, CSV/Excel/Parquet, and Snowflake fleets."
    )
    if validation_warnings:
        st.warning("Some Std-LT override rows were skipped due to invalid values:\n- " + "\n- ".join(validation_warnings))
    edited = st.data_editor(
        override_rows,
        width="stretch",
        num_rows="fixed",
        disabled=["pol_locode", "pod_locode", "carrier_scac", "route_regime"],
        column_config={
            "pol_locode": st.column_config.TextColumn("POL"),
            "pod_locode": st.column_config.TextColumn("POD"),
            "carrier_scac": st.column_config.TextColumn("SCAC"),
            "route_regime": st.column_config.TextColumn("Regime"),
            "std_lt_op_days": st.column_config.NumberColumn("Std Op (d)", min_value=0.1, step=0.5, format="%.1f"),
            "std_lt_buf_days": st.column_config.NumberColumn("Std Buf (d)", min_value=0.0, step=0.5, format="%.1f"),
            "pod_dwell_days": st.column_config.NumberColumn("POD Dwell (d)", min_value=0.0, step=0.5, format="%.1f"),
            "inland_dray_days": st.column_config.NumberColumn("Inland Dray (d)", min_value=0.0, step=0.5, format="%.1f"),
        },
        key="std_lt_editor",
    )
    return list(edited) if isinstance(edited, list) else override_rows
