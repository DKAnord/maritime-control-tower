"""Morning Standup Executive Brief generators (Teams/Slack Markdown & Print-Ready HTML).

Produces concise, 1-page decision briefs from a `ControlTowerPayload` covering Fleet Pace
Balance, Top 5 Urgent Containers, Active Chokepoints & Arrival Wave Crunches, Head-to-Head
Carrier Scorecards, and ERP Standard Lead-Time Calibration Actions.
"""

from __future__ import annotations

from html import escape

from container_tracker.engine.arrival_waves import (
    compute_arrival_waves,
    compute_carrier_scorecards,
    resolve_carrier_name,
)
from container_tracker.models.analytics import (
    ArrivalWave,
    CalibrationRecommendation,
    CarrierScorecard,
    ControlTowerPayload,
    WhatIfShock,
)
from container_tracker.models.domain import ChokepointSignal, TrackedContainer


def _fmt_days(val: float) -> str:
    return f"{val:+.1f}d"


def _fmt_usd(val: float) -> str:
    return f"${val:,.0f}"


def _format_shock_summary(shock: WhatIfShock) -> str:
    parts: list[str] = []
    if shock.speed_delta_kn != 0.0:
        parts.append(f"Speed {shock.speed_delta_kn:+.1f} kn")
    if shock.pod_congestion_extra_days != 0.0:
        parts.append(f"POD Wait {shock.pod_congestion_extra_days:+.1f}d")
    if shock.free_time_delta_days != 0:
        parts.append(f"Free Time {shock.free_time_delta_days:+d}d")
    if shock.chokepoint_extra_days != 0.0:
        parts.append(f"Chokepoints {shock.chokepoint_extra_days:+.1f}d")
    return " | ".join(parts)


def _select_brief_slices(
    payload: ControlTowerPayload,
) -> tuple[
    list[TrackedContainer],
    list[ChokepointSignal],
    list[ArrivalWave],
    list[CarrierScorecard],
    list[CalibrationRecommendation],
]:
    urgent = sorted(
        payload.containers,
        key=lambda c: (-c.risk.priority_score, -c.risk.total_score, -c.eta.diff_exp_vs_sys_days),
    )[:5]
    chokes = sorted(
        [cp for cp in payload.chokepoints if cp.status != "NORMAL"],
        key=lambda cp: (-cp.disruption_score, -cp.avg_delay_days),
    )
    waves = payload.arrival_waves or compute_arrival_waves(payload.containers, payload.port_congestions)
    crunches = [w for w in waves if w.is_crunch] or [w for w in waves if w.crunch_severity == "ELEVATED"][:5]
    scorecards = payload.carrier_scorecards or compute_carrier_scorecards(payload.containers, payload.lanes)
    calibs = sorted(
        [cal for cal in payload.calibrations if cal.status not in {"CALIBRATED", "INSUFFICIENT_DATA"}],
        key=lambda cal: -(abs(cal.delta_op_days) + abs(cal.delta_buf_days)),
    )[:5]
    return urgent, chokes, crunches, scorecards, calibs


def build_exec_brief_markdown(payload: ControlTowerPayload) -> str:
    """Build a crisp 1-page morning standup Markdown brief ready for Teams/Slack."""
    k = payload.kpis
    ts = payload.generated_at_utc.strftime("%Y-%m-%d %H:%M UTC")
    shock_txt = _format_shock_summary(payload.active_shock)
    urgent, chokes, crunches, scorecards, calibs = _select_brief_slices(payload)

    lines: list[str] = [
        "# Container Control Tower — Morning Standup Brief",
        f"**As of:** {ts} | **Scenario:** `{payload.scenario_name}` | **Source:** `{payload.source_mode}`",
    ]
    if shock_txt:
        lines.append(f"**Active What-If Shock:** {shock_txt}")

    lines.extend([
        "",
        "## 1. Fleet Pace Balance",
        f"- **Fleet:** {k.total_containers} containers across {k.total_vessels} vessels "
        f"| **Avg Diff vs ERP:** {_fmt_days(k.avg_diff_vs_sys_days)} "
        f"| **D&D Exposure:** {_fmt_usd(k.total_dnd_exposure_usd)}",
        f"- **Pace Split:** Faster `{k.faster_count}` | On Pace `{k.on_pace_count}` "
        f"| Slower `{k.slower_count}` | Lagging `{k.lagging_count}` | Silent Slip `{k.silent_slip_count}`",
        f"- **Alerts:** Critical Risk `{k.critical_risk_count}` "
        f"| Congested Ports `{k.congested_ports_count}` | Active Chokepoints `{k.active_chokepoint_alerts}`",
        "",
        "## 2. Top 5 Urgent Containers",
    ])

    if urgent:
        lines.extend([
            "| Ref | Lane | Carrier | Pace | Diff vs ERP | Risk | D&D | Top Playbook |",
            "|---|---|---|---|---:|---:|---:|---|",
        ])
        for c in urgent:
            pb = c.risk.playbooks[0] if c.risk.playbooks else "Monitor AIS & carrier milestones"
            car = f"{resolve_carrier_name(c.input.carrier_scac)} ({c.input.carrier_scac})"
            lines.append(
                f"| `{c.input.shipment_ref}` | {c.input.pol_locode}→{c.input.pod_locode} | {car} "
                f"| {c.eta.pace_status.value} | {_fmt_days(c.eta.diff_exp_vs_sys_days)} "
                f"| {c.risk.total_score:.0f} ({c.risk.band}) | {_fmt_usd(c.risk.dnd.total_exposure_usd)} | {pb} |"
            )
    else:
        lines.append("- No active containers in scope.")

    lines.extend(["", "## 3. Active Chokepoints & Arrival Wave Crunches"])
    if chokes:
        for cp in chokes:
            lines.append(
                f"- **{cp.name} [{cp.status}]**: vol {cp.transit_change_pct:+.0f}%, "
                f"delay +{cp.avg_delay_days:.1f}d — {cp.summary}"
            )
    else:
        lines.append("- No elevated or critical maritime chokepoint disruptions.")

    if crunches:
        lines.extend([
            "",
            "| Date | POD | CTN / VSL | Severity | Surge D&D Risk | Refs |",
            "|---|---|---:|---|---:|---|",
        ])
        for w in crunches[:6]:
            refs = ", ".join(w.container_refs[:4]) + (
                f" +{len(w.container_refs) - 4}" if len(w.container_refs) > 4 else ""
            )
            lines.append(
                f"| {w.date} | {w.pod_name} ({w.pod_locode}) | {w.container_count} / {w.vessel_count} "
                f"| {w.crunch_severity} | {_fmt_usd(w.estimated_extra_dd_usd)} | {refs} |"
            )
    else:
        lines.append("- No 48h POD arrival bunching crunches detected.")

    lines.extend(["", "## 4. Carrier Scorecard"])
    if scorecards:
        lines.extend([
            "| Grade | Carrier | Active | Hist n | ±2d Rel | Avg Diff | Silent Slip | Faster | D&D Burn | Avg Risk |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for s in scorecards:
            lines.append(
                f"| **{s.grade}** | {s.carrier_name} ({s.carrier_scac}) | {s.active_containers} "
                f"| {s.completed_shipments} | {s.reliability_pm2_pct:.1f}% | {_fmt_days(s.avg_diff_vs_sys_days)} "
                f"| {s.silent_slip_rate_pct:.1f}% | {s.faster_rate_pct:.1f}% "
                f"| {_fmt_usd(s.total_dnd_usd)} | {s.avg_risk_score:.1f} |"
            )
    else:
        lines.append("- No carrier scorecard data available.")

    lines.extend(["", "## 5. Top ERP Std-LT Calibration Actions"])
    if calibs:
        for cal in calibs:
            rec_op = f"{cal.recommended_op_days:.1f}d" if cal.recommended_op_days is not None else "—"
            rec_buf = f"{cal.recommended_buf_days:.1f}d" if cal.recommended_buf_days is not None else "—"
            lines.append(
                f"- **{cal.pol_locode}→{cal.pod_locode} ({cal.carrier_scac} / {cal.route_regime.value}) "
                f"[{cal.status}]**: Op {cal.current_op_days:.1f}d→{rec_op}, "
                f"Buf {cal.current_buf_days:.1f}d→{rec_buf} — {cal.rationale}"
            )
    else:
        lines.append("- All evaluated lanes are calibrated within ERP standard lead-time guardrails.")

    return "\n".join(lines) + "\n"


_HTML_CSS = """
@page { size: A4; margin: 13mm; }
* { box-sizing: border-box; }
body { font-family: 'Helvetica Neue', 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1D1A17; background: #FAF8F5; margin: 0; padding: 24px 28px; font-size: 12px; line-height: 1.5; -webkit-font-smoothing: antialiased; }
.sheet { max-width: 1040px; margin: 0 auto; background: #FFFFFF; border: 1px solid #DDD4C8; padding: 26px 30px; box-shadow: 0 4px 18px rgba(29,26,23,0.06); }
.hdr { background: #F2EEE8; border-top: 3px solid #1D1A17; border-bottom: 1px solid #C8BEB0; padding: 16px 20px; margin-bottom: 18px; }
.eyebrow { font-size: 9.5px; text-transform: uppercase; letter-spacing: 0.12em; color: #6B6259; font-weight: 600; margin-bottom: 4px; }
.hdr h1 { margin: 0 0 6px 0; font-size: 20px; font-weight: 600; letter-spacing: -0.02em; color: #1D1A17; }
.meta { font-size: 11px; color: #6B6259; }
.meta strong { color: #1D1A17; font-weight: 600; }
.shock { margin-top: 8px; display: inline-block; background: #F8EFE2; color: #8C5518; border: 1px solid #E4CBA8; padding: 2px 9px; border-radius: 2px; font-size: 10.5px; font-weight: 600; letter-spacing: 0.02em; }
.kpis { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin-bottom: 20px; }
.kpi { border: 1px solid #DDD4C8; border-radius: 2px; padding: 10px 12px; background: #FAF8F5; }
.kpi .lbl { font-size: 9.5px; text-transform: uppercase; letter-spacing: 0.08em; color: #6B6259; font-weight: 600; }
.kpi .val { font-size: 16px; font-weight: 600; color: #1D1A17; margin-top: 4px; font-variant-numeric: tabular-nums; letter-spacing: -0.01em; }
.kpi .sub { font-size: 10px; color: #8E847A; margin-top: 2px; }
section { margin-bottom: 18px; page-break-inside: avoid; }
h2 { font-size: 11px; text-transform: uppercase; letter-spacing: 0.09em; color: #1D1A17; font-weight: 600; border-bottom: 1px solid #C8BEB0; padding-bottom: 5px; margin: 0 0 10px 0; }
table { width: 100%; border-collapse: collapse; font-size: 11px; background: #FFFFFF; }
th, td { border-bottom: 1px solid #DDD4C8; padding: 6px 8px; text-align: left; vertical-align: top; }
th { background: #F2EEE8; font-size: 10px; text-transform: uppercase; letter-spacing: 0.06em; font-weight: 600; color: #6B6259; border-top: 1px solid #C8BEB0; border-bottom: 1px solid #C8BEB0; }
tr:last-child td { border-bottom: 1px solid #C8BEB0; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.nowrap { white-space: nowrap; }
.b { display: inline-block; padding: 1px 7px; border-radius: 2px; font-weight: 600; font-size: 9.5px; letter-spacing: 0.05em; text-transform: uppercase; border: 1px solid transparent; }
.b-crit, .b-D, .b-CRUNCH { background: #F8EAE7; color: #B44332; border-color: #E5C1BA; }
.b-warn, .b-C, .b-ELEVATED { background: #F8EFE2; color: #9A5F1A; border-color: #E4CBA8; }
.b-B, .b-mod { background: #EEF2F4; color: #4A6572; border-color: #C8D5DC; }
.b-A, .b-ok { background: #EBF3EE; color: #2D6A4F; border-color: #C3DACB; }
ul { margin: 4px 0 10px 16px; padding: 0; }
li { margin-bottom: 4px; color: #1D1A17; }
@media print {
  body { background: #FFFFFF; padding: 0; font-size: 10.5px; }
  .sheet { border: none; box-shadow: none; padding: 0; max-width: none; }
  .hdr, .kpi, th, .b, .shock { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}
""".strip()


def _badge(text: str, cls: str) -> str:
    return f'<span class="b {cls}">{escape(text)}</span>'


def build_exec_brief_html(payload: ControlTowerPayload) -> str:
    """Build a standalone, zero-CDN, print/PDF-ready HTML morning standup executive brief."""
    k = payload.kpis
    ts = payload.generated_at_utc.strftime("%Y-%m-%d %H:%M UTC")
    shock_txt = _format_shock_summary(payload.active_shock)
    urgent, chokes, crunches, scorecards, calibs = _select_brief_slices(payload)
    shock_html = f'<div class="shock">Active What-If Shock: {escape(shock_txt)}</div>' if shock_txt else ""

    urgent_rows = "".join(
        f'<tr><td class="nowrap"><strong>{escape(c.input.shipment_ref)}</strong></td>'
        f'<td class="nowrap">{escape(c.input.pol_locode)}→{escape(c.input.pod_locode)}</td>'
        f"<td>{escape(resolve_carrier_name(c.input.carrier_scac))} ({escape(c.input.carrier_scac)})</td>"
        f"<td>{_badge(c.eta.pace_status.value, 'b-crit' if c.eta.pace_status.value in {'SILENT_SLIP', 'LAGGING'} else 'b-warn' if c.eta.pace_status.value == 'SLOWER' else 'b-ok')}</td>"
        f'<td class="num">{escape(_fmt_days(c.eta.diff_exp_vs_sys_days))}</td>'
        f'<td class="num">{c.risk.total_score:.0f} {_badge(c.risk.band, "b-crit" if c.risk.band == "CRITICAL" else "b-warn" if c.risk.band == "HIGH" else "b-mod")}</td>'
        f'<td class="num">{escape(_fmt_usd(c.risk.dnd.total_exposure_usd))}</td>'
        f"<td>{escape(c.risk.playbooks[0] if c.risk.playbooks else 'Monitor AIS & carrier milestones')}</td></tr>"
        for c in urgent
    ) or '<tr><td colspan="8">No active containers in scope.</td></tr>'

    choke_items = "".join(
        f"<li>{_badge(cp.status, 'b-crit' if cp.status == 'CRITICAL' else 'b-warn')} "
        f"<strong>{escape(cp.name)}</strong>: vol {cp.transit_change_pct:+.0f}%, "
        f"delay +{cp.avg_delay_days:.1f}d — {escape(cp.summary)}</li>"
        for cp in chokes
    ) or "<li>No elevated or critical chokepoint disruptions.</li>"

    wave_rows = "".join(
        f'<tr><td class="nowrap">{escape(w.date)}</td><td>{escape(w.pod_name)} ({escape(w.pod_locode)})</td>'
        f'<td class="num">{w.container_count} / {w.vessel_count}</td>'
        f"<td>{_badge(w.crunch_severity, 'b-' + w.crunch_severity)}</td>"
        f'<td class="num">{escape(_fmt_usd(w.estimated_extra_dd_usd))}</td>'
        f"<td>{escape(', '.join(w.container_refs[:5]))}</td></tr>"
        for w in crunches[:6]
    ) or '<tr><td colspan="6">No 48h POD arrival bunching crunches detected.</td></tr>'

    carrier_rows = "".join(
        f"<tr><td>{_badge(s.grade, 'b-' + s.grade)}</td>"
        f"<td><strong>{escape(s.carrier_name)}</strong> ({escape(s.carrier_scac)})</td>"
        f'<td class="num">{s.active_containers}</td><td class="num">{s.completed_shipments}</td>'
        f'<td class="num">{s.reliability_pm2_pct:.1f}%</td>'
        f'<td class="num">{escape(_fmt_days(s.avg_diff_vs_sys_days))}</td>'
        f'<td class="num">{s.silent_slip_rate_pct:.1f}%</td><td class="num">{s.faster_rate_pct:.1f}%</td>'
        f'<td class="num">{escape(_fmt_usd(s.total_dnd_usd))}</td><td class="num">{s.avg_risk_score:.1f}</td></tr>'
        for s in scorecards
    ) or '<tr><td colspan="10">No carrier scorecard data available.</td></tr>'

    calib_items = "".join(
        f"<li>{_badge(cal.status, 'b-warn')} <strong>{escape(cal.pol_locode)}→{escape(cal.pod_locode)} "
        f"({escape(cal.carrier_scac)} / {escape(cal.route_regime.value)})</strong>: "
        f"Op {cal.current_op_days:.1f}d→{f'{cal.recommended_op_days:.1f}d' if cal.recommended_op_days is not None else '—'}, "
        f"Buf {cal.current_buf_days:.1f}d→{f'{cal.recommended_buf_days:.1f}d' if cal.recommended_buf_days is not None else '—'} "
        f"— {escape(cal.rationale)}</li>"
        for cal in calibs
    ) or "<li>All evaluated lanes are calibrated within ERP standard lead-time guardrails.</li>"

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Container Control Tower — Morning Standup Brief</title><style>{_HTML_CSS}</style></head>
<body>
<main class="sheet">
<div class="hdr">
  <div class="eyebrow">Ocean Freight Control Tower &middot; Executive Briefing</div>
  <h1>Morning Standup Brief</h1>
  <div class="meta">As of {escape(ts)} &bull; Scenario: <strong>{escape(payload.scenario_name)}</strong> &bull; Source: {escape(payload.source_mode)}</div>
  {shock_html}
</div>
<div class="kpis">
  <div class="kpi"><div class="lbl">Active Fleet</div><div class="val">{k.total_containers} CTN</div><div class="sub">{k.total_vessels} Vessels</div></div>
  <div class="kpi"><div class="lbl">Pace Split</div><div class="val">{k.faster_count}F / {k.on_pace_count}O</div><div class="sub">{k.slower_count}S / {k.lagging_count}L / {k.silent_slip_count} Slip</div></div>
  <div class="kpi"><div class="lbl">Avg Diff vs ERP</div><div class="val">{escape(_fmt_days(k.avg_diff_vs_sys_days))}</div><div class="sub">Expected P50 vs Sys</div></div>
  <div class="kpi"><div class="lbl">D&amp;D Exposure</div><div class="val">{escape(_fmt_usd(k.total_dnd_exposure_usd))}</div><div class="sub">Projected Fleet Burn</div></div>
  <div class="kpi"><div class="lbl">Critical Risk</div><div class="val">{k.critical_risk_count}</div><div class="sub">{k.silent_slip_count} Silent Slips</div></div>
  <div class="kpi"><div class="lbl">Disruptions</div><div class="val">{k.active_chokepoint_alerts} CP</div><div class="sub">{k.congested_ports_count} Congested Ports</div></div>
</div>
<section>
  <h2>Top 5 Urgent Containers</h2>
  <table><thead><tr><th>Ref</th><th>Lane</th><th>Carrier</th><th>Pace</th><th class="num">Diff vs ERP</th><th class="num">Risk</th><th class="num">D&amp;D</th><th>Top Playbook</th></tr></thead>
  <tbody>{urgent_rows}</tbody></table>
</section>
<section>
  <h2>Active Chokepoints &amp; Arrival Wave Crunches</h2>
  <ul>{choke_items}</ul>
  <table><thead><tr><th>Date</th><th>POD</th><th class="num">CTN / VSL</th><th>Severity</th><th class="num">Surge D&amp;D</th><th>Containers</th></tr></thead>
  <tbody>{wave_rows}</tbody></table>
</section>
<section>
  <h2>Head-to-Head Carrier Scorecard</h2>
  <table><thead><tr><th>Grade</th><th>Carrier</th><th class="num">Active</th><th class="num">Hist n</th><th class="num">&plusmn;2d Rel</th><th class="num">Avg Diff</th><th class="num">Silent Slip</th><th class="num">Faster</th><th class="num">D&amp;D Burn</th><th class="num">Avg Risk</th></tr></thead>
  <tbody>{carrier_rows}</tbody></table>
</section>
<section>
  <h2>Top ERP Std-LT Calibration Actions</h2>
  <ul>{calib_items}</ul>
</section>
</main>
</body></html>
"""
