/* Slide-Over Inspector Drawer — 5-Clock Drift, Speedometer Arc, Watchlist & Notes */
(function (global) {
  "use strict";

  const WATCH_KEY = "ct_watchlist_v2";
  const NOTES_KEY = "ct_planner_notes_v2";

  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const shortDate = (iso) => (iso ? String(iso).slice(5, 10) : "—");
  const fmtDelta = (d) => (d == null || Number.isNaN(d) ? "—" : `${d > 0 ? "+" : ""}${d.toFixed(1)}d`);

  function themePal() {
    try {
      const cs = global.getComputedStyle && document.documentElement ? global.getComputedStyle(document.documentElement) : null;
      const g = (k, fb) => (cs && cs.getPropertyValue(k).trim()) || fb;
      return {
        emerald: g("--emerald", "#2d6a4f"), cyan: g("--cyan", "#4a6572"),
        amber: g("--amber", "#b07228"), crimson: g("--crimson", "#b44332"),
        ink: g("--text-primary", "#1d1a17"), muted: g("--text-muted", "#8e847a"),
        card: g("--bg-card", "#ffffff"), border: g("--border-strong", "#c8beb0"),
      };
    } catch (_) {
      return { emerald: "#2d6a4f", cyan: "#4a6572", amber: "#b07228", crimson: "#b44332", ink: "#1d1a17", muted: "#8e847a", card: "#ffffff", border: "#c8beb0" };
    }
  }
  const paceCol = (status, p) => (status === "FASTER" ? p.emerald : status === "SLOWER" ? p.amber : status === "LAGGING" || status === "SILENT_SLIP" ? p.crimson : p.cyan);

  function readStore(key, fallback) {
    try { const raw = global.localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; }
    catch (_) { return fallback; }
  }
  function writeStore(key, val) { try { global.localStorage.setItem(key, JSON.stringify(val)); } catch (_) {} }

  const getWatchedIds = () => readStore(WATCH_KEY, []);
  const isWatched = (id) => !!id && getWatchedIds().includes(String(id));
  function toggleWatch(id) {
    if (!id) return false;
    const key = String(id), list = getWatchedIds(), idx = list.indexOf(key);
    if (idx >= 0) { list.splice(idx, 1); writeStore(WATCH_KEY, list); return false; }
    list.push(key); writeStore(WATCH_KEY, list); return true;
  }
  const getNote = (id) => (id ? String(readStore(NOTES_KEY, {})[String(id)] || "") : "");
  function setNote(id, text) {
    if (!id) return;
    const map = readStore(NOTES_KEY, {}), clean = String(text || "").trim();
    if (clean) map[String(id)] = clean; else delete map[String(id)];
    writeStore(NOTES_KEY, map);
  }

  function renderSpeedometerSvg(actualSog, expectedSog) {
    const p = themePal();
    const act = Math.max(0, Math.min(24, Number(actualSog || 0)));
    const exp = Math.max(4, Math.min(24, Number(expectedSog || 17)));
    const delta = +(act - exp).toFixed(1);
    const isFast = delta >= 0.8, isSlow = delta <= -1.2, isCrit = delta <= -3.0;
    const col = isFast ? p.emerald : isCrit ? p.crimson : isSlow ? p.amber : p.cyan;
    const statusTxt = isFast ? `+${delta.toFixed(1)} kn FASTER` : isSlow ? `${delta.toFixed(1)} kn SLOWER` : `${delta >= 0 ? "+" : ""}${delta.toFixed(1)} kn ON PACE`;

    const cx = 110, cy = 76, R = 54;
    const toPt = (kn, r) => {
      const ang = Math.PI + (Math.max(0, Math.min(24, kn)) / 24) * Math.PI;
      return [cx + Math.cos(ang) * r, cy + Math.sin(ang) * r];
    };
    const arc = (k1, k2, r) => {
      const [x1, y1] = toPt(k1, r), [x2, y2] = toPt(k2, r);
      return `M ${x1.toFixed(1)} ${y1.toFixed(1)} A ${r} ${r} 0 ${Math.abs(k2 - k1) > 12 ? 1 : 0} 1 ${x2.toFixed(1)} ${y2.toFixed(1)}`;
    };
    const [nx, ny] = toPt(act, R - 12), [ex1, ey1] = toPt(exp, R - 9), [ex2, ey2] = toPt(exp, R + 7);
    const ticks = [0, 6, 12, 18, 24].map((k) => {
      const [x1, y1] = toPt(k, R - 4), [x2, y2] = toPt(k, R + 3), [lx, ly] = toPt(k, k === 12 ? R + 16 : R + 12);
      return `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${p.border}" stroke-width="1"/><text x="${lx.toFixed(1)}" y="${(ly + 3).toFixed(1)}" font-size="8" fill="var(--text-muted)" text-anchor="middle" class="mono">${k}</text>`;
    }).join("");

    return `<div style="display:flex;align-items:center;gap:10px">
      <svg viewBox="0 0 220 116" style="width:205px;height:108px;flex-shrink:0;display:block">
        <path d="${arc(0, 24, R)}" fill="none" stroke="${p.border}" stroke-opacity="0.55" stroke-width="8.5" stroke-linecap="round"/>
        ${act > 0.2 ? `<path d="${arc(0, act, R)}" fill="none" stroke="${col}" stroke-width="8.5" stroke-linecap="round"/>` : ""}
        ${ticks}
        <line x1="${ex1.toFixed(1)}" y1="${ey1.toFixed(1)}" x2="${ex2.toFixed(1)}" y2="${ey2.toFixed(1)}" stroke="${p.ink}" stroke-width="2" stroke-dasharray="2,2"><title>Expected Pace: ${exp.toFixed(1)} kn</title></line>
        <line x1="${cx}" y1="${cy}" x2="${nx.toFixed(1)}" y2="${ny.toFixed(1)}" stroke="${col}" stroke-width="2.4" stroke-linecap="round"/>
        <circle cx="${cx}" cy="${cy}" r="4.5" fill="${col}" stroke="${p.card}" stroke-width="1.2"/>
        <text x="${cx}" y="${cy + 20}" font-size="14.5" font-weight="800" fill="${col}" text-anchor="middle" class="mono">${act.toFixed(1)} kn</text>
        <text x="${cx}" y="${cy + 33}" font-size="8.5" fill="var(--text-muted)" text-anchor="middle" class="mono">EXP ${exp.toFixed(1)} kn</text>
      </svg>
      <div style="display:flex;flex-direction:column;gap:5px;flex:1">
        <span class="ct-badge mono" style="background:${col}1f;color:${col};border:1px solid ${col}55;justify-content:center;padding:3px 6px">${esc(statusTxt)}</span>
        <div class="ct-kv"><div class="ct-kv-k">Actual SOG</div><div class="ct-kv-v mono" style="color:${col}">${act.toFixed(1)} kn</div></div>
        <div class="ct-kv"><div class="ct-kv-k">Expected Pace</div><div class="ct-kv-v mono">${exp.toFixed(1)} kn</div></div>
      </div></div>`;
  }

  function renderFiveClockSvg(eta, compact) {
    const p = themePal();
    const W = compact ? 276 : 344, H = compact ? 34 : 58, padL = 14, padR = 14;
    const baseMs = Date.parse(eta.system_eta_target_utc || eta.system_eta_pod_utc);
    const toDays = (iso) => (iso && !Number.isNaN(baseMs) ? (Date.parse(iso) - baseMs) / 86400000 : null);
    const dStd = toDays(eta.std_lt_eta_target_utc || eta.std_lt_eta_pod_utc);
    const dCar = toDays(eta.carrier_eta_target_utc || eta.carrier_eta_pod_utc);
    const dAis = toDays(eta.ais_eta_target_utc || eta.ais_eta_pod_utc);
    const dP50 = toDays(eta.expected_p50_target_utc || eta.expected_p50_pod_utc) ?? eta.diff_exp_vs_sys_days ?? 0;
    const dP80 = toDays(eta.expected_p80_target_utc || eta.expected_p80_pod_utc) ?? dP50 + 2;
    const vals = [0, dStd, dCar, dAis, dP50, dP80].filter((v) => v != null && !Number.isNaN(v));
    const minD = Math.min(-4, ...vals) - 1, maxD = Math.max(6, ...vals) + 1;
    const sx = (v) => padL + ((v - minD) / Math.max(1, maxD - minD)) * (W - padL - padR);
    const y = compact ? 15 : 26, xSys = sx(0), xP50 = sx(dP50), xP80 = sx(dP80);
    const pCol = paceCol(eta.pace_status, p);

    let marks = `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="${p.border}" stroke-width="2" stroke-linecap="round"/>` +
      `<rect x="${Math.min(xP50, xP80)}" y="${y - 4}" width="${Math.max(4, Math.abs(xP80 - xP50))}" height="8" rx="3" fill="${pCol}" fill-opacity="0.28" stroke="${pCol}" stroke-width="1"><title>Expected P50..P80 (${fmtDelta(dP50)} .. ${fmtDelta(dP80)})</title></rect>`;
    if (dStd != null) marks += `<line x1="${sx(dStd)}" y1="${y - 7}" x2="${sx(dStd)}" y2="${y + 7}" stroke="${p.muted}" stroke-width="1.6"><title>Std LT: ${fmtDelta(dStd)}</title></line>`;
    marks += `<polygon points="${xSys},${y - 5} ${xSys + 5},${y} ${xSys},${y + 5} ${xSys - 5},${y}" fill="${p.ink}" stroke="${p.card}" stroke-width="1"><title>ERP System ETA (0.0d)</title></polygon>`;
    if (dCar != null) marks += `<circle cx="${sx(dCar)}" cy="${y}" r="3.8" fill="${p.cyan}" stroke="${p.card}" stroke-width="1"><title>Carrier ETA: ${fmtDelta(dCar)}</title></circle>`;
    if (dAis != null) {
      const xa = sx(dAis);
      marks += `<polygon points="${xa},${y - 5.5} ${xa + 4.8},${y + 4} ${xa - 4.8},${y + 4}" fill="${pCol}" stroke="${p.card}" stroke-width="0.9"><title>AIS Physics ETA: ${fmtDelta(dAis)}</title></polygon>`;
    }
    const legend = compact
      ? `<text x="${padL}" y="${H - 3}" font-size="8.5" fill="var(--text-muted)" class="mono">◇ERP ●Car ▲AIS [${fmtDelta(dP50)}]</text>`
      : `<text x="${padL}" y="11" font-size="8.5" fill="var(--text-muted)" class="mono">| Std LT   ◇ ERP   ● Carrier   ▲ AIS   ▬ [P50..P80]</text><text x="${xSys}" y="${H - 5}" font-size="8.5" fill="var(--text-secondary)" text-anchor="middle" class="mono">ERP</text><text x="${xP50}" y="${H - 5}" font-size="8.5" fill="${pCol}" text-anchor="middle" font-weight="700" class="mono">${fmtDelta(dP50)}</text>`;
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px;display:block">${marks}${legend}</svg>`;
  }

  function renderJourneyLegs(legs) {
    const items = Array.isArray(legs) ? legs : [];
    if (!items.length) return "";
    const done = items.filter((l) => l.status === "DONE").length;
    const rows = items.map((l) => {
      const st = l.status === "DONE" || l.status === "ACTIVE" ? l.status : "UPCOMING";
      const mark = st === "DONE" ? "✓" : st === "ACTIVE" ? "•" : "";
      const act = Number(l.actual_or_est_days || 0), std = Number(l.std_days || 0);
      const vr = l.variance_days != null ? Number(l.variance_days) : +(act - std).toFixed(1);
      const vCls = vr <= -0.4 ? "var-fast" : vr >= 1.5 ? "var-late" : vr >= 0.5 ? "var-warn" : "var-ok";
      const vTxt = Math.abs(vr) < 0.05 ? "0.0d" : `${vr > 0 ? "+" : ""}${vr.toFixed(1)}d`;
      return `<div class="ct-leg-row leg-${st}">
        <span class="ct-leg-dot leg-${st}" title="${st}">${mark}</span>
        <div class="ct-leg-info"><span class="ct-leg-lbl">${esc(l.label)}</span><span class="ct-leg-loc mono">${esc(l.location || l.leg_key || "")} · ${st}</span></div>
        <div class="ct-leg-metrics mono"><span class="ct-leg-days">${act.toFixed(1)}d / ${std.toFixed(1)}d</span><span class="ct-leg-var ${vCls}">${vTxt}</span></div>
      </div>`;
    }).join("");
    return `<div class="ct-section"><div class="ct-section-title"><span>Leg-by-Leg Journey Stamps</span><span class="mono">${done}/${items.length} legs</span></div><div class="ct-journey-list">${rows}</div></div>`;
  }

  function renderSlipCurveSvg(history) {
    const p = themePal(), pts = history || [];
    if (pts.length < 2) return '<div class="mono" style="color:var(--text-muted)">Insufficient 14d snapshot history.</div>';
    const W = 344, H = 92, padL = 28, padR = 10, padT = 10, padB = 18;
    const ys = pts.map((pt) => pt.diff_vs_sys_days || 0);
    const minY = Math.min(-3, ...ys) - 1, maxY = Math.max(4, ...ys) + 1;
    const sx = (i) => padL + (i / (pts.length - 1)) * (W - padL - padR);
    const sy = (v) => H - padB - ((v - minY) / Math.max(1, maxY - minY)) * (H - padT - padB);
    const y0 = sy(0), last = ys[ys.length - 1];
    const col = last <= -1 ? p.emerald : last > 4 ? p.crimson : last > 1 ? p.amber : p.cyan;
    const poly = pts.map((pt, i) => `${sx(i).toFixed(1)},${sy(pt.diff_vs_sys_days || 0).toFixed(1)}`).join(" ");
    const dots = pts.map((pt, i) => `<circle cx="${sx(i).toFixed(1)}" cy="${sy(pt.diff_vs_sys_days || 0).toFixed(1)}" r="2.3" fill="${col}"><title>${esc(pt.date)}: ${fmtDelta(pt.diff_vs_sys_days)}</title></circle>`).join("");
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px;background:var(--bg-input);border:1px solid var(--border-hud);border-radius:5px">
      <line x1="${padL}" y1="${y0}" x2="${W - padR}" y2="${y0}" stroke="${p.border}" stroke-dasharray="3,3"/>
      <text x="4" y="${y0 + 3}" font-size="8.5" fill="var(--text-muted)" class="mono">0d</text>
      <text x="4" y="${padT + 6}" font-size="8.5" fill="var(--text-muted)" class="mono">+${Math.round(maxY)}d</text>
      <text x="4" y="${H - padB}" font-size="8.5" fill="var(--text-muted)" class="mono">${Math.round(minY)}d</text>
      <polyline fill="none" stroke="${col}" stroke-width="2" points="${poly}"/>${dots}
      <text x="${padL}" y="${H - 4}" font-size="8" fill="var(--text-muted)" class="mono">${esc(pts[0].date.slice(5))}</text>
      <text x="${W - padR}" y="${H - 4}" font-size="8" fill="var(--text-muted)" text-anchor="end" class="mono">${esc(pts[pts.length - 1].date.slice(5))}</text>
    </svg>`;
  }

  function renderVesselInspector(v, containers, onOpenContainer) {
    const aboard = containers.filter((c) => (v.container_refs || []).includes(c.input.shipment_ref) || (c.vessel && c.vessel.imo === v.imo));
    const head = `<div><div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap"><strong style="font-size:13.5px">${esc(v.vessel_name)}</strong><span class="ct-badge badge-${esc(v.pace_status)}">${esc(v.pace_status)}</span></div><div class="mono" style="font-size:10.5px;color:var(--text-secondary)">IMO ${esc(v.imo)} · ${esc(v.carrier_scac)} · ${esc(v.pol_locode)} → ${esc(v.pod_locode)} (${esc(v.route_regime)})</div></div>`;
    const manifest = aboard.map((c) => {
      const cid = c.input.container_id || c.input.shipment_ref;
      return `<div class="ct-card pace-${esc(c.eta.pace_status)} ct-open-ctn" data-ref="${esc(c.input.shipment_ref)}" data-cid="${esc(c.input.container_id || "")}"><div class="ct-card-top"><span class="ct-card-id mono">${isWatched(cid) ? '<span class="ct-star-mark">★</span>' : ""}${esc(cid)}</span><span class="ct-badge badge-${esc(c.eta.pace_status)} mono">${fmtDelta(c.eta.diff_exp_vs_sys_days)}</span></div><div class="ct-card-meta"><span>${esc(c.input.equipment_type)} · Risk ${Math.round(c.risk.total_score)} (${esc(c.risk.band)})</span><span class="mono">D&D $${Math.round(c.risk.dnd.total_exposure_usd).toLocaleString()}</span></div></div>`;
    }).join("");
    const body = `${v._scenario_note ? `<div class="ct-section" style="border-color:var(--amber);color:var(--amber)">⚡ What-If Active: ${esc(v._scenario_note)}</div>` : ""}
      <div class="ct-section"><div class="ct-section-title"><span>Tactical Speedometer Pace Arc</span><span class="mono">${esc(v.telemetry_mode)}</span></div>${renderSpeedometerSvg(v.sog_kn, v.expected_sog_kn)}
        <div class="ct-grid-2" style="margin-top:8px"><div class="ct-kv"><div class="ct-kv-k">AIS Fix Age</div><div class="ct-kv-v mono">${(v.fix_age_hours || 0).toFixed(1)}h</div></div><div class="ct-kv"><div class="ct-kv-k">Worst Drift</div><div class="ct-kv-v mono">${fmtDelta(v.worst_diff_vs_sys_days)}</div></div></div>
      </div>
      <div class="ct-section"><div class="ct-section-title"><span>Vessel Manifest (${aboard.length} Containers)</span><span>Click to deep-dive</span></div><div style="display:flex;flex-direction:column;gap:6px">${manifest || '<div style="color:var(--text-muted)">No container records attached.</div>'}</div></div>`;
    return { head, body, bind: (el) => el.querySelectorAll(".ct-open-ctn").forEach((n) => n.addEventListener("click", () => onOpenContainer(n.dataset.ref, n.dataset.cid))) };
  }

  function renderContainerInspector(c, onBackVessel, onWatchChange) {
    const inp = c.input, eta = c.eta, r = c.risk, d = r.dnd, cid = inp.container_id || inp.shipment_ref;
    const pinned = isWatched(cid), savedNote = getNote(cid);
    const dndPct = Math.min(100, Math.round((d.free_days_used / Math.max(1, d.free_days_total)) * 100));
    const dndCol = d.free_days_remaining <= 1 ? "var(--crimson)" : d.free_days_remaining <= 2.5 ? "var(--amber)" : "var(--emerald)";
    const actSog = (c.vessel && c.vessel.sog_kn != null) ? c.vessel.sog_kn : (eta.actual_sog_kn ?? 16.5);
    const expSog = (c.vessel && c.vessel.expected_sog_kn != null) ? c.vessel.expected_sog_kn : (eta.expected_sog_kn ?? 17.0);

    const head = `<div style="flex:1;min-width:0"><div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap"><strong class="mono" style="font-size:13px">${esc(cid)}</strong><span class="ct-badge badge-${esc(eta.pace_status)}">${esc(eta.pace_status)} ${fmtDelta(eta.diff_exp_vs_sys_days)}</span><button class="ct-star-btn ${pinned ? "pinned" : ""}" id="ct-watch-toggle">${pinned ? "★ Pinned" : "☆ Watch"}</button></div><div class="mono" style="font-size:10.5px;color:var(--text-secondary);margin-top:3px">${esc(inp.pol_locode)} → ${esc(inp.pod_locode)} · ${esc(inp.carrier_scac)} · ${esc(inp.equipment_type)} · ${esc(eta.target_milestone === "DC_DELIVERY" ? "DC" : "POD")}${inp.vessel_imo ? ` <a href="#" id="ct-back-vessel" style="color:var(--cyan)">[${esc(inp.vessel_name || "Vessel")}]</a>` : ""}</div></div>`;
    const driversHtml = (r.drivers || []).map((dr) => `<div class="ct-risk-chip ${dr.veto_pts > 0 ? "veto" : ""} mono" title="${esc(dr.detail)}">${esc(dr.label)}: ${dr.base_pts.toFixed(1)}${dr.veto_pts > 0 ? ` + <strong>${dr.veto_pts.toFixed(1)} veto</strong>` : ""} = <strong>${dr.contribution_pts.toFixed(1)}</strong></div>`).join("");
    const playbooksHtml = (r.playbooks || []).map((p) => `<li style="margin-left:14px;margin-bottom:4px">${esc(p)}</li>`).join("");
    const dkHolidays = Array.isArray(d.holidays_excluded) ? d.holidays_excluded : [];
    const dkBadgeHtml = dkHolidays.length
      ? `<div class="ct-dk-holiday-badge mono"><span>🇩🇰</span><span>+${dkHolidays.length} DK holiday ${dkHolidays.length === 1 ? "day" : "days"} excluded: ${esc(dkHolidays.join(", "))}</span></div>`
      : "";
    const journeyHtml = renderJourneyLegs(c.journey_legs);

    const body = `${eta.silent_slip ? `<div class="ct-section" style="border-color:var(--crimson);color:var(--crimson)"><strong>⚡ SILENT SLIP DETECTED:</strong> ${esc(eta.silent_slip_reason || "AIS physics ETA diverges >2d behind carrier quote.")}</div>` : ""}
      <div class="ct-section"><div class="ct-section-title"><span>Planner Notes (Local Memory)</span><span class="mono">${esc(cid)}</span></div>
        <div class="ct-note-row"><input type="text" id="ct-note-input" class="ct-note-input" value="${esc(savedNote)}" placeholder="e.g. Customs broker notified, pre-pull booked..."/><button class="ct-btn primary" id="ct-note-save">Save</button></div>
        <div class="ct-note-saved mono" id="ct-note-status">${savedNote ? "✓ Saved locally" : ""}</div>
      </div>
      <div class="ct-section"><div class="ct-section-title"><span>Speedometer Pace Gauge</span><span class="mono">${esc((c.vessel && c.vessel.telemetry_mode) || "AIS_LIVE")}</span></div>${renderSpeedometerSvg(actSog, expSog)}</div>
      <div class="ct-section"><div class="ct-section-title"><span>5-Clock ETA Reconciliation</span><span class="mono">Anchor: ${esc(eta.anchor_type)}</span></div>${renderFiveClockSvg(eta, false)}
        <div class="ct-grid-2" style="margin-top:6px">
          <div class="ct-kv"><div class="ct-kv-k">ERP / Std LT</div><div class="ct-kv-v mono">${shortDate(eta.system_eta_target_utc)} / ${shortDate(eta.std_lt_eta_target_utc)}</div></div>
          <div class="ct-kv"><div class="ct-kv-k">Carrier / AIS</div><div class="ct-kv-v mono">${shortDate(eta.carrier_eta_target_utc)} / ${shortDate(eta.ais_eta_target_utc)}</div></div>
          <div class="ct-kv"><div class="ct-kv-k">Expected P50..P80</div><div class="ct-kv-v mono">${shortDate(eta.expected_p50_target_utc)}..${shortDate(eta.expected_p80_target_utc)}</div></div>
          <div class="ct-kv"><div class="ct-kv-k">Progress / Rem</div><div class="ct-kv-v mono">${Math.round(eta.progress_pct)}% · ${Math.round(eta.remaining_nm)}nm</div></div>
        </div>
      </div>
      ${journeyHtml}
      <div class="ct-section"><div class="ct-section-title"><span>14-Day ETA Slip Curve</span><span class="mono">vs. ERP</span></div>${renderSlipCurveSvg(eta.slip_history)}</div>
      <div class="ct-section"><div class="ct-section-title"><span>Explainable Soft-Veto Risk</span><span class="mono" style="color:${r.total_score >= 70 ? "var(--crimson)" : "var(--amber)"}">R=${r.total_score.toFixed(1)} (${esc(r.band)})</span></div><div class="ct-chip-list">${driversHtml || '<span style="color:var(--text-muted)">Low baseline risk</span>'}</div></div>
      <div class="ct-section"><div class="ct-section-title"><span>D&D Free-Time Countdown</span><span class="mono">$${Math.round(d.total_exposure_usd).toLocaleString()} ${esc(d.currency)}</span></div><div class="mono" style="font-size:10.5px;margin-bottom:4px">${d.free_days_remaining.toFixed(1)}d left of ${d.free_days_total}d (${esc(d.calendar_mode)}) · Burn $${Math.round(d.daily_burn_rate_usd)}/d</div><div class="ct-bar-track"><div class="ct-bar-fill" style="width:${dndPct}%;background:${dndCol}"></div></div>${dkBadgeHtml}</div>
      <div class="ct-section"><div class="ct-section-title"><span>Mitigation Playbook</span><span class="mono">Prio ${Math.round(r.priority_score)}</span></div><ul style="font-size:11px;color:var(--text-secondary)">${playbooksHtml || "<li>Monitor standard arrival window.</li>"}</ul></div>`;

    return {
      head, body,
      bind: (el) => {
        const back = el.querySelector("#ct-back-vessel");
        if (back && inp.vessel_imo) back.addEventListener("click", (e) => { e.preventDefault(); onBackVessel(inp.vessel_imo); });
        const star = el.querySelector("#ct-watch-toggle");
        if (star) star.addEventListener("click", () => { const on = toggleWatch(cid); star.classList.toggle("pinned", on); star.textContent = on ? "★ Pinned" : "☆ Watch"; if (onWatchChange) onWatchChange(); });
        const nIn = el.querySelector("#ct-note-input"), nBtn = el.querySelector("#ct-note-save"), nSt = el.querySelector("#ct-note-status");
        const save = () => { if (!nIn) return; setNote(cid, nIn.value); if (nSt) nSt.textContent = nIn.value.trim() ? "✓ Note saved locally" : "Note cleared"; if (onWatchChange) onWatchChange(); };
        if (nBtn) nBtn.addEventListener("click", save);
        if (nIn) { nIn.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); }); nIn.addEventListener("blur", save); }
      },
    };
  }

  function renderInfraInspector(type, item) {
    if (type === "chokepoint") {
      return {
        head: `<div><strong>${esc(item.name)}</strong><div class="mono" style="font-size:10.5px;color:var(--text-secondary)">Strategic Chokepoint · ${esc(item.status)}</div></div>`,
        body: `<div class="ct-section"><div class="ct-grid-2"><div class="ct-kv"><div class="ct-kv-k">Disruption</div><div class="ct-kv-v mono">${Math.round(item.disruption_score)}/100</div></div><div class="ct-kv"><div class="ct-kv-k">Transit Vol Δ</div><div class="ct-kv-v mono">${item.transit_change_pct > 0 ? "+" : ""}${item.transit_change_pct.toFixed(0)}%</div></div><div class="ct-kv"><div class="ct-kv-k">Avg Delay</div><div class="ct-kv-v mono">+${item.avg_delay_days.toFixed(1)}d</div></div><div class="ct-kv"><div class="ct-kv-k">Source</div><div class="ct-kv-v mono">${esc(item.source)}</div></div></div><p style="margin-top:8px;color:var(--text-secondary)">${esc(item.summary)}</p></div>`,
        bind: () => {},
      };
    }
    if (type === "storm") {
      return {
        head: `<div><strong>🌀 ${esc(item.name)}</strong><div class="mono" style="font-size:10.5px;color:var(--purple)">Maritime Cyclone / Weather Alert · ${esc(item.severity || "HIGH")}</div></div>`,
        body: `<div class="ct-section"><div class="ct-grid-2"><div class="ct-kv"><div class="ct-kv-k">Max Wind</div><div class="ct-kv-v mono">${Math.round(item.max_wind_kn || 0)} kt</div></div><div class="ct-kv"><div class="ct-kv-k">Max Wave</div><div class="ct-kv-v mono">${Number(item.max_wave_m || 0).toFixed(1)} m</div></div><div class="ct-kv"><div class="ct-kv-k">Radius</div><div class="ct-kv-v mono">${Math.round(item.radius_km || 0)} km</div></div><div class="ct-kv"><div class="ct-kv-k">Center</div><div class="ct-kv-v mono">${Number(item.lat).toFixed(1)}°, ${Number(item.lon).toFixed(1)}°</div></div></div>${item.summary ? `<p style="margin-top:8px;color:var(--text-secondary)">${esc(item.summary)}</p>` : ""}</div>`,
        bind: () => {},
      };
    }
    return {
      head: `<div><strong>${esc(item.locode)} — ${esc(item.name)}</strong><div class="mono" style="font-size:10.5px;color:var(--text-secondary)">Port Congestion · ${esc(item.trend)}</div></div>`,
      body: `<div class="ct-section"><div class="ct-grid-2"><div class="ct-kv"><div class="ct-kv-k">Anchorage Wait</div><div class="ct-kv-v mono">${item.anchorage_wait_days.toFixed(1)}d</div></div><div class="ct-kv"><div class="ct-kv-k">Vessels Waiting</div><div class="ct-kv-v mono">${item.vessels_waiting}</div></div><div class="ct-kv"><div class="ct-kv-k">POD Dwell P50</div><div class="ct-kv-v mono">${item.pod_dwell_days.toFixed(1)}d</div></div><div class="ct-kv"><div class="ct-kv-k">Congestion</div><div class="ct-kv-v mono">${Math.round(item.congestion_index)}/100</div></div></div></div>`,
      bind: () => {},
    };
  }

  global.CTInspector = {
    renderSpeedometerSvg, renderFiveClockSvg, renderJourneyLegs, renderVesselInspector, renderContainerInspector, renderInfraInspector,
    isWatched, toggleWatch, getWatchedIds, getNote, setNote,
  };
})(window);
