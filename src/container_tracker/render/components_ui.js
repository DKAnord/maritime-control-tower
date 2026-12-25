/* WorldMonitor Maritime Control Tower — Main HUD & Analytics Orchestrator */
(function (global) {
  "use strict";

  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const fmtDelta = (d) => (d == null || Number.isNaN(d) ? "—" : `${d > 0 ? "+" : ""}${d.toFixed(1)}d`);

  function boot() {
    const demoPayload = global.__CT_PAYLOAD__, coastlines = global.__CT_COASTLINES__;
    if (!demoPayload) return;

    const state = {
      demoPayload, rawPayload: demoPayload, byodMeta: null,
      scenario: demoPayload.scenario_name || "baseline",
      shock: { speed_delta_kn: 0, pod_congestion_extra_days: 0, free_time_delta_days: 0, chokepoint_extra_days: 0 },
      data: demoPayload, filter: "ALL", search: "", dockTab: "lanes",
      calOverrides: {}, selectedRef: null, selectedCid: null, playing: false, playTimer: null, dayNightOn: true,
      globeMode: false, sinceDate: demoPayload.default_since_date || "",
    };

    const $ = (id) => document.getElementById(id);
    const inspector = $("ct-inspector"), inspHead = $("ct-insp-head-content"), inspBody = $("ct-insp-body");
    const syncGlobeBtn = (mode) => {
      state.globeMode = mode === "globe";
      const b = $("ct-globe-btn");
      if (b) { b.classList.toggle("globe-on", state.globeMode); b.textContent = state.globeMode ? "Flat" : "Globe"; }
    };

    const map = new global.CTMap.WorldMonitorMap($("ct-map-canvas"), coastlines, {
      onSelect: (hit) => (hit.type === "vessel" ? openVessel(hit.item.imo, false) : openInfra(hit.type, hit.item)),
      onRulerChange: (on) => $("ct-btn-ruler") && $("ct-btn-ruler").classList.toggle("tool-on", !!on),
      onTourChange: (on) => $("ct-btn-tour") && $("ct-btn-tour").classList.toggle("tool-on", !!on),
      onProjectionChange: syncGlobeBtn,
      onLayerChange: (name, on) => {
        if (name === "dayNight") {
          state.dayNightOn = !!on;
          if ($("ct-btn-daynight")) $("ct-btn-daynight").classList.toggle("tool-on", state.dayNightOn);
        }
      },
    });
    map.setData(state.data);
    syncGlobeBtn(map.getProjection());

    function openInspector(view) {
      if (!inspector) return;
      inspHead.innerHTML = view.head; inspBody.innerHTML = view.body; inspBody.scrollTop = 0;
      inspector.classList.add("open");
      if (view.bind) view.bind(inspector);
    }

    function openVessel(imo, fly) {
      const v = (state.data.vessels || []).find((x) => x.imo === imo);
      if (!v) return;
      state.selectedRef = null; state.selectedCid = null; map.selectVessel(v.imo);
      if (fly) map.flyTo(v.lat, v.lon, 3.6);
      openInspector(global.CTInspector.renderVesselInspector(v, state.data.containers || [], (ref, cid) => openContainer(ref, false, cid)));
    }

    function openContainer(ref, fly, cid) {
      const list = state.data.containers || [];
      let c = cid != null && cid !== "" ? list.find((x) => x.input.shipment_ref === ref && (x.input.container_id || "") === cid) : null;
      if (!c && cid === "") c = list.find((x) => x.input.shipment_ref === ref && !x.input.container_id);
      if (!c) c = list.find((x) => x.input.shipment_ref === ref);
      if (!c) return;
      state.selectedRef = c.input.shipment_ref; state.selectedCid = c.input.container_id || "";
      map.selectVessel(c.input.vessel_imo || (c.vessel && c.vessel.imo) || null);
      if (fly) {
        const lat = c.eta.actual_pos_lat || (c.vessel && c.vessel.lat), lon = c.eta.actual_pos_lon || (c.vessel && c.vessel.lon);
        if (lat || lon) map.flyTo(lat, lon, 3.8);
      }
      renderRail();
      openInspector(global.CTInspector.renderContainerInspector(c, (vImo) => openVessel(vImo, true), renderRail));
    }

    function openInfra(type, item) {
      map.selectVessel(null);
      openInspector(global.CTInspector.renderInfraInspector(type, item));
    }

    function renderTopBar() {
      const k = state.data.kpis || {};
      const setTxt = (id, v) => { const el = $(id); if (el) el.textContent = v; };
      setTxt("kpi-faster", k.faster_count ?? 0);
      setTxt("kpi-onpace", k.on_pace_count ?? 0);
      setTxt("kpi-slower", (k.slower_count ?? 0) + (k.lagging_count ?? 0));
      setTxt("kpi-slip", k.silent_slip_count ?? 0);
      setTxt("kpi-dnd", `$${Math.round((k.total_dnd_exposure_usd || 0) / 1000)}k`);
      setTxt("kpi-alerts", k.active_chokepoint_alerts ?? 0);

      if ($("ct-byod-banner")) {
        $("ct-byod-banner").classList.toggle("visible", !!state.byodMeta);
        if ($("ct-byod-label") && state.byodMeta) $("ct-byod-label").textContent = `CSV: ${state.byodMeta.count} CTN (${state.byodMeta.scope})`;
      }
      const pop = $("ct-health-popover");
      if (pop) {
        const rows = (state.data.adapters_health || []).map((a) => {
          const cls = a.mode === "live" || a.mode === "cached" ? "tag-good" : a.mode === "unconfigured" ? "tag-info" : "tag-warn";
          const asOf = a.data_as_of ? String(a.data_as_of).slice(0, 16).replace("T", " ") + "Z" : "offline/seeded";
          return `<div style="padding:5px 0;border-bottom:1px solid var(--border-hud)"><div style="display:flex;justify-content:space-between;align-items:center"><strong>${esc(a.name)}</strong><span class="ct-ticker-tag ${cls}">${esc(a.mode)}</span></div><div class="mono" style="font-size:10px;color:var(--text-muted)">${esc(a.provider)} · ${esc(asOf)}</div>${a.message ? `<div style="font-size:10px;color:var(--text-secondary)">${esc(a.message)}</div>` : ""}</div>`;
        }).join("");
        pop.innerHTML = `<div class="ct-section-title"><span>Data Feed Freshness & Mode</span><span class="mono">${esc(state.data.source_mode)}</span></div>${rows || "<div>Offline synthetic / local CSV</div>"}`;
      }
    }

    function renderTicker() {
      const box = $("ct-ticker-items");
      if (!box) return;
      let evs = state.data.ticker_events || [];
      if (!evs.length) {
        evs = (state.data.chokepoints || []).filter((c) => c.status !== "NORMAL").map((c) => ({
          severity: c.status === "CRITICAL" ? "CRIT" : "WARN",
          text: `${c.name}: ${c.status} (${Math.round(c.transit_change_pct)}% vol, +${c.avg_delay_days.toFixed(1)}d)`, lat: c.lat, lon: c.lon,
        }));
        (state.data.vessels || []).filter((v) => v.silent_slip || v.pace_status === "FASTER").slice(0, 5).forEach((v) => evs.push({
          severity: v.silent_slip ? "CRIT" : "GOOD", imo: v.imo, lat: v.lat, lon: v.lon,
          text: `${v.vessel_name} (${v.pol_locode}→${v.pod_locode}): ${v.silent_slip ? "SILENT SLIP" : "FASTER"} ${fmtDelta(v.worst_diff_vs_sys_days)}`,
        }));
      }
      box.innerHTML = evs.map((e, i) => {
        const sev = String(e.severity || "INFO").toUpperCase();
        const cls = sev.includes("CRIT") ? "tag-crit" : sev.includes("WARN") || sev.includes("CRUNCH") ? "tag-warn" : sev.includes("GOOD") || sev.includes("FAST") ? "tag-good" : "tag-info";
        return `<span class="ct-ticker-item" data-idx="${i}"><span class="ct-ticker-tag ${cls}">${esc(sev)}</span><span>${esc(e.text || e.message || "")}</span></span>`;
      }).join("");
      box.querySelectorAll(".ct-ticker-item").forEach((el) => el.addEventListener("click", () => {
        const ev = evs[+el.dataset.idx];
        if (!ev) return;
        if (ev.imo) openVessel(ev.imo, true);
        else if (ev.shipment_ref) openContainer(ev.shipment_ref, true, ev.container_id);
        else if (ev.lat != null && ev.lon != null) map.flyTo(ev.lat, ev.lon, 3.8);
      }));
    }

    function renderRail() {
      const list = $("ct-rail-list");
      if (!list) return;
      const q = state.search.trim().toLowerCase();
      const filtered = (state.data.containers || []).filter((c) => {
        const cid = c.input.container_id || c.input.shipment_ref;
        if (state.filter === "WATCH" && !global.CTInspector.isWatched(cid)) return false;
        if (state.filter === "FASTER" && c.eta.pace_status !== "FASTER") return false;
        if (state.filter === "SLOWER" && c.eta.pace_status !== "SLOWER" && c.eta.pace_status !== "LAGGING") return false;
        if (state.filter === "SILENT_SLIP" && !c.eta.silent_slip && c.eta.pace_status !== "SILENT_SLIP") return false;
        if (state.filter === "CRITICAL" && c.risk.band !== "CRITICAL") return false;
        if (q) {
          const hay = `${cid} ${c.input.shipment_ref} ${c.input.vessel_name || ""} ${c.input.carrier_scac} ${c.input.pol_locode} ${c.input.pod_locode} ${global.CTInspector.getNote(cid)}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      }).sort((a, b) => (b.risk.priority_score || 0) - (a.risk.priority_score || 0));

      if ($("ct-rail-count")) $("ct-rail-count").textContent = `${filtered.length} / ${(state.data.containers || []).length}`;
      list.innerHTML = filtered.map((c) => {
        const cid = c.input.container_id || c.input.shipment_ref, note = global.CTInspector.getNote(cid);
        const sel = c.input.shipment_ref === state.selectedRef && (c.input.container_id || "") === (state.selectedCid || "") ? "selected" : "";
        const dotCls = c.eta.pace_status === "FASTER" ? "dot-emerald" : c.eta.pace_status === "ON_PACE" ? "dot-cyan" : c.eta.pace_status === "SLOWER" ? "dot-amber" : "dot-crimson";
        return `<div class="ct-card pace-${esc(c.eta.pace_status)} ${sel}" data-ref="${esc(c.input.shipment_ref)}" data-cid="${esc(c.input.container_id || "")}">
          <div class="ct-card-top"><span class="ct-card-id mono"><span class="ct-dot ${dotCls}"></span>${global.CTInspector.isWatched(cid) ? '<span class="ct-star-mark">[W]</span>' : ""}${esc(cid)}${note ? `<span class="ct-note-tag" title="${esc(note)}">note</span>` : ""}</span><span class="ct-badge badge-${esc(c.eta.pace_status)} mono">${c.eta.silent_slip ? "SLIP " : ""}${fmtDelta(c.eta.diff_exp_vs_sys_days)}</span></div>
          <div class="ct-card-meta"><span class="mono">${esc(c.input.pol_locode)}→${esc(c.input.pod_locode)} · ${esc(c.input.carrier_scac)}</span><span class="mono">R:${Math.round(c.risk.total_score)} · P:${Math.round(c.risk.priority_score)}</span></div>
          ${global.CTInspector.renderFiveClockSvg(c.eta, true)}</div>`;
      }).join("") || '<div style="padding:12px;color:var(--text-muted)">No containers match filter.</div>';
      list.querySelectorAll(".ct-card").forEach((card) => card.addEventListener("click", () => openContainer(card.dataset.ref, true, card.dataset.cid)));
    }

    function renderWaveSpark() {
      const box = $("ct-wave-spark");
      if (!box || !global.CTDock) return;
      const waves = global.CTDock.computeArrivalWavesClient(state.data);
      const refMs = Date.parse(state.data.generated_at_utc || new Date().toISOString()) || Date.now();
      const slots = Array.from({ length: 29 }, (_, i) => ({ d: i - 14, count: 0, crunch: false, elevated: false, pods: [] }));
      for (const w of waves) {
        const wMs = Date.parse(w.date);
        if (Number.isNaN(wMs)) continue;
        const off = Math.round((wMs - refMs) / 86400000);
        if (off < -14 || off > 14) continue;
        const slot = slots[off + 14];
        slot.count += w.container_count || 0;
        if (w.crunch_severity === "CRUNCH" || (w.is_crunch && w.container_count >= 3)) slot.crunch = true;
        else if (w.is_crunch || w.crunch_severity === "ELEVATED") slot.elevated = true;
        slot.pods.push(`${w.pod_locode}:${w.container_count}`);
      }
      const maxC = Math.max(3, ...slots.map((s) => s.count));
      box.innerHTML = slots.map((s) => {
        const h = s.count > 0 ? Math.max(5, Math.round((s.count / maxC) * 24)) : 2;
        const cls = s.crunch ? "crunch" : s.elevated ? "elevated" : "";
        const tip = `T${s.d >= 0 ? "+" : ""}${s.d}d · ${s.count} CTN${s.pods.length ? ` (${s.pods.join(", ")})` : ""}${s.crunch ? " — CRUNCH!" : ""}`;
        return `<div class="ct-wave-bar ${cls} ${s.d === 0 ? "today" : ""}" data-day="${s.d}" style="height:${h}px" title="${esc(tip)}"></div>`;
      }).join("");
      box.querySelectorAll(".ct-wave-bar").forEach((bar) => bar.addEventListener("click", () => setScrub(+bar.dataset.day)));
    }

    function renderDock() {
      const body = $("ct-dock-body");
      if (!body || !global.CTDock) return;
      global.CTDock.renderDock(body, state.dockTab, state.data, state.calOverrides, {
        onOverride: renderDock,
        onFly: (lat, lon, z) => map.flyTo(lat, lon, z),
        onSelectContainer: (ref, cid) => openContainer(ref, true, cid),
        onFilterSearch: (scac) => {
          state.search = scac;
          if ($("ct-search")) $("ct-search").value = scac;
          if ($("ct-rail")) $("ct-rail").classList.remove("collapsed");
          renderRail();
        },
      });
    }

    const shortSinceLabel = (dt, lbl) => {
      const s = String(lbl || dt), md = String(dt).slice(5), m = s.match(/^(\d+)\s*d/i);
      return /^yesterday/i.test(s) ? `Yest ${md}` : m ? `${m[1]}d ${md}` : md;
    };

    function renderDeltaUI() {
      const d = state.data || {}, r = state.rawPayload || {};
      const dates = (d.available_since_dates && d.available_since_dates.length) ? d.available_since_dates : (r.available_since_dates || []);
      const logs = (d.change_logs && Object.keys(d.change_logs).length) ? d.change_logs : (r.change_logs || {});
      const pill = $("ct-since-pill"), btn = $("ct-delta-btn");
      if (!dates.length) { if (pill) pill.style.display = "none"; return; }
      if (pill) pill.style.display = "inline-flex";
      if (!state.sinceDate || !dates.includes(state.sinceDate)) state.sinceDate = d.default_since_date || r.default_since_date || dates[0] || "";
      const topOpts = dates.map((dt) => `<option value="${esc(dt)}">${esc(shortSinceLabel(dt, logs[dt] && logs[dt].label))}</option>`).join("");
      const modOpts = dates.map((dt) => `<option value="${esc(dt)}">${esc((logs[dt] && logs[dt].label) || dt)}</option>`).join("");
      [["ct-since-select", topOpts], ["ct-delta-modal-select", modOpts]].forEach(([id, html]) => { const sel = $(id); if (sel) { if (sel.innerHTML !== html) sel.innerHTML = html; sel.value = state.sinceDate; } });
      const snap = logs[state.sinceDate];
      if (btn) {
        const sl = (snap && snap.slipped_count) || 0, sp = (snap && snap.sped_up_count) || 0;
        btn.textContent = snap ? `Δ +${sl} / -${sp}` : "Δ 0";
        btn.classList.remove("has-slip", "has-fast", "has-mixed");
        if (sl > 0 && sp > 0) btn.classList.add("has-mixed"); else if (sl > 0) btn.classList.add("has-slip"); else if (sp > 0) btn.classList.add("has-fast");
        btn.title = snap ? `${snap.label}: ${sl} slipped, ${sp} sped up, ${snap.regime_switched_count || 0} regime switch, ${snap.new_silent_slips || 0} new silent slips` : "Open Morning Change-Log";
      }
      const kBox = $("ct-delta-kpis"), lBox = $("ct-delta-list");
      if (!kBox || !lBox) return;
      if (!snap) { kBox.innerHTML = ""; lBox.innerHTML = '<div style="padding:12px;color:var(--text-muted)">No comparison snapshot available.</div>'; return; }
      const avg = Number(snap.avg_diff_delta_days || 0);
      kBox.innerHTML = [["Slipped", snap.slipped_count || 0, "var(--crimson)"], ["Sped Up", snap.sped_up_count || 0, "var(--emerald)"], ["Regime Switch", snap.regime_switched_count || 0, "var(--amber)"], ["New Silent Slips", snap.new_silent_slips || 0, "var(--crimson)"], ["Avg Δ", `${avg >= 0 ? "+" : ""}${avg.toFixed(1)}d`, avg > 0.3 ? "var(--crimson)" : avg < -0.3 ? "var(--emerald)" : "var(--cyan)"]].map(([k, v, col]) => `<div class="ct-delta-chip"><div class="k">${k}</div><div class="v" style="color:${col}">${v}</div></div>`).join("");
      const items = snap.items || [];
      lBox.innerHTML = items.length ? items.map((it) => {
        const tp = String(it.change_type || "SLIPPED"), cid = it.container_id || it.shipment_ref;
        const etaSpan = it.prev_eta && it.curr_eta ? `${String(it.prev_eta).slice(5, 10)} → ${String(it.curr_eta).slice(5, 10)}` : "";
        return `<div class="ct-delta-row delta-${esc(tp)}" data-ref="${esc(it.shipment_ref)}" data-cid="${esc(it.container_id || "")}"><div class="ct-delta-top"><span class="mono"><strong>${esc(cid)}</strong> <span style="color:var(--text-secondary)">${esc(it.lane || "")}</span></span><span style="display:flex;align-items:center;gap:6px"><span class="ct-delta-tag delta-${esc(tp)} mono">${esc(tp.replace(/_/g, " "))}</span><strong class="mono">${fmtDelta(it.delta_days)}</strong></span></div><div class="ct-delta-meta mono"><span>${esc(it.carrier_scac || "")}${it.vessel_name ? ` · ${esc(it.vessel_name)}` : ""}</span><span>${esc(etaSpan)} (${fmtDelta(it.prev_diff_days)} → ${fmtDelta(it.curr_diff_days)})</span></div>${it.summary ? `<div class="ct-delta-sum">${esc(it.summary)}</div>` : ""}</div>`;
      }).join("") : '<div style="padding:14px;text-align:center;color:var(--text-muted)">No material ETA, regime, or D&D changes since this date.</div>';
      lBox.querySelectorAll(".ct-delta-row").forEach((row) => row.addEventListener("click", () => { if ($("ct-delta-modal")) $("ct-delta-modal").classList.remove("open"); openContainer(row.dataset.ref, true, row.dataset.cid); }));
    }

    const setSinceDate = (dt) => { state.sinceDate = dt; renderDeltaUI(); };
    const openDeltaModal = () => { document.querySelectorAll(".ct-modal-backdrop.open").forEach((m) => m.classList.remove("open")); renderDeltaUI(); if ($("ct-delta-modal")) $("ct-delta-modal").classList.add("open"); };

    function refreshAll() { renderTopBar(); renderDeltaUI(); renderTicker(); renderRail(); renderWaveSpark(); renderDock(); }

    function applyScenario(key) {
      if (key != null) state.scenario = key;
      const simFn = global.CTSim.applyScenario || global.CTSim.buildScenarioView;
      state.data = simFn(state.rawPayload, state.scenario, state.shock);
      map.setData(state.data);
      document.querySelectorAll("[data-scenario]").forEach((b) => b.classList.toggle("scenario-active", b.dataset.scenario === state.scenario));
      const anyShock = Math.abs(state.shock.speed_delta_kn) > 0.05 || Math.abs(state.shock.pod_congestion_extra_days) > 0.05 || state.shock.free_time_delta_days !== 0;
      if ($("ct-btn-shocks")) $("ct-btn-shocks").classList.toggle("shock-on", anyShock);
      refreshAll();
    }

    function setFilter(f) {
      state.filter = f; map.setPaceFilter(f === "WATCH" ? "ALL" : f);
      document.querySelectorAll("[data-filter]").forEach((b) => b.classList.toggle("active", b.dataset.filter === f));
      renderRail();
    }

    function flyRegion(key) {
      if (map.flyToRegion) map.flyToRegion(key); else if (map.zoomRegion) map.zoomRegion(key);
      document.querySelectorAll("[data-region]").forEach((b) => b.classList.toggle("active", b.dataset.region === key));
    }

    const scrub = $("ct-scrub-range"), scrubVal = $("ct-scrub-val");
    function setScrub(val) {
      const d = Math.max(-14, Math.min(14, parseFloat(val) || 0));
      if (scrub) scrub.value = String(d);
      map.setTimeOffset(d);
      if (scrubVal) scrubVal.textContent = Math.abs(d) < 0.1 ? "NOW (T+0d)" : `${d > 0 ? "+" : ""}${d.toFixed(1)}d`;
    }

    function togglePlay() {
      if (!scrub) return;
      state.playing = !state.playing;
      if ($("ct-scrub-play")) $("ct-scrub-play").textContent = state.playing ? "⏸" : "▶";
      if (state.playing) {
        state.playTimer = setInterval(() => { let v = parseFloat(scrub.value) + 0.5; if (v > 14) v = -14; setScrub(v); }, 180);
      } else if (state.playTimer) { clearInterval(state.playTimer); state.playTimer = null; }
    }

    function toggleTheme() {
      const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", cur);
      if ($("ct-theme-color")) $("ct-theme-color").setAttribute("content", cur === "dark" ? "#0d1524" : "#faf8f5");
      const ico = cur === "dark"
        ? '<svg class="ct-ico" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><circle cx="8" cy="8" r="3"/><path d="M8 1.5v1.8M8 12.7v1.8M3.4 3.4l1.3 1.3M11.3 11.3l1.3 1.3M1.5 8h1.8M12.7 8h1.8M3.4 12.6l1.3-1.3M11.3 4.7l1.3-1.3"/></svg><span>Nordic</span>'
        : '<svg class="ct-ico" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M12.8 9.8A5.5 5.5 0 0 1 6.2 3.2a5.5 5.5 0 1 0 6.6 6.6Z"/></svg><span>Dark</span>';
      if ($("ct-theme-btn")) $("ct-theme-btn").innerHTML = ico;
      refreshAll();
      if (state.selectedRef && inspector && inspector.classList.contains("open")) openContainer(state.selectedRef, false, state.selectedCid);
    }

    const toggleGlobe = (force) => (global.CTMap && global.CTMap.toggleGlobe ? global.CTMap.toggleGlobe(force) : (map.toggleGlobe ? map.toggleGlobe(force) : false));
    const toggleDayNight = () => (map.toggleDayNight ? map.toggleDayNight() : map.setLayer("dayNight", !state.dayNightOn));
    const toggleRuler = () => (map.toggleRuler ? map.toggleRuler() : global.CTMap.toggleRuler && global.CTMap.toggleRuler());
    const toggleTour = () => (map.toggleTour ? map.toggleTour() : global.CTMap.toggleTour && global.CTMap.toggleTour());

    const syncDockBtn = () => {
      const d = $("ct-dock"), b = $("ct-toggle-dock");
      if (d && b) b.textContent = d.classList.contains("collapsed") ? "Analytics Dock" : "Hide Dock";
    };
    const closeInspector = () => { state.selectedRef = null; state.selectedCid = null; if (inspector) inspector.classList.remove("open"); map.selectVessel(null); };

    document.querySelectorAll("[data-filter]").forEach((b) => b.addEventListener("click", () => setFilter(b.dataset.filter)));
    document.querySelectorAll("[data-layer]").forEach((b) => b.addEventListener("click", () => {
      const next = !b.classList.contains("active"); b.classList.toggle("active", next); map.setLayer(b.dataset.layer, next);
    }));
    document.querySelectorAll("[data-region]").forEach((b) => b.addEventListener("click", () => flyRegion(b.dataset.region)));
    document.querySelectorAll("[data-scenario]").forEach((b) => b.addEventListener("click", () => applyScenario(b.dataset.scenario)));
    document.querySelectorAll("[data-dock-tab]").forEach((b) => b.addEventListener("click", () => {
      state.dockTab = b.dataset.dockTab;
      document.querySelectorAll("[data-dock-tab]").forEach((x) => x.classList.toggle("active", x.dataset.dockTab === state.dockTab));
      if ($("ct-dock")) $("ct-dock").classList.remove("collapsed");
      syncDockBtn(); renderDock(); setTimeout(() => map.resize(), 220);
    }));

    const onClick = (id, fn) => { const el = $(id); if (el) el.addEventListener("click", fn); };
    onClick("ct-globe-btn", () => toggleGlobe());
    onClick("ct-delta-btn", openDeltaModal);
    onClick("ct-btn-daynight", toggleDayNight); onClick("ct-btn-ruler", toggleRuler); onClick("ct-btn-tour", toggleTour);
    ["ct-since-select", "ct-delta-modal-select"].forEach((id) => { const s = $(id); if (s) s.addEventListener("change", (e) => setSinceDate(e.target.value)); });
    onClick("ct-zoom-in", () => map.zoomBy(1.35)); onClick("ct-zoom-out", () => map.zoomBy(0.74));
    onClick("ct-insp-close", closeInspector);
    onClick("ct-toggle-rail", () => { $("ct-rail").classList.toggle("collapsed"); setTimeout(() => map.resize(), 220); });
    onClick("ct-toggle-dock", () => { $("ct-dock").classList.toggle("collapsed"); syncDockBtn(); setTimeout(() => map.resize(), 220); });
    onClick("ct-theme-btn", toggleTheme); onClick("ct-scrub-play", togglePlay);
    onClick("ct-byod-reset", () => global.CTApp.resetToDemo());
    if ($("ct-search")) $("ct-search").addEventListener("input", (e) => { state.search = e.target.value; renderRail(); });
    if (scrub) scrub.addEventListener("input", (e) => setScrub(e.target.value));

    if ($("ct-btn-shocks") && $("ct-shock-popover")) {
      $("ct-btn-shocks").addEventListener("click", (e) => { e.stopPropagation(); $("ct-shock-popover").classList.toggle("open"); });
      $("ct-shock-popover").addEventListener("click", (e) => e.stopPropagation());
      document.addEventListener("click", () => $("ct-shock-popover").classList.remove("open"));
    }
    if ($("ct-health-btn") && $("ct-health-popover")) {
      $("ct-health-btn").addEventListener("click", (e) => { e.stopPropagation(); $("ct-health-popover").classList.toggle("open"); });
      document.addEventListener("click", () => $("ct-health-popover").classList.remove("open"));
    }

    [["ct-shock-speed", "ct-shock-speed-val", "speed_delta_kn", (v) => `${v > 0 ? "+" : ""}${v.toFixed(1)} kn`],
     ["ct-shock-wait", "ct-shock-wait-val", "pod_congestion_extra_days", (v) => `+${v.toFixed(1)} d`],
     ["ct-shock-ft", "ct-shock-ft-val", "free_time_delta_days", (v) => `${v > 0 ? "+" : ""}${v} d`]].forEach(([id, vid, f, fmt]) => {
      const el = $(id);
      if (el) el.addEventListener("input", () => {
        state.shock[f] = f === "free_time_delta_days" ? Math.round(parseFloat(el.value)) : parseFloat(el.value);
        if ($(vid)) $(vid).textContent = fmt(state.shock[f]);
        applyScenario(state.scenario);
      });
    });
    onClick("ct-shock-reset", () => {
      state.shock = { speed_delta_kn: 0, pod_congestion_extra_days: 0, free_time_delta_days: 0, chokepoint_extra_days: 0 };
      [["ct-shock-speed", "ct-shock-speed-val", "0.0 kn"], ["ct-shock-wait", "ct-shock-wait-val", "+0.0 d"], ["ct-shock-ft", "ct-shock-ft-val", "0 d"]].forEach(([id, vid, txt]) => {
        if ($(id)) $(id).value = "0"; if ($(vid)) $(vid).textContent = txt;
      });
      applyScenario(state.scenario);
    });

    global.CTApp = {
      getState: () => state, getMap: () => map, openContainer, openVessel, openInfra, openDeltaModal, setSinceDate,
      applyScenario, setFilter, flyRegion, setScrub, togglePlay, toggleTheme, toggleGlobe, toggleDayNight, toggleRuler, toggleTour,
      closeInspector,
      loadCustomPayload: (payload, meta) => { closeInspector(); state.rawPayload = payload; state.byodMeta = meta; applyScenario("baseline"); },
      resetToDemo: () => { closeInspector(); state.rawPayload = state.demoPayload; state.byodMeta = null; applyScenario(state.demoPayload.scenario_name || "baseline"); },
      refreshAll,
    };

    if (global.innerWidth <= 720 && $("ct-rail")) $("ct-rail").classList.add("collapsed");
    syncDockBtn();
    refreshAll();
    if (global.CTFancy && global.CTFancy.init) global.CTFancy.init(global.CTApp);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})(window);
