/* WorldMonitor Fancy Extras — Cmd+K Palette, Shortcuts, Wizard Wiring & Exec Brief */
(function (global) {
  "use strict";

  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const WIZ = () => global.CTWizard || {};
  const validateIso6346 = (raw) => (WIZ().validateIso6346 ? WIZ().validateIso6346(raw) : { valid: false, code: String(raw || "") });
  const parseCsvText = (text) => (WIZ().parseCsvText ? WIZ().parseCsvText(text) : { headers: [], records: [], delimiter: "," });

  function buildBriefData(data, state) {
    const k = data.kpis || {}, urgent = (data.containers || []).slice().sort((a, b) => (b.risk.priority_score || 0) - (a.risk.priority_score || 0)).slice(0, 5);
    const cps = (data.chokepoints || []).filter((c) => c.status !== "NORMAL");
    const waves = (global.CTDock ? global.CTDock.computeArrivalWavesClient(data) : []).filter((w) => w.is_crunch).slice(0, 5);
    const cals = (data.calibrations || []).filter((c) => c.status !== "CALIBRATED" && c.status !== "INSUFFICIENT_DATA").slice(0, 5);
    const cards = (global.CTDock ? global.CTDock.computeCarrierScorecardsClient(data) : []).slice(0, 6);
    const sh = (state && state.shock) || {}, shockTxt = (sh.speed_delta_kn || sh.pod_congestion_extra_days || sh.free_time_delta_days || sh.chokepoint_extra_days) ? ` · Shock (Spd ${sh.speed_delta_kn || 0}kn, Wait +${sh.pod_congestion_extra_days || 0}d, FT ${sh.free_time_delta_days || 0}d)` : "";
    const gen = String(data.generated_at_utc || new Date().toISOString()).slice(0, 16).replace("T", " ") + "Z";

    const mdLines = [
      `# Maritime Control Tower — Executive Standup Brief`,
      `**Generated:** ${gen} · **Scenario:** \`${data.scenario_name}\`${shockTxt}`,
      `\n## Fleet Pace Balance`,
      `- 🟢 Faster: **${k.faster_count ?? 0}** | 🔵 On Pace: **${k.on_pace_count ?? 0}** | 🟠 Slower: **${(k.slower_count ?? 0) + (k.lagging_count ?? 0)}** | ⚡ Silent Slips: **${k.silent_slip_count ?? 0}** | 🔥 D&D: **$${Math.round(k.total_dnd_exposure_usd || 0).toLocaleString()}**`,
      `\n## Top 5 Urgent Containers`,
      ...urgent.map((c, i) => {
        const cid = c.input.container_id || c.input.shipment_ref, note = global.CTInspector ? global.CTInspector.getNote(cid) : "";
        return `${i + 1}. **${cid}** (${c.input.pol_locode}→${c.input.pod_locode}, ${c.input.carrier_scac}) — \`${c.eta.pace_status}\` (${c.eta.diff_exp_vs_sys_days >= 0 ? "+" : ""}${c.eta.diff_exp_vs_sys_days.toFixed(1)}d) | Risk ${Math.round(c.risk.total_score)} | D&D $${Math.round(c.risk.dnd.total_exposure_usd).toLocaleString()} — *${(c.risk.playbooks && c.risk.playbooks[0]) || "Monitor"}*${note ? ` [Note: ${note}]` : ""}`;
      }),
      `\n## Active Chokepoints & Arrival Wave Crunches`,
      ...(cps.length ? cps.map((c) => `- **${c.name}** (${c.status}): Vol ${c.transit_change_pct > 0 ? "+" : ""}${Math.round(c.transit_change_pct)}%, +${c.avg_delay_days.toFixed(1)}d`) : ["- No elevated chokepoint alerts."]),
      ...(waves.length ? waves.map((w) => `- **CRUNCH ${w.pod_locode} (${w.date}):** ${w.container_count} CTN (${w.vessel_count}v) · Est. extra D&D $${Math.round(w.estimated_extra_dd_usd).toLocaleString()}`) : ["- No 48h port arrival crunches."]),
      `\n## ERP Std-LT Calibration Actions`,
      ...(cals.length ? cals.map((c) => `- **${c.pol_locode}→${c.pod_locode} (${c.carrier_scac} ${c.route_regime}):** ${c.current_op_days.toFixed(1)}d → ${c.recommended_op_days != null ? c.recommended_op_days.toFixed(1) : "—"}d (${c.status})`) : ["- All measured lanes calibrated or n < 5."]),
    ];

    const html = `<div class="ct-brief-sheet">
      <div style="display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid var(--border-hud);padding-bottom:6px">
        <div><strong style="font-size:15px">Executive Maritime Standup Brief</strong><div class="mono" style="font-size:10px;color:var(--text-muted)">Scenario: ${esc(data.scenario_name)}${esc(shockTxt)} · Source: ${esc(data.source_mode)}</div></div>
        <span class="mono" style="font-size:10.5px;color:var(--cyan)">${esc(gen)}</span>
      </div>
      <div class="ct-brief-kpis mono">
        <div class="ct-brief-card"><div>Faster</div><div class="big" style="color:var(--emerald)">${esc(k.faster_count ?? 0)}</div></div>
        <div class="ct-brief-card"><div>On Pace</div><div class="big" style="color:var(--cyan)">${esc(k.on_pace_count ?? 0)}</div></div>
        <div class="ct-brief-card"><div>Slower</div><div class="big" style="color:var(--amber)">${esc((k.slower_count ?? 0) + (k.lagging_count ?? 0))}</div></div>
        <div class="ct-brief-card"><div>Silent Slip</div><div class="big" style="color:var(--crimson)">${esc(k.silent_slip_count ?? 0)}</div></div>
        <div class="ct-brief-card"><div>D&D Burn</div><div class="big" style="color:var(--crimson)">$${esc(Math.round((k.total_dnd_exposure_usd || 0) / 1000))}k</div></div>
      </div>
      <div class="ct-section"><div class="ct-section-title"><span>Top 5 Urgent Containers & Immediate Actions</span></div>
        <table class="ct-table"><thead><tr><th>Container</th><th>Lane / SCAC</th><th>Pace / Diff</th><th>Risk</th><th>D&D</th><th>Next Action & Planner Note</th></tr></thead>
        <tbody>${urgent.map((c) => {
          const cid = c.input.container_id || c.input.shipment_ref, note = global.CTInspector ? global.CTInspector.getNote(cid) : "";
          return `<tr><td class="mono"><strong>${esc(cid)}</strong></td><td class="mono">${esc(c.input.pol_locode)}→${esc(c.input.pod_locode)} ${esc(c.input.carrier_scac)}</td><td class="mono">${esc(c.eta.pace_status)} (${esc(c.eta.diff_exp_vs_sys_days >= 0 ? "+" : "")}${esc(c.eta.diff_exp_vs_sys_days.toFixed(1))}d)</td><td class="mono">${esc(Math.round(c.risk.total_score))}</td><td class="mono">$${esc(Math.round(c.risk.dnd.total_exposure_usd).toLocaleString())}</td><td>${esc((c.risk.playbooks && c.risk.playbooks[0]) || "Monitor")}${note ? ` <strong style="color:var(--cyan)">[${esc(note)}]</strong>` : ""}</td></tr>`;
        }).join("")}</tbody></table></div>
      <div class="ct-grid-2">
        <div class="ct-section"><div class="ct-section-title"><span>Active Chokepoints (${esc(cps.length)})</span></div>${cps.map((c) => `<div style="margin-bottom:4px"><strong>${esc(c.name)}</strong> <span class="ct-ticker-tag ${c.status === "CRITICAL" ? "tag-crit" : "tag-warn"}">${esc(c.status)}</span> <span class="mono">+${esc(c.avg_delay_days.toFixed(1))}d</span></div>`).join("") || '<div style="color:var(--text-muted)">All chokepoints normal.</div>'}</div>
        <div class="ct-section"><div class="ct-section-title"><span>Arrival Wave Crunches (${esc(waves.length)})</span></div>${waves.map((w) => `<div style="margin-bottom:4px" class="mono"><strong>${esc(w.pod_locode)}</strong> ${esc(w.date)} · ${esc(w.container_count)} CTN · <span style="color:var(--amber)">+$${esc(Math.round(w.estimated_extra_dd_usd).toLocaleString())}</span></div>`).join("") || '<div style="color:var(--text-muted)">No 48h port crunches.</div>'}</div>
      </div>
      <div class="ct-grid-2">
        <div class="ct-section"><div class="ct-section-title"><span>Carrier Scorecard Highlights</span></div>${cards.map((s) => `<div style="display:flex;justify-content:space-between;margin-bottom:3px" class="mono"><span><strong class="ct-grade grade-${esc(s.grade)}" style="width:18px;height:16px;font-size:9.5px">${esc(s.grade)}</strong> ${esc(s.carrier_name)}</span><span>${esc(s.reliability_pm2_pct.toFixed(0))}% ±2d · $${esc(Math.round(s.total_dnd_usd).toLocaleString())}</span></div>`).join("") || "—"}</div>
        <div class="ct-section"><div class="ct-section-title"><span>Top Std-LT Calibration Actions</span></div>${cals.map((c) => `<div style="margin-bottom:3px" class="mono"><strong>${esc(c.pol_locode)}→${esc(c.pod_locode)}</strong> (${esc(c.carrier_scac)}): ${esc(c.current_op_days.toFixed(1))}d → ${c.recommended_op_days != null ? esc(c.recommended_op_days.toFixed(1)) : "—"}d</div>`).join("") || '<div style="color:var(--text-muted)">No pending recalibrations.</div>'}</div>
      </div></div>`;
    return { html, markdown: mdLines.join("\n") };
  }

  function init(app) {
    const $ = (id) => document.getElementById(id);
    const cmdModal = $("ct-cmdk-modal"), cmdInput = $("ct-cmdk-input"), cmdList = $("ct-cmdk-list");
    const helpModal = $("ct-help-modal"), briefModal = $("ct-brief-modal"), csvModal = $("ct-csv-modal"), deltaModal = $("ct-delta-modal");
    const dropOverlay = $("ct-csv-drop-overlay"), fileInput = $("ct-csv-file"), launcher = $("ct-portable-launcher");
    const wizMount = $("ct-wizard-mount");
    let cmdItems = [], cmdIdx = 0, pendingCsv = null, lastBriefMd = "";
    const closeModals = () => [cmdModal, helpModal, briefModal, csvModal, deltaModal].forEach((m) => m && m.classList.remove("open"));
    const closeLauncher = () => { if (launcher) launcher.classList.remove("open"); };

    function setScopeCards(scope) {
      document.querySelectorAll(".ct-scope-card").forEach((c) => c.classList.toggle("selected", c.dataset.scope === scope));
    }

    function buildCommandItems() {
      const st = app.getState(), data = st.data || {};
      const items = [
        { cat: "Action", label: "What Changed Since Yesterday (Δ)", sub: "Open Morning Change-Log diff modal", run: () => app.openDeltaModal && app.openDeltaModal() },
        { cat: "Action", label: "Toggle 3D Globe / Flat Map (G)", sub: "Shortcut: G · Orthographic sphere ↔ Flat", run: () => app.toggleGlobe && app.toggleGlobe() },
        { cat: "Action", label: "Export Executive Maritime Brief", sub: "Print PDF / Copy Standup Markdown", run: openBrief },
        { cat: "Action", label: "Toggle Solar Day/Night Terminator", sub: "Shortcut: D", run: app.toggleDayNight },
        { cat: "Action", label: "Start / Stop Wallboard Auto-Tour", sub: "5-hotspot cinematic cycle", run: app.toggleTour },
        { cat: "Action", label: "Toggle Ocean Nautical-Mile Ruler", sub: "Shortcut: R", run: app.toggleRuler },
        { cat: "Action", label: "Open Column-Mapping Wizard (CSV/TSV)", sub: "100% browser-local + JSON presets", run: () => fileInput && fileInput.click() },
        { cat: "Action", label: "Toggle Nordic Light / Obsidian Dark Theme", sub: "Shortcut: T", run: app.toggleTheme },
        { cat: "Action", label: "Keyboard Shortcuts Cheat Sheet", sub: "Shortcut: ?", run: () => { closeModals(); if (helpModal) helpModal.classList.add("open"); } },
      ];
      if (st.byodMeta) items.unshift({ cat: "Action", label: "Reset to Demo Fleet", sub: "Restore seeded corridor payload", run: app.resetToDemo });
      [["asia_eu", "Asia → Europe"], ["south_asia", "PK / BD / IN"], ["nordics_dk", "Nordics & DK"], ["cape_route", "Cape Reroute"], ["global", "Global"]].forEach(([k, lbl]) => items.push({ cat: "Region", label: `Region: ${lbl}`, sub: `Fly to ${k}`, run: () => app.flyRegion(k) }));
      [["baseline", "Baseline"], ["red_sea_escalation", "Red Sea"], ["rotterdam_strike", "Rotterdam Strike"], ["panama_drought", "Panama Drought"], ["us_east_port_strike", "US East Strike"], ["typhoon_south_china_sea", "SCS Typhoon"]].forEach(([k, lbl]) => items.push({ cat: "Scenario", label: `Scenario: ${lbl}`, sub: `Simulate ${k}`, run: () => app.applyScenario(k) }));
      (data.containers || []).forEach((c) => items.push({ cat: "CTN", label: c.input.container_id || c.input.shipment_ref, sub: `${c.input.pol_locode}→${c.input.pod_locode} · ${c.input.carrier_scac} · ${c.eta.pace_status}`, run: () => app.openContainer(c.input.shipment_ref, true, c.input.container_id || "") }));
      (data.vessels || []).forEach((v) => items.push({ cat: "Vessel", label: v.vessel_name, sub: `IMO ${v.imo} · ${v.carrier_scac} · ${v.container_count} CTN`, run: () => app.openVessel(v.imo, true) }));
      (data.chokepoints || []).forEach((cp) => items.push({ cat: "Chokepoint", label: cp.name, sub: `${cp.status} · +${cp.avg_delay_days.toFixed(1)}d`, run: () => { app.getMap().flyTo(cp.lat, cp.lon, 3.8); app.openInfra("chokepoint", cp); } }));
      (data.port_congestions || []).forEach((p) => items.push({ cat: "Port", label: `${p.locode} — ${p.name}`, sub: `Wait ${p.anchorage_wait_days.toFixed(1)}d · ${p.vessels_waiting} ships`, run: () => { app.getMap().flyTo(p.lat, p.lon, 4.6); app.openInfra("port", p); } }));
      return items;
    }

    function renderCmdList() {
      if (!cmdList || !cmdInput) return;
      const q = cmdInput.value.trim().toLowerCase(), all = buildCommandItems();
      cmdItems = q ? all.filter((it) => `${it.cat} ${it.label} ${it.sub}`.toLowerCase().includes(q)).slice(0, 24) : all.slice(0, 18);
      cmdIdx = Math.min(cmdIdx, Math.max(0, cmdItems.length - 1));
      cmdList.innerHTML = cmdItems.map((it, i) => `<div class="ct-cmdk-item ${i === cmdIdx ? "active" : ""}" data-idx="${i}"><div><strong>${esc(it.label)}</strong> <span style="color:var(--text-secondary);font-size:10.5px;margin-left:5px">${esc(it.sub)}</span></div><span class="ct-cmdk-cat mono">${esc(it.cat)}</span></div>`).join("") || '<div style="padding:12px;color:var(--text-muted)">No matches found.</div>';
      cmdList.querySelectorAll(".ct-cmdk-item").forEach((el) => el.addEventListener("click", () => { const it = cmdItems[+el.dataset.idx]; closeModals(); if (it) it.run(); }));
    }

    function openCmdPalette() {
      closeModals(); if (!cmdModal || !cmdInput) return;
      cmdModal.classList.add("open"); cmdInput.value = ""; cmdIdx = 0; renderCmdList(); setTimeout(() => cmdInput.focus(), 20);
    }

    function openBrief() {
      closeModals(); if (!briefModal) return;
      const res = buildBriefData(app.getState().data, app.getState());
      lastBriefMd = res.markdown;
      if ($("ct-brief-body")) $("ct-brief-body").innerHTML = res.html;
      briefModal.classList.add("open");
    }

    function showCsvError(fileName, reason) {
      pendingCsv = null;
      const applyBtn = $("ct-csv-apply");
      if (applyBtn) { applyBtn.disabled = true; applyBtn.style.opacity = "0.45"; }
      if (wizMount) wizMount.innerHTML = "";
      if ($("ct-csv-summary")) $("ct-csv-summary").innerHTML = `<div class="ct-csv-error" role="alert"><strong class="mono">⚠ Cannot Import ${esc(fileName)}</strong><div style="margin-top:3px;color:var(--text-primary)">${esc(reason)}</div></div>`;
      closeModals(); if (csvModal) csvModal.classList.add("open");
    }

    function openCsvPreview(file) {
      const wiz = WIZ();
      const reader = new FileReader();
      reader.onerror = () => showCsvError(file.name, "Unable to read file. Check file permissions and encoding.");
      reader.onload = () => {
        const res = reader.result;
        const decoded = typeof res === "string" ? { text: res, encoding: "utf-8" } : wiz.decodeBytes(res);
        const parsed = wiz.parseCsvText(decoded.text);
        if (!parsed.records.length) {
          showCsvError(file.name, parsed.headers.length
            ? `Header row detected (${parsed.headers.length} columns) but 0 shipment data rows found. Add at least 1 container row and retry.`
            : "File is empty or could not be parsed as comma/semicolon/tab-delimited CSV/TSV.");
          return;
        }
        const colMap = wiz.mapColumns(parsed.headers);
        pendingCsv = { fileName: file.name, parsed, colMap, encoding: decoded.encoding, scope: "POD_BERTH", presetName: "erp-default", statusMsg: "" };
        setScopeCards("POD_BERTH");
        if ($("ct-csv-summary")) {
          const delimTxt = parsed.delimiter === "\t" ? "TAB" : parsed.delimiter;
          $("ct-csv-summary").innerHTML = `<div class="mono" style="font-size:11px"><strong>${esc(file.name)}</strong> · ${esc(parsed.records.length)} rows · ${esc(parsed.headers.length)} columns · Delimiter <code>${esc(delimTxt)}</code> · Encoding <code>${esc(decoded.encoding)}</code></div>`;
        }
        closeLauncher(); closeModals();
        if (wizMount && wiz.renderWizard) wiz.renderWizard(wizMount, pendingCsv, setScopeCards);
        if (csvModal) csvModal.classList.add("open");
      };
      if (typeof reader.readAsArrayBuffer === "function") reader.readAsArrayBuffer(file); else reader.readAsText(file);
    }

    const onClick = (id, fn) => { const el = $(id); if (el) el.addEventListener("click", fn); };
    onClick("ct-cmdk-btn", openCmdPalette); onClick("ct-brief-btn", openBrief);
    onClick("ct-help-btn", () => { closeModals(); if (helpModal) helpModal.classList.add("open"); });
    onClick("ct-csv-btn", () => fileInput && fileInput.click());
    onClick("ct-launcher-drop", () => fileInput && fileInput.click());
    onClick("ct-launcher-demo", () => { closeLauncher(); if (app.getMap) app.getMap().resize(); });
    onClick("ct-brief-print", () => global.print());
    onClick("ct-brief-copy", () => {
      const btn = $("ct-brief-copy");
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(lastBriefMd).then(() => { btn.textContent = "✓ Copied Markdown!"; setTimeout(() => { btn.textContent = "📋 Copy Standup Markdown"; }, 1800); });
    });
    if (fileInput) fileInput.addEventListener("change", (e) => { if (e.target.files && e.target.files[0]) openCsvPreview(e.target.files[0]); fileInput.value = ""; });
    document.querySelectorAll(".ct-modal-close").forEach((b) => b.addEventListener("click", closeModals));
    [cmdModal, helpModal, briefModal, csvModal, deltaModal].forEach((m) => m && m.addEventListener("click", (e) => { if (e.target === m) closeModals(); }));
    if (cmdInput) {
      cmdInput.addEventListener("input", () => { cmdIdx = 0; renderCmdList(); });
      cmdInput.addEventListener("keydown", (e) => {
        if (e.key === "ArrowDown") { e.preventDefault(); cmdIdx = Math.min(cmdItems.length - 1, cmdIdx + 1); renderCmdList(); }
        else if (e.key === "ArrowUp") { e.preventDefault(); cmdIdx = Math.max(0, cmdIdx - 1); renderCmdList(); }
        else if (e.key === "Enter" && cmdItems[cmdIdx]) { e.preventDefault(); const it = cmdItems[cmdIdx]; closeModals(); it.run(); }
      });
    }
    document.querySelectorAll(".ct-scope-card").forEach((card) => card.addEventListener("click", () => {
      setScopeCards(card.dataset.scope); if (pendingCsv) pendingCsv.scope = card.dataset.scope;
    }));
    onClick("ct-csv-apply", () => {
      if (!pendingCsv || !WIZ().buildByodPayload) return;
      const payload = WIZ().buildByodPayload(pendingCsv.parsed.records, pendingCsv.colMap, pendingCsv.scope, app.getState().demoPayload, pendingCsv.fileName);
      app.loadCustomPayload(payload, { filename: pendingCsv.fileName, count: payload.containers.length, scope: pendingCsv.scope === "DC_DELIVERY" ? "DC" : "POD" });
      closeLauncher(); closeModals();
    });

    let dragDepth = 0;
    window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; if (dropOverlay) dropOverlay.classList.add("active"); });
    window.addEventListener("dragover", (e) => e.preventDefault());
    window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth && dropOverlay) dropOverlay.classList.remove("active"); });
    window.addEventListener("drop", (e) => {
      e.preventDefault(); dragDepth = 0; if (dropOverlay) dropOverlay.classList.remove("active");
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; if (f) openCsvPreview(f);
    });

    document.addEventListener("keydown", (e) => {
      const tag = ((document.activeElement && document.activeElement.tagName) || "").toUpperCase();
      const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openCmdPalette(); return; }
      if (e.key === "Escape") {
        closeModals(); app.closeInspector();
        const map = app.getMap();
        if (map && map.isRulerActive && map.isRulerActive()) map.toggleRuler(false);
        if (map && map.isTourActive && map.isTourActive()) map.toggleTour(false);
        return;
      }
      if (typing) return;
      if (e.key === "/") { e.preventDefault(); openCmdPalette(); }
      else if (e.key === " ") { e.preventDefault(); app.togglePlay(); }
      else if (e.key.toLowerCase() === "t") app.toggleTheme();
      else if (e.key.toLowerCase() === "r") app.toggleRuler();
      else if (e.key.toLowerCase() === "d") app.toggleDayNight();
      else if (e.key.toLowerCase() === "g") { if (app.toggleGlobe) app.toggleGlobe(); }
      else if (e.key === "?") { e.preventDefault(); if (helpModal) helpModal.classList.toggle("open"); }
    });
  }

  const api = { init, validateIso6346, parseCsvText, buildBriefData };
  global.CTFancy = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
