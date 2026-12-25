/* Bottom Collapsible Analytics Dock — 5 Interactive Tabs + Fallback Aggregators */
(function (global) {
  "use strict";

  const CARRIER_NAMES = {
    MAEU: "Maersk", MSCU: "MSC", CMDU: "CMA CGM", HLCU: "Hapag-Lloyd", HLAG: "Hapag-Lloyd",
    ONEY: "ONE", EGLV: "Evergreen", COSU: "COSCO", ZIMU: "ZIM", OOLU: "OOCL", OOCL: "OOCL", YMLU: "Yang Ming", HDMU: "HMM",
  };
  const GRADE_ORDER = { A: 0, B: 1, C: 2, D: 3 };
  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  function themePal() {
    try {
      const cs = global.getComputedStyle && typeof document !== "undefined" && document.documentElement ? global.getComputedStyle(document.documentElement) : null;
      const g = (k, fb) => (cs && cs.getPropertyValue(k).trim()) || fb;
      return { emerald: g("--emerald", "#2d6a4f"), cyan: g("--cyan", "#4a6572"), amber: g("--amber", "#b07228"), crimson: g("--crimson", "#b44332"), ink: g("--text-primary", "#1d1a17"), card: g("--bg-card", "#ffffff"), muted: g("--text-muted", "#8e847a") };
    } catch (_) {
      return { emerald: "#2d6a4f", cyan: "#4a6572", amber: "#b07228", crimson: "#b44332", ink: "#1d1a17", card: "#ffffff", muted: "#8e847a" };
    }
  }
  const quadColor = (q, p) => (q === "CALIBRATED" ? p.emerald : q === "CONSISTENTLY_SLOW" ? p.amber : q === "VOLATILE" ? p.cyan : q === "BROKEN_LANE" ? p.crimson : p.muted);

  function localDateIso(ms, tz) {
    if (tz && tz !== "UTC") {
      try {
        const parts = new Intl.DateTimeFormat("en-US", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(ms));
        const m = {};
        for (const p of parts) m[p.type] = p.value;
        if (m.year && m.month && m.day) return `${m.year}-${m.month}-${m.day}`;
      } catch (_) {}
    }
    return new Date(ms).toISOString().slice(0, 10);
  }

  function max48hWindow(podTs, dayTs) {
    const winMs = 172800000;
    let best = dayTs.length, right = 0, dPtr = 0;
    for (let left = 0; left < podTs.length; left++) {
      const s = podTs[left], e = s + winMs;
      if (left > 0 && s === podTs[left - 1]) continue;
      if (s > dayTs[dayTs.length - 1]) break;
      while (dPtr < dayTs.length && dayTs[dPtr] < s) dPtr++;
      if (dPtr >= dayTs.length) break;
      if (dayTs[dPtr] > e) continue;
      while (right < podTs.length && podTs[right] <= e) right++;
      if (right - left > best) best = right - left;
    }
    return best;
  }

  function computeArrivalWavesClient(data, forceRecompute) {
    if (!forceRecompute && data && Array.isArray(data.arrival_waves) && data.arrival_waves.length) return data.arrival_waves;
    const portsByCode = {}, podNames = Object.assign({}, (data && data._pod_names) || {});
    ((data && data.port_congestions) || []).forEach((p) => { portsByCode[p.locode] = p; if (p.name) podNames[p.locode] = p.name; });
    const buckets = {}, podAllTs = {};
    for (const c of (data && data.containers) || []) {
      const iso = (c.eta && (c.eta.expected_p50_pod_utc || c.eta.expected_p50_target_utc || c.eta.system_eta_pod_utc)) || "";
      const ms = iso ? Date.parse(iso) : NaN;
      if (!Number.isFinite(ms)) continue;
      const pod = String((c.input && c.input.pod_locode) || "UNK").trim().toUpperCase();
      const day = localDateIso(ms, c.input && c.input.pod_timezone), key = `${pod}|${day}`;
      (podAllTs[pod] = podAllTs[pod] || []).push(ms);
      if (!buckets[key]) buckets[key] = { pod_locode: pod, pod_name: podNames[pod] || pod, date: day, items: [], dayTs: [], refs: [], vessels: new Set() };
      buckets[key].items.push(c);
      buckets[key].dayTs.push(ms);
      buckets[key].refs.push(c.input.shipment_ref);
      buckets[key].vessels.add(String(c.input.vessel_imo || c.input.vessel_name || c.input.shipment_ref).trim().toUpperCase());
    }
    Object.values(podAllTs).forEach((arr) => arr.sort((a, b) => a - b));
    return Object.values(buckets).map((b) => {
      b.dayTs.sort((x, y) => x - y);
      const win48 = max48hWindow(podAllTs[b.pod_locode] || b.dayTs, b.dayTs);
      const cong = portsByCode[b.pod_locode];
      const isCrunch = win48 >= 3;
      const severity = isCrunch ? "CRUNCH" : (win48 === 2 || (cong && (cong.congestion_index >= 55 || cong.anchorage_wait_days >= 2.0))) ? "ELEVATED" : "NORMAL";
      let extraDd = 0;
      if (severity !== "NORMAL") {
        const congIdx = cong && cong.congestion_index != null ? cong.congestion_index : 25;
        const anchWait = cong && cong.anchorage_wait_days != null ? cong.anchorage_wait_days : 0.5;
        const bunchDays = Math.max(0, (win48 - 1) * 0.55);
        const congMult = 1 + (congIdx / 100) * 0.6 + Math.max(0, anchWait - 1) * 0.15;
        for (const c of b.items) {
          const burn = (c.risk && c.risk.dnd && c.risk.dnd.daily_burn_rate_usd > 0) ? c.risk.dnd.daily_burn_rate_usd : 175;
          extraDd += severity === "CRUNCH" ? (bunchDays * congMult * burn + 125) : (0.5 * bunchDays * congMult * burn);
        }
      }
      return {
        pod_locode: b.pod_locode, pod_name: b.pod_name, date: b.date,
        container_count: b.refs.length, vessel_count: b.vessels.size,
        is_crunch: isCrunch, crunch_severity: severity,
        estimated_extra_dd_usd: +extraDd.toFixed(2),
        container_refs: b.refs.slice().sort(),
      };
    }).sort((a, b) => a.date.localeCompare(b.date) || b.container_count - a.container_count || a.pod_locode.localeCompare(b.pod_locode));
  }

  function computeCarrierScorecardsClient(data, forceRecompute) {
    if (!forceRecompute && data && Array.isArray(data.carrier_scorecards) && data.carrier_scorecards.length) return data.carrier_scorecards;
    const byScac = {}, lanesByScac = {};
    for (const c of (data && data.containers) || []) {
      const scac = String(c.input.carrier_scac || "UNKN").trim().toUpperCase();
      if (scac) (byScac[scac] = byScac[scac] || []).push(c);
    }
    for (const l of (data && data.lanes) || []) {
      const scac = String(l.carrier_scac || "UNKN").trim().toUpperCase();
      if (scac) (lanesByScac[scac] = lanesByScac[scac] || []).push(l);
    }
    const allScacs = Array.from(new Set([...Object.keys(byScac), ...Object.keys(lanesByScac)])).sort();
    return allScacs.map((scac) => {
      const list = byScac[scac] || [], cLanes = lanesByScac[scac] || [];
      const activeN = list.length, compN = cLanes.reduce((s, l) => s + (l.sample_size || 0), 0);
      const rel = activeN > 0
        ? (list.filter((c) => Math.abs(c.eta.diff_exp_vs_sys_days || 0) <= 2.0).length / activeN) * 100
        : (compN > 0 ? cLanes.reduce((s, l) => s + (l.otr_pm2_pct || 0) * (l.sample_size || 0), 0) / compN : 0);
      const avgDiff = activeN > 0
        ? list.reduce((s, c) => s + Number(c.eta.diff_exp_vs_sys_days || 0), 0) / activeN
        : (compN > 0 ? cLanes.reduce((s, l) => s + (l.std_lt_bias_days || 0) * (l.sample_size || 0), 0) / compN : 0);
      const slipPct = activeN > 0 ? (list.filter((c) => c.eta.silent_slip || c.eta.pace_status === "SILENT_SLIP").length / activeN) * 100 : 0;
      const fastPct = activeN > 0 ? (list.filter((c) => c.eta.pace_status === "FASTER").length / activeN) * 100 : 0;
      const dnd = list.reduce((s, c) => s + ((c.risk && c.risk.dnd && c.risk.dnd.total_exposure_usd) || 0), 0);
      const avgRisk = activeN > 0 ? list.reduce((s, c) => s + ((c.risk && c.risk.total_score) || 0), 0) / activeN : 0;
      const relR = +rel.toFixed(1), avgDiffR = +avgDiff.toFixed(2), slipR = +slipPct.toFixed(1), avgRiskR = +avgRisk.toFixed(1);
      const paceScore = Math.max(0, Math.min(100, 100 - Math.max(0, avgDiffR) * 12));
      const comp = 0.5 * relR + 0.2 * paceScore + 0.15 * Math.max(0, 100 - slipR * 2) + 0.15 * Math.max(0, 100 - avgRiskR);
      const grade = comp >= 78 && slipR <= 15 ? "A" : comp >= 62 ? "B" : comp >= 45 ? "C" : "D";
      return {
        carrier_scac: scac, carrier_name: CARRIER_NAMES[scac] || scac,
        active_containers: activeN, completed_shipments: compN,
        reliability_pm2_pct: relR, avg_diff_vs_sys_days: avgDiffR,
        silent_slip_rate_pct: slipR, faster_rate_pct: +fastPct.toFixed(1),
        total_dnd_usd: +dnd.toFixed(2), avg_risk_score: avgRiskR, grade,
      };
    }).sort((a, b) => (GRADE_ORDER[a.grade] - GRADE_ORDER[b.grade]) || (b.reliability_pm2_pct - a.reliability_pm2_pct) || (a.avg_diff_vs_sys_days - b.avg_diff_vs_sys_days) || a.carrier_scac.localeCompare(b.carrier_scac));
  }

  function renderLaneMatrixTab(data) {
    const p = themePal(), lanes = (data.lanes || []).slice(0, 16);
    if (!lanes.length) return '<div class="mono" style="color:var(--text-muted)">No historical lane metrics available (upload historical completed rows or switch to Demo Fleet).</div>';
    const W = 430, H = 195, padL = 42, padR = 16, padT = 18, padB = 26, minX = -4, maxX = 12, minY = 1.0, maxY = 1.65;
    const sx = (v) => padL + ((Math.max(minX, Math.min(maxX, v)) - minX) / (maxX - minX)) * (W - padL - padR);
    const sy = (v) => H - padB - ((Math.max(minY, Math.min(maxY, v)) - minY) / (maxY - minY)) * (H - padT - padB);
    const placedBoxes = [
      { x1: padL, y1: padT, x2: padL + 58, y2: padT + 14 },
      { x1: W - padR - 72, y1: padT, x2: W - padR, y2: padT + 14 },
      { x1: padL, y1: H - padB - 16, x2: padL + 68, y2: H - padB },
      { x1: W - padR - 98, y1: H - padB - 16, x2: W - padR, y2: H - padB },
    ];
    const CANDS = [[7, 3, "start"], [7, -6, "start"], [7, 12, "start"], [-7, 3, "end"], [-7, -6, "end"], [-7, 12, "end"], [7, -15, "start"], [7, 21, "start"], [-7, -15, "end"], [-7, 21, "end"]];
    const dots = lanes.map((l) => {
      const cxNum = sx(l.std_lt_bias_days || 0), cyNum = sy(l.tail_ratio || 1.1);
      const cx = cxNum.toFixed(1), cy = cyNum.toFixed(1), col = quadColor(l.quadrant, p);
      const r = Math.max(4.5, Math.min(9, Math.sqrt(l.sample_size || 5) * 1.6)).toFixed(1);
      const shortLbl = `${l.pol_locode.slice(2)}-${l.pod_locode.slice(2)}`;
      const lw = shortLbl.length * 5.2 + 3, lh = 10;
      let best = { lx: cxNum + 7, ly: cyNum + 3, anchor: "start", box: null, ov: Infinity };
      for (const [ox, oy, anchor] of CANDS) {
        const lx = cxNum + ox, ly = cyNum + oy;
        const x1 = anchor === "start" ? lx : lx - lw, x2 = x1 + lw, y1 = ly - lh + 2, y2 = ly + 2;
        if (x1 < padL + 1 || x2 > W - padR + 4 || y1 < padT + 1 || y2 > H - padB - 1) continue;
        let ov = 0;
        for (const b of placedBoxes) ov += Math.max(0, Math.min(x2 + 2, b.x2) - Math.max(x1 - 2, b.x1)) * Math.max(0, Math.min(y2 + 1, b.y2) - Math.max(y1 - 1, b.y1));
        if (ov < best.ov) { best = { lx, ly, anchor, box: { x1, y1, x2, y2 }, ov }; if (ov === 0) break; }
      }
      if (best.box) placedBoxes.push(best.box);
      const lbl = `${l.pol_locode}->${l.pod_locode} (${l.carrier_scac} ${l.route_regime}) | n=${l.sample_size} | Bias ${l.std_lt_bias_days >= 0 ? "+" : ""}${l.std_lt_bias_days.toFixed(1)}d | Tail ${l.tail_ratio.toFixed(2)} | ${l.quadrant}`;
      return `<g><circle cx="${cx}" cy="${cy}" r="${r}" fill="${col}" fill-opacity="0.86" stroke="${p.card}" stroke-width="1"><title>${esc(lbl)}</title></circle><text x="${best.lx.toFixed(1)}" y="${best.ly.toFixed(1)}" text-anchor="${best.anchor}" font-size="8.5" fill="var(--text-secondary)" class="mono">${esc(shortLbl)}</text></g>`;
    }).join("");

    const topLanes = lanes.slice(0, 7);
    const maxDays = Math.max(45, ...topLanes.map((l) => Math.max(l.p90_days || 0, (l.std_lt_op_days || 0) + (l.std_lt_buf_days || 0))));
    const dW = 460, rowH = 24, dH = 26 + topLanes.length * rowH;
    const dx = (d) => 138 + (Math.max(0, d) / maxDays) * (dW - 196);
    const bars = topLanes.map((l, idx) => {
      const y = 20 + idx * rowH, col = quadColor(l.quadrant, p);
      const x10 = dx(l.p10_days), x50 = dx(l.p50_days), x90 = dx(l.p90_days), xStd = dx(l.std_lt_op_days);
      return `<text x="6" y="${y + 3}" font-size="9.5" fill="var(--text-primary)" class="mono">${esc(l.pol_locode)}->${esc(l.pod_locode)} ${esc(l.carrier_scac)}</text><line x1="${x10}" y1="${y}" x2="${x90}" y2="${y}" stroke="${col}" stroke-width="2.6" stroke-linecap="round"/><circle cx="${x10}" cy="${y}" r="3" fill="${col}"/><circle cx="${x50}" cy="${y}" r="4.5" fill="${col}" stroke="${p.card}" stroke-width="1"><title>P50: ${l.p50_days.toFixed(1)}d | P90: ${l.p90_days.toFixed(1)}d | Std: ${l.std_lt_op_days.toFixed(1)}d</title></circle><circle cx="${x90}" cy="${y}" r="3" fill="${col}"/><polygon points="${xStd},${y - 4.5} ${xStd + 4.5},${y} ${xStd},${y + 4.5} ${xStd - 4.5},${y}" fill="${p.ink}" stroke="${p.card}" stroke-width="0.9"/><text x="${dW - 4}" y="${y + 3}" font-size="8.5" fill="var(--text-muted)" text-anchor="end" class="mono">${l.p50_days.toFixed(0)}d/${l.p90_days.toFixed(0)}d</text>`;
    }).join("");

    return `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:12px;align-items:start">
      <div><div class="ct-section-title"><span>4-Quadrant Lane Matrix (Bias vs. Volatility)</span><span class="mono">${lanes.length} lanes</span></div>
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:460px;height:195px;background:var(--bg-card);border:1px solid var(--border-hud);border-radius:6px">
          <line x1="${sx(2.0)}" y1="${padT}" x2="${sx(2.0)}" y2="${H - padB}" stroke="var(--border-strong)" stroke-dasharray="3,3"/><line x1="${padL}" y1="${sy(1.22)}" x2="${W - padR}" y2="${sy(1.22)}" stroke="var(--border-strong)" stroke-dasharray="3,3"/>
          <text x="${padL + 4}" y="${padT + 10}" font-size="8.5" fill="${p.cyan}" font-weight="700">VOLATILE</text><text x="${W - padR - 64}" y="${padT + 10}" font-size="8.5" fill="${p.crimson}" font-weight="700">BROKEN LANE</text>
          <text x="${padL + 4}" y="${H - padB - 5}" font-size="8.5" fill="${p.emerald}" font-weight="700">CALIBRATED</text><text x="${W - padR - 92}" y="${H - padB - 5}" font-size="8.5" fill="${p.amber}" font-weight="700">CONSISTENTLY SLOW</text>
          <text x="${W / 2}" y="${H - 6}" font-size="9" fill="var(--text-muted)" text-anchor="middle">Std-LT Bias (Observed P50 - ERP Std LT, days)</text>
          <text x="11" y="${H / 2}" font-size="9" fill="var(--text-muted)" text-anchor="middle" transform="rotate(-90 11 ${H / 2})">Tail Ratio (P90/P50)</text>${dots}
        </svg></div>
      <div><div class="ct-section-title"><span>Carrier P10–P50–P90 Dumbbell vs. ERP Std LT</span><span class="mono">days</span></div>
        <svg viewBox="0 0 ${dW} ${dH}" style="width:100%;max-width:490px;height:195px;background:var(--bg-card);border:1px solid var(--border-hud);border-radius:6px"><text x="138" y="10" font-size="8.5" fill="var(--text-muted)">P10 — ● P50 — P90 Transit Range   ◇ ERP Std LT</text>${bars}</svg></div>
    </div>`;
  }

  function renderCalibrationTab(data, overrides) {
    const rows = (data.calibrations || []).map((c, idx) => {
      const key = `${c.pol_locode}|${c.pod_locode}|${c.carrier_scac}|${c.route_regime}`, ov = overrides[key] || {};
      const opVal = ov.op != null ? ov.op : c.current_op_days, bufVal = ov.buf != null ? ov.buf : c.current_buf_days;
      const simBias = +(c.observed_p50_days - opVal).toFixed(1);
      const stClass = c.status === "CALIBRATED" ? "tag-good" : c.status === "INSUFFICIENT_DATA" ? "tag-info" : "tag-warn";
      return `<tr><td class="mono"><strong>${esc(c.pol_locode)}→${esc(c.pod_locode)}</strong></td><td class="mono">${esc(c.carrier_scac)}</td><td class="mono">${esc(c.route_regime)}</td><td class="mono">${c.sample_size}</td><td class="mono">${c.observed_p50_days.toFixed(1)}d / ${c.observed_p80_days.toFixed(1)}d</td><td><input type="number" step="0.5" class="ct-num-input mono ct-cal-in" data-key="${esc(key)}" data-field="op" data-idx="${idx}" value="${opVal.toFixed(1)}"/></td><td><input type="number" step="0.5" class="ct-num-input mono ct-cal-in" data-key="${esc(key)}" data-field="buf" data-idx="${idx}" value="${bufVal.toFixed(1)}"/></td><td class="mono" style="color:${Math.abs(simBias) > 2 ? "var(--amber)" : "var(--emerald)"}">${simBias >= 0 ? "+" : ""}${simBias.toFixed(1)}d</td><td class="mono">${c.recommended_op_days != null ? `${c.recommended_op_days.toFixed(1)}d + ${c.recommended_buf_days.toFixed(1)}d` : "—"}</td><td><span class="ct-ticker-tag ${stClass}">${esc(c.status)}</span></td></tr>`;
    }).join("");
    return `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:7px;gap:8px"><span style="color:var(--text-secondary)">Edit ERP Std-LT inline to simulate new lane bias (regime-stratified, n ≥ 5 guard).</span><button class="ct-btn primary" id="ct-export-cal-csv">⬇ Export Calibrated Std-LT CSV</button></div>
      <table class="ct-table"><thead><tr><th>Lane</th><th>Carrier</th><th>Regime</th><th>n</th><th>Obs P50 / P80</th><th>Sim Op LT</th><th>Sim Buf</th><th>Sim Bias</th><th>Recommended</th><th>Status</th></tr></thead><tbody>${rows || '<tr><td colspan="10">No calibration rows.</td></tr>'}</tbody></table>`;
  }

  function renderCongestionTab(data) {
    const portsByCode = {};
    (data.port_congestions || []).forEach((p) => { portsByCode[p.locode] = p; });
    const cps = (data.chokepoints || []).map((cp) => {
      const cls = cp.status === "CRITICAL" ? "tag-crit" : cp.status === "ELEVATED" ? "tag-warn" : "tag-good";
      return `<tr class="ct-fly-row" data-lat="${cp.lat}" data-lon="${cp.lon}" data-zoom="3.8" style="cursor:pointer"><td><strong>${esc(cp.name)}</strong></td><td><span class="ct-ticker-tag ${cls}">${esc(cp.status)}</span></td><td class="mono">${Math.round(cp.disruption_score)}/100</td><td class="mono" style="color:${cp.transit_change_pct < -15 ? "var(--crimson)" : "var(--text-secondary)"}">${cp.transit_change_pct > 0 ? "+" : ""}${cp.transit_change_pct.toFixed(0)}%</td><td class="mono">+${cp.avg_delay_days.toFixed(1)}d</td></tr>`;
    }).join("");
    const ports = (data.port_congestions || []).slice().sort((a, b) => b.anchorage_wait_days - a.anchorage_wait_days).map((p) => {
      const icon = p.trend === "WORSENING" ? "▲" : p.trend === "IMPROVING" ? "▼" : "●";
      const tCol = p.trend === "WORSENING" ? "var(--crimson)" : p.trend === "IMPROVING" ? "var(--emerald)" : "var(--cyan)";
      return `<tr class="ct-fly-row" data-lat="${p.lat}" data-lon="${p.lon}" data-zoom="4.6" style="cursor:pointer"><td class="mono"><strong>${esc(p.locode)}</strong></td><td>${esc(p.name)}</td><td class="mono" style="color:${p.anchorage_wait_days >= 3 ? "var(--crimson)" : p.anchorage_wait_days >= 2 ? "var(--amber)" : "var(--emerald)"}">${p.anchorage_wait_days.toFixed(1)}d</td><td class="mono">${p.vessels_waiting}</td><td class="mono">${p.pod_dwell_days.toFixed(1)}d</td><td class="mono" style="color:${tCol}">${icon} ${esc(p.trend)}</td></tr>`;
    }).join("");
    const waveRows = computeArrivalWavesClient(data).slice().sort((a, b) => (b.is_crunch - a.is_crunch) || b.container_count - a.container_count).slice(0, 12).map((w) => {
      const cls = w.crunch_severity === "CRUNCH" ? "tag-crit" : w.crunch_severity === "ELEVATED" ? "tag-warn" : "tag-info";
      const pt = portsByCode[w.pod_locode];
      return `<tr class="${pt ? "ct-fly-row" : ""}" data-lat="${pt ? pt.lat : 0}" data-lon="${pt ? pt.lon : 0}" data-zoom="4.6" style="cursor:${pt ? "pointer" : "default"}"><td class="mono"><strong>${esc(w.pod_locode)}</strong> ${esc(w.pod_name)}</td><td class="mono">${esc(w.date)}</td><td class="mono">${w.container_count} CTN (${w.vessel_count}v)</td><td><span class="ct-ticker-tag ${cls}">${esc(w.crunch_severity)}</span></td><td class="mono" style="color:${w.estimated_extra_dd_usd > 0 ? "var(--amber)" : "var(--text-muted)"}">$${Math.round(w.estimated_extra_dd_usd).toLocaleString()}</td></tr>`;
    }).join("");
    return `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px">
      <div><div class="ct-section-title"><span>Strategic Chokepoints</span><span>Click to Fly</span></div><table class="ct-table"><thead><tr><th>Chokepoint</th><th>Status</th><th>Score</th><th>Vol Δ</th><th>Delay</th></tr></thead><tbody>${cps}</tbody></table></div>
      <div><div class="ct-section-title"><span>Arrival Wave Bunching (48h Crunch)</span><span>POD Surge</span></div><table class="ct-table"><thead><tr><th>POD</th><th>Date</th><th>Wave</th><th>Severity</th><th>Extra D&D</th></tr></thead><tbody>${waveRows || '<tr><td colspan="5">No arrival waves.</td></tr>'}</tbody></table></div>
      <div><div class="ct-section-title"><span>Port Anchorage & Dwell Queue</span><span>Click to Fly</span></div><table class="ct-table"><thead><tr><th>LOCODE</th><th>Port</th><th>Wait</th><th>Q</th><th>Dwell</th><th>Trend</th></tr></thead><tbody>${ports}</tbody></table></div>
    </div>`;
  }

  function renderDndTab(data) {
    const rows = (data.containers || []).slice().sort((a, b) => (b.risk.dnd.total_exposure_usd || 0) - (a.risk.dnd.total_exposure_usd || 0)).slice(0, 18).map((c) => {
      const d = c.risk.dnd, pct = Math.min(100, Math.round((d.free_days_used / Math.max(1, d.free_days_total)) * 100));
      const fill = d.free_days_remaining <= 1 ? "var(--crimson)" : d.free_days_remaining <= 2.5 ? "var(--amber)" : "var(--emerald)";
      return `<tr class="ct-dnd-row" data-ref="${esc(c.input.shipment_ref)}" data-cid="${esc(c.input.container_id || "")}" style="cursor:pointer"><td class="mono"><strong>${esc(c.input.container_id || c.input.shipment_ref)}</strong></td><td class="mono">${esc(c.input.pod_locode)} · ${esc(c.input.equipment_type)}</td><td style="min-width:120px"><div class="mono" style="font-size:10px;margin-bottom:2px">${d.free_days_remaining.toFixed(1)}d left / ${d.free_days_total}d (${esc(d.calendar_mode)})</div><div class="ct-bar-track"><div class="ct-bar-fill" style="width:${pct}%;background:${fill}"></div></div></td><td class="mono">$${Math.round(d.daily_burn_rate_usd)}/d</td><td class="mono">$${Math.round(d.demurrage_usd).toLocaleString()}</td><td class="mono">$${Math.round(d.port_storage_usd).toLocaleString()}</td><td class="mono" style="font-weight:700;color:${d.total_exposure_usd > 0 ? "var(--crimson)" : "var(--emerald)"}">$${Math.round(d.total_exposure_usd).toLocaleString()}</td></tr>`;
    }).join("");
    return `<table class="ct-table"><thead><tr><th>Container</th><th>POD / Equip</th><th>Free-Time Burn</th><th>Burn Rate</th><th>Demurrage</th><th>Storage</th><th>Total Exposure</th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  function renderScorecardTab(data) {
    const cards = computeCarrierScorecardsClient(data);
    const rows = cards.map((s) => {
      const relCol = s.reliability_pm2_pct >= 75 ? "var(--emerald)" : s.reliability_pm2_pct >= 55 ? "var(--amber)" : "var(--crimson)";
      const diffCol = s.avg_diff_vs_sys_days <= -0.5 ? "var(--emerald)" : s.avg_diff_vs_sys_days > 2 ? "var(--crimson)" : "var(--text-primary)";
      return `<tr class="ct-carrier-row" data-scac="${esc(s.carrier_scac)}" style="cursor:pointer" title="Click to filter fleet by ${esc(s.carrier_scac)}"><td><span class="ct-grade grade-${esc(s.grade)} mono">${esc(s.grade)}</span></td><td><strong>${esc(s.carrier_name)}</strong> <span class="mono" style="color:var(--text-muted)">(${esc(s.carrier_scac)})</span></td><td class="mono">${s.active_containers}${s.completed_shipments ? ` / ${s.completed_shipments} hist` : ""}</td><td style="min-width:120px"><div class="mono" style="font-size:10px;margin-bottom:2px;color:${relCol}">${s.reliability_pm2_pct.toFixed(0)}% on-time (±2d)</div><div class="ct-bar-track"><div class="ct-bar-fill" style="width:${Math.min(100, Math.round(s.reliability_pm2_pct))}%;background:${relCol}"></div></div></td><td class="mono" style="color:${diffCol}">${s.avg_diff_vs_sys_days >= 0 ? "+" : ""}${s.avg_diff_vs_sys_days.toFixed(1)}d</td><td class="mono" style="color:${s.silent_slip_rate_pct > 15 ? "var(--crimson)" : "var(--text-secondary)"}">${s.silent_slip_rate_pct.toFixed(0)}%</td><td class="mono" style="color:var(--emerald)">${s.faster_rate_pct.toFixed(0)}%</td><td class="mono" style="color:${s.total_dnd_usd > 0 ? "var(--amber)" : "var(--emerald)"}">$${Math.round(s.total_dnd_usd).toLocaleString()}</td><td class="mono">${s.avg_risk_score.toFixed(1)}</td></tr>`;
    }).join("");
    return `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;color:var(--text-secondary)"><span>Head-to-head carrier reliability (±2d vs ERP), silent slip rate, and D&D burn. Click any carrier to filter Triage Rail.</span><span class="mono">${cards.length} carriers</span></div>
      <table class="ct-table"><thead><tr><th>Grade</th><th>Carrier</th><th>Volume</th><th>Reliability (±2d)</th><th>Avg ERP Diff</th><th>Silent Slip %</th><th>Faster %</th><th>D&D Burn</th><th>Avg Risk</th></tr></thead><tbody>${rows || '<tr><td colspan="9">No carrier scorecards available.</td></tr>'}</tbody></table>`;
  }

  function csvCell(val, isNum) {
    let s = val == null ? "" : String(val);
    if (!isNum && /^ *[=+\-@\t\r]/.test(s)) s = "'" + s;
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }

  function exportCalibratedCsv(data, overrides) {
    const lines = ["pol_locode,pod_locode,carrier_scac,route_regime,sample_size,current_op_days,current_buf_days,observed_p50_days,observed_p80_days,simulated_op_days,simulated_buf_days,recommended_op_days,recommended_buf_days,status"];
    for (const c of data.calibrations || []) {
      const ov = overrides[`${c.pol_locode}|${c.pod_locode}|${c.carrier_scac}|${c.route_regime}`] || {};
      const simOp = ov.op != null ? ov.op : (c.recommended_op_days ?? c.current_op_days);
      const simBuf = ov.buf != null ? ov.buf : (c.recommended_buf_days ?? c.current_buf_days);
      lines.push([
        csvCell(c.pol_locode), csvCell(c.pod_locode), csvCell(c.carrier_scac), csvCell(c.route_regime),
        csvCell(c.sample_size, true), csvCell(c.current_op_days.toFixed(1), true), csvCell(c.current_buf_days.toFixed(1), true),
        csvCell(c.observed_p50_days.toFixed(1), true), csvCell(c.observed_p80_days.toFixed(1), true),
        csvCell(simOp.toFixed(1), true), csvCell(simBuf.toFixed(1), true),
        csvCell(c.recommended_op_days != null ? c.recommended_op_days.toFixed(1) : "", true),
        csvCell(c.recommended_buf_days != null ? c.recommended_buf_days.toFixed(1) : "", true), csvCell(c.status),
      ].join(","));
    }
    const blob = new Blob([lines.join("\n") + "\n"], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = "calibrated_std_lt.csv";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  function renderDock(container, tab, data, overrides, hooks) {
    if (!container || !data) return;
    container.innerHTML = tab === "lanes" ? renderLaneMatrixTab(data) : tab === "calibration" ? renderCalibrationTab(data, overrides) : tab === "congestion" ? renderCongestionTab(data) : tab === "dnd" ? renderDndTab(data) : renderScorecardTab(data);
    const expBtn = container.querySelector("#ct-export-cal-csv");
    if (expBtn) expBtn.addEventListener("click", () => exportCalibratedCsv(data, overrides));
    container.querySelectorAll(".ct-cal-in").forEach((inp) => inp.addEventListener("change", () => {
      const v = parseFloat(inp.value);
      if (!Number.isNaN(v)) { (overrides[inp.dataset.key] = overrides[inp.dataset.key] || {})[inp.dataset.field] = v; if (hooks && hooks.onOverride) hooks.onOverride(); }
    }));
    container.querySelectorAll(".ct-fly-row").forEach((tr) => tr.addEventListener("click", () => hooks && hooks.onFly && hooks.onFly(+tr.dataset.lat, +tr.dataset.lon, +tr.dataset.zoom)));
    container.querySelectorAll(".ct-dnd-row").forEach((tr) => tr.addEventListener("click", () => hooks && hooks.onSelectContainer && hooks.onSelectContainer(tr.dataset.ref, tr.dataset.cid)));
    container.querySelectorAll(".ct-carrier-row").forEach((tr) => tr.addEventListener("click", () => hooks && hooks.onFilterSearch && hooks.onFilterSearch(tr.dataset.scac)));
  }

  const api = { renderDock, renderCongestionTab, renderScorecardTab, exportCalibratedCsv, computeArrivalWavesClient, computeCarrierScorecardsClient };
  global.CTDock = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
