/* WorldMonitor HTML5 Canvas Global Maritime Map — v3 3D Globe & Flat Tactical Edition (Zero-CDN, 60fps HiDPI) */
(function (global) {
  "use strict";

  let activeInstance = null;
  const wrapLon = (lon) => { let x = lon; while (x > 180) x -= 360; while (x < -180) x += 360; return x; };

  class WorldMonitorMap {
    constructor(canvas, coastlines, callbacks) {
      this.canvas = canvas; this.ctx = canvas.getContext("2d");
      this.coastlines = coastlines || { features: [] }; this.cb = callbacks || {};
      this.data = null; this.projection = global.CTGlobe ? "globe" : "flat"; this._savedFlatZoom = 1.15;
      this.layers = { tethers: true, lanes: true, chokepoints: true, congestion: true, storms: true, diversions: true, dayNight: true };
      // Default initial focus frames global multi-corridor lanes on the 3D Orthographic Globe
      this.cam = { lon: 35.0, lat: 24.0, zoom: 1.05 }; this.camAnim = null;
      this.timeOffsetDays = 0; this.selectedVesselImo = null; this.paceFilter = "ALL";
      this.hitTargets = []; this.labelJobs = [];
      this.dragging = false; this.dragStart = null; this.pulseT = 0; this.lastFrameMs = performance.now();
      this.ruler = { active: false, p1: null, p2: null, hover: null };
      this.tour = { active: false, idx: -1, timer: null };
      activeInstance = this; this._bindEvents(); this.resize(); this._loop();
    }

    setData(p) { this.data = p; }
    setTimeOffset(d) { this.timeOffsetDays = Number(d) || 0; }
    setPaceFilter(k) { this.paceFilter = k || "ALL"; }
    selectVessel(imo) { this.selectedVesselImo = imo; }
    isRulerActive() { return this.ruler.active; }
    isTourActive() { return this.tour.active; }
    isGlobeMode() { return this.projection === "globe" && Boolean(global.CTGlobe); }
    getProjection() { return this.projection; }
    _globeView() { return { centerLon: this.cam.lon, centerLat: this.cam.lat, zoom: this.cam.zoom }; }
    _zoomBounds() { return this.isGlobeMode() ? [0.7, 4.0] : [0.85, 12]; }
    setProjection(mode) {
      const next = mode === "globe" && global.CTGlobe ? "globe" : "flat";
      if (next === this.projection) return this.projection;
      const prev = this.projection;
      this.projection = next; this.camAnim = null;
      if (next === "globe") {
        this._savedFlatZoom = this.cam.zoom; this.cam.zoom = Math.max(0.7, Math.min(4.0, this.cam.zoom));
        if (this.cam.zoom > 1.25) this.flyTo(this.cam.lat, this.cam.lon, 1.15, 420);
      } else if (prev === "globe") {
        this.cam.lat = Math.max(-55, Math.min(68, this.cam.lat)); this.cam.zoom = Math.max(0.85, Math.min(12, this.cam.zoom));
        if (this._savedFlatZoom != null) this.flyTo(this.cam.lat, this.cam.lon, Math.max(0.85, Math.min(12, this._savedFlatZoom)), 420);
      }
      if (this.cb.onProjectionChange) this.cb.onProjectionChange(this.projection);
      return this.projection;
    }
    toggleGlobe(force) { return this.setProjection((typeof force === "boolean" ? force : this.projection !== "globe") ? "globe" : "flat") === "globe"; }
    setLayer(name, enabled) { const k = name === "day_night" ? "dayNight" : name; this.layers[k] = Boolean(enabled); if (this.cb.onLayerChange) this.cb.onLayerChange(k, this.layers[k]); }
    toggleDayNight(force) { const next = typeof force === "boolean" ? force : !this.layers.dayNight; this.setLayer("dayNight", next); return next; }
    flyTo(lat, lon, zoom, durationMs) {
      const [zMin, zMax] = this._zoomBounds(), g = this.isGlobeMode();
      this.camAnim = { from: { ...this.cam }, to: { lat: Math.max(g ? -82 : -58, Math.min(g ? 82 : 70, lat)), lon, zoom: Math.max(zMin, Math.min(zMax, zoom || (g ? 2.1 : 3.4))) }, startMs: performance.now(), durationMs: durationMs || 680 };
    }
    flyToRegion(key) { const r = (global.CTSim && global.CTSim.REGIONS[key]) || { lat: 24, lon: 48, zoom: 1.85 }; this.flyTo(r.lat, r.lon, r.zoom, 720); }
    zoomRegion(key) { this.flyToRegion(key); }
    zoomBy(factor) { const [zMin, zMax] = this._zoomBounds(), b = this.camAnim ? this.camAnim.to : this.cam; this.flyTo(b.lat, b.lon, Math.max(zMin, Math.min(zMax, b.zoom * factor)), 260); }
    toggleRuler(force) {
      const next = typeof force === "boolean" ? force : !this.ruler.active;
      this.ruler = { active: next, p1: null, p2: null, hover: null };
      this.canvas.style.cursor = next ? "crosshair" : "grab";
      if (next && global.CTMapExtras) global.CTMapExtras.renderHoverTooltip(null, 0, 0, this.data, this.timeOffsetDays);
      if (this.cb.onRulerChange) this.cb.onRulerChange(next);
      return next;
    }
    toggleTour(force) {
      const next = typeof force === "boolean" ? force : !this.tour.active;
      if (this.tour.timer) { clearInterval(this.tour.timer); this.tour.timer = null; }
      this.tour.active = next;
      if (!next) { if (global.CTMapExtras) global.CTMapExtras.renderTourBanner(null, 0, 0, false); if (this.cb.onTourChange) this.cb.onTourChange(false, null, -1); return false; }
      this.tour.idx = -1; this.nextTourStop(); this.tour.timer = setInterval(() => this.nextTourStop(), 7000);
      return true;
    }
    nextTourStop() {
      const stops = (global.CTSim && global.CTSim.TOUR_STOPS) || [];
      if (!stops.length) return;
      this.tour.idx = (this.tour.idx + 1) % stops.length;
      const stop = stops[this.tour.idx];
      this.flyTo(stop.lat, stop.lon, stop.zoom, 900);
      if (global.CTMapExtras) global.CTMapExtras.renderTourBanner(stop, this.tour.idx, stops.length, true);
      if (this.cb.onTourChange) this.cb.onTourChange(true, stop, this.tour.idx);
    }
    resize() {
      const rect = this.canvas.parentElement.getBoundingClientRect();
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.w = Math.max(300, rect.width); this.h = Math.max(220, rect.height);
      this.canvas.width = Math.round(this.w * this.dpr); this.canvas.height = Math.round(this.h * this.dpr);
    }

    project(lon, lat) {
      if (this.isGlobeMode()) {
        const p = global.CTGlobe.project(lon, lat, this._globeView(), this.w, this.h);
        const pt = p.visible ? [p.x, p.y] : [-99999, -99999];
        pt.x = p.x; pt.y = p.y; pt.visible = p.visible; pt.z = p.z;
        return pt;
      }
      const scale = (this.w * this.cam.zoom) / (2 * Math.PI), dLon = wrapLon(lon - this.cam.lon);
      const pt = [this.w / 2 + ((dLon * Math.PI) / 180) * scale, this.h / 2 - (global.CTSim.mercY(lat) - global.CTSim.mercY(this.cam.lat)) * scale];
      pt.x = pt[0]; pt.y = pt[1]; pt.visible = true; pt.z = 1;
      return pt;
    }

    screenToLonLat(clientX, clientY) {
      const rect = this.canvas.getBoundingClientRect(), mx = clientX - rect.left, my = clientY - rect.top;
      const inBox = mx >= 0 && mx <= this.w && my >= 0 && my <= this.h;
      if (this.isGlobeMode()) {
        const g = inBox ? global.CTGlobe.unproject(mx, my, this._globeView(), this.w, this.h) : null;
        return g ? { lon: g.lon, lat: g.lat, mx, my, inside: true, onGlobe: true } : { lon: NaN, lat: NaN, mx, my, inside: false, onGlobe: false };
      }
      const scale = (this.w * this.cam.zoom) / (2 * Math.PI);
      const lon = wrapLon(this.cam.lon + (((mx - this.w / 2) / scale) * 180) / Math.PI);
      const lat = global.CTSim.invMercY(global.CTSim.mercY(this.cam.lat) + (this.h / 2 - my) / scale);
      return { lon, lat, mx, my, inside: inBox };
    }

    _bindEvents() {
      window.addEventListener("resize", () => this.resize());
      window.addEventListener("keydown", (e) => { if (e.key === "Escape" && this.ruler.active) this.toggleRuler(false); });
      this.canvas.addEventListener("mousedown", (e) => {
        if (this.tour.active) this.toggleTour(false);
        this.camAnim = null;
        if (this.ruler.active) {
          const p = this.screenToLonLat(e.clientX, e.clientY);
          if (!p.inside) return;
          if (!this.ruler.p1 || this.ruler.p2) { this.ruler.p1 = [p.lon, p.lat]; this.ruler.p2 = null; this.ruler.hover = [p.lon, p.lat]; }
          else this.ruler.p2 = [p.lon, p.lat];
          return;
        }
        this.dragging = true;
        this.dragStart = { x: e.clientX, y: e.clientY, lon: this.cam.lon, lat: this.cam.lat, moved: false };
      });
      window.addEventListener("mousemove", (e) => {
        if (this.dragging && this.dragStart) {
          const dx = e.clientX - this.dragStart.x, dy = e.clientY - this.dragStart.y;
          if (Math.abs(dx) > 3 || Math.abs(dy) > 3) this.dragStart.moved = true;
          if (this.isGlobeMode()) {
            const p = global.CTGlobe.rotateByDrag(this.dragStart.lon, this.dragStart.lat, dx, dy, this._globeView(), this.w, this.h);
            this.cam.lon = p.lon; this.cam.lat = p.lat;
          } else {
            const scale = (this.w * this.cam.zoom) / (2 * Math.PI);
            this.cam.lon = wrapLon(this.dragStart.lon - ((dx / scale) * 180) / Math.PI);
            this.cam.lat = Math.max(-55, Math.min(68, global.CTSim.invMercY(global.CTSim.mercY(this.dragStart.lat) + dy / scale)));
          }
          return;
        }
        const ptr = this.screenToLonLat(e.clientX, e.clientY);
        if (!ptr.inside) {
          if (this.isGlobeMode()) {
            this.canvas.style.cursor = this.ruler.active ? "crosshair" : "default";
            if (global.CTMapExtras) global.CTMapExtras.renderHoverTooltip(null, 0, 0, this.data, this.timeOffsetDays);
          }
          return;
        }
        if (global.CTMapExtras) global.CTMapExtras.updateCursorCoords(ptr.lon, ptr.lat, this.cam.zoom);
        if (this.ruler.active) { this.canvas.style.cursor = "crosshair"; if (this.ruler.p1 && !this.ruler.p2) this.ruler.hover = [ptr.lon, ptr.lat]; return; }
        const hit = this._findHit(ptr.mx, ptr.my);
        this.canvas.style.cursor = hit ? "pointer" : "grab";
        if (global.CTMapExtras) global.CTMapExtras.renderHoverTooltip(hit, e.clientX, e.clientY, this.data, this.timeOffsetDays);
        else if (this.cb.onHover) this.cb.onHover(hit, e.clientX, e.clientY);
      });
      this.canvas.addEventListener("mouseleave", () => {
        if (global.CTMapExtras) global.CTMapExtras.renderHoverTooltip(null, 0, 0, this.data, this.timeOffsetDays);
        else if (this.cb.onHover) this.cb.onHover(null, 0, 0);
      });
      window.addEventListener("mouseup", (e) => {
        if (this.dragging && this.dragStart && !this.dragStart.moved) {
          const ptr = this.screenToLonLat(e.clientX, e.clientY), hit = ptr.inside ? this._findHit(ptr.mx, ptr.my) : null;
          if (hit && this.cb.onSelect) this.cb.onSelect(hit);
        }
        this.dragging = false; this.dragStart = null;
      });
      this.canvas.addEventListener("wheel", (e) => {
        e.preventDefault(); if (this.tour.active) this.toggleTour(false); this.camAnim = null;
        const [zMin, zMax] = this._zoomBounds(), step = this.isGlobeMode() ? (e.deltaY < 0 ? 1.14 : 0.88) : (e.deltaY < 0 ? 1.16 : 0.86);
        this.cam.zoom = Math.max(zMin, Math.min(zMax, this.cam.zoom * step));
        const ptr = this.screenToLonLat(e.clientX, e.clientY);
        if (ptr.inside && global.CTMapExtras) global.CTMapExtras.updateCursorCoords(ptr.lon, ptr.lat, this.cam.zoom);
      }, { passive: false });
    }

    _findHit(mx, my) {
      const rank = { vessel: 0, chokepoint: 1, port: 2, storm: 3 };
      let best = null, bestScore = Infinity;
      for (let i = 0; i < this.hitTargets.length; i++) {
        const h = this.hitTargets[i], d = Math.hypot(mx - h.x, my - h.y);
        if (d <= h.r) { const sc = (rank[h.type] ?? 4) * 100 + d; if (sc < bestScore) { best = h; bestScore = sc; } }
      }
      return best;
    }

    _themeColors() {
      const isLight = document.documentElement.getAttribute("data-theme") !== "dark";
      const cs = getComputedStyle(document.documentElement), g = (v, fb) => cs.getPropertyValue(v).trim() || fb;
      const pace = global.CTSim && global.CTSim.getPaceColors ? global.CTSim.getPaceColors(isLight) : global.CTSim.PACE_COLORS;
      return {
        isLight, pace, ocean: g("--bg-ocean", isLight ? "#EBE7DF" : "#060b14"),
        land: g("--land-fill", isLight ? "#FAF8F5" : "#122036"), landStroke: g("--land-stroke", isLight ? "#BEB4A6" : "rgba(56,189,248,0.32)"),
        grid: g("--grid-stroke", isLight ? "rgba(130,118,104,0.14)" : "rgba(56,189,248,0.07)"), text: g("--text-primary", isLight ? "#1D1A17" : "#e6f0ff"),
        panel: g("--bg-panel-solid", isLight ? "#FFFFFF" : "#0d1524"), cardBorder: isLight ? "#D8CFC4" : null,
        ghost: isLight ? "#B3A89B" : "rgba(148,163,184,0.38)", chevStroke: isLight ? "#FAF8F5" : "#040811",
        selRing: isLight ? "#1D1A17" : "#FFFFFF", staleRing: isLight ? "#8E847A" : "#94A3B8",
      };
    }

    _drawPolyline(coords, strokeStyle, width, dash) {
      if (!coords || coords.length < 2) return;
      if (this.isGlobeMode()) { global.CTGlobe.drawElevatedArc(this.ctx, coords, this._globeView(), this.w, this.h, { strokeStyle, lineWidth: width, dash }); return; }
      const ctx = this.ctx;
      ctx.save(); ctx.strokeStyle = strokeStyle; ctx.lineWidth = width; ctx.setLineDash(dash || []); ctx.beginPath();
      let started = false, prevX = 0;
      for (let i = 0; i < coords.length; i++) {
        const [x, y] = this.project(coords[i][0], coords[i][1]);
        if (!started || Math.abs(x - prevX) > this.w * 0.45) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
        prevX = x;
      }
      ctx.stroke(); ctx.restore();
    }

    _passesFilter(v) {
      if (this.paceFilter === "ALL") return true;
      if (this.paceFilter === "FASTER") return v.pace_status === "FASTER";
      if (this.paceFilter === "SLOWER") return v.pace_status === "SLOWER" || v.pace_status === "LAGGING";
      if (this.paceFilter === "SILENT_SLIP") return v.silent_slip || v.pace_status === "SILENT_SLIP";
      return this.paceFilter === "CRITICAL" ? (v.max_risk_score || 0) >= 70 : true;
    }

    _drawBaseMap(ctx, th) {
      if (this.isGlobeMode()) {
        const baseIso = this.data && this.data.generated_at_utc ? this.data.generated_at_utc : null;
        global.CTGlobe.drawGlobeBase(ctx, this.coastlines, this._globeView(), this.w, this.h, th.isLight, this.timeOffsetDays, baseIso, this.layers.dayNight);
      } else if (global.CTMapExtras && global.CTMapExtras.drawBaseMap) global.CTMapExtras.drawBaseMap(ctx, this, th);
      else { ctx.fillStyle = th.ocean; ctx.fillRect(0, 0, this.w, this.h); }
    }

    _drawOverlays(ctx, th, pulse) {
      if (this.layers.storms) {
        for (const w of this.data.weather_alerts || []) {
          const sp = this.project(w.lon, w.lat);
          if (!sp.visible) continue;
          const safeW = this.isGlobeMode() && w.track_coords ? { ...w, track_coords: w.track_coords.filter((c) => this.project(c[0], c[1]).visible) } : w;
          const g = global.CTMapExtras ? global.CTMapExtras.drawTyphoonOverlay(ctx, this, safeW, pulse, this.pulseT, th.isLight) : { x: sp[0], y: sp[1], r: 22 };
          const col = th.isLight ? (w.is_typhoon ? "#8F5A6E" : "#7E6B8F") : (w.is_typhoon ? "#e879f9" : "#a78bfa");
          this.labelJobs.push({ x: g.x, y: g.y - Math.min(26, g.r * 0.6), text: `${w.name} · ${Math.round(w.max_wind_kn || 0)}kt`, priority: 3, borderColor: col, accentColor: col, cardBorder: th.cardBorder, bgColor: th.panel, textColor: th.isLight ? th.text : "#f0abfc" });
          this.hitTargets.push({ type: "storm", item: w, x: g.x, y: g.y, r: Math.max(18, g.r * 0.75) });
        }
      }
      if (this.layers.chokepoints) {
        for (const cp of this.data.chokepoints || []) {
          const pt = this.project(cp.lon, cp.lat);
          if (!pt.visible) continue;
          const [x, y] = pt, c = cp.status === "CRITICAL" ? th.pace.LAGGING : cp.status === "ELEVATED" ? th.pace.SLOWER : th.pace.ON_PACE;
          const baseR = cp.status === "CRITICAL" ? 14 : cp.status === "ELEVATED" ? 10 : 7;
          for (let ring = 0; ring < 2; ring++) {
            const prog = (this.pulseT * 0.65 + ring * 0.5) % 1;
            ctx.strokeStyle = c; ctx.globalAlpha = (1 - prog) * (cp.status === "NORMAL" ? 0.28 : (th.isLight ? 0.52 : 0.7)); ctx.lineWidth = th.isLight ? 1.15 : 1.4;
            ctx.beginPath(); ctx.arc(x, y, baseR + prog * 16, 0, Math.PI * 2); ctx.stroke();
          }
          ctx.globalAlpha = 1; ctx.fillStyle = c; ctx.beginPath(); ctx.arc(x, y, 3.4, 0, Math.PI * 2); ctx.fill();
          if (cp.status !== "NORMAL" || this.cam.zoom >= 1.7) {
            const st = cp.status === "CRITICAL" ? "CRIT" : cp.status === "ELEVATED" ? "ELEV" : "OK";
            const pct = cp.transit_change_pct ? ` ${cp.transit_change_pct > 0 ? "+" : ""}${Math.round(cp.transit_change_pct)}%` : "";
            this.labelJobs.push({ x, y, text: `${cp.name.toUpperCase()} · ${st}${pct}`, priority: cp.status === "CRITICAL" ? 3 : 4, borderColor: c, accentColor: c, cardBorder: th.cardBorder, bgColor: th.panel, textColor: th.isLight ? th.text : c });
          }
          this.hitTargets.push({ type: "chokepoint", item: cp, x, y, r: 18 });
        }
      }
      if (this.layers.congestion) {
        for (const p of this.data.port_congestions || []) {
          const pt = this.project(p.lon, p.lat);
          if (!pt.visible) continue;
          const [x, y] = pt, hot = p.anchorage_wait_days >= 2.5, col = p.anchorage_wait_days >= 3.5 ? th.pace.LAGGING : hot ? th.pace.SLOWER : th.pace.ON_PACE;
          const rad = Math.min(18, 5 + p.anchorage_wait_days * 2.4);
          ctx.fillStyle = `${col}${th.isLight ? "1a" : "26"}`; ctx.strokeStyle = col; ctx.lineWidth = hot ? 1.3 : 0.9;
          ctx.beginPath(); ctx.arc(x, y, rad + (hot ? pulse * 2.6 : 0), 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          ctx.fillStyle = col; ctx.beginPath(); ctx.arc(x, y, 2.6, 0, Math.PI * 2); ctx.fill();
          if (hot || this.cam.zoom >= 2.2) this.labelJobs.push({ x, y, text: `${p.locode} · ${p.anchorage_wait_days.toFixed(1)}d · ${p.vessels_waiting}sh`, priority: hot ? 4 : 5, borderColor: col, accentColor: col, cardBorder: th.cardBorder, bgColor: th.panel, textColor: th.text });
          this.hitTargets.push({ type: "port", item: p, x, y, r: Math.max(12, rad + 2) });
        }
      }
    }

    _drawVessels(ctx, th, pulse) {
      const colors = th.pace, vessels = this.data.vessels || [];
      if (this.layers.lanes) {
        let capeSummary = null;
        for (const v of vessels) {
          const dim = !this._passesFilter(v), isSel = v.imo === this.selectedVesselImo, color = colors[v.pace_status] || colors.ON_PACE;
          this._drawPolyline(v.completed_coords, `${color}${dim ? "1a" : th.isLight ? "77" : "55"}`, isSel ? 2.4 : 1.45, []);
          this._drawPolyline(v.remaining_coords, `${color}${dim ? "22" : isSel ? "ee" : th.isLight ? "aa" : "88"}`, isSel ? 2.6 : 1.5, [6, 4]);
          if (this.layers.diversions && v.ghost_route_coords && v.ghost_route_coords.length > 1 && !dim) {
            this._drawPolyline(v.ghost_route_coords, th.ghost, 1.3, [3, 5]);
            if (v.diversion_extra_days > 0) { if (isSel) capeSummary = { v, sel: true }; else if (!capeSummary) capeSummary = { v, sel: false }; }
          }
        }
        if (capeSummary) {
          const cv = capeSummary.v, anchor = capeSummary.sel ? (cv.remaining_coords[Math.floor((cv.remaining_coords.length || 1) / 2)] || [cv.lon, cv.lat]) : [18.4, -36.2];
          const mp = this.project(anchor[0], anchor[1]);
          if (mp.visible) this.labelJobs.push({ x: mp[0], y: mp[1], text: `CAPE +${cv.diversion_extra_days.toFixed(0)}d / +${Math.round(cv.diversion_extra_nm || 3400)}nm`, priority: capeSummary.sel ? 2 : 3, borderColor: colors.SLOWER, accentColor: colors.SLOWER, cardBorder: th.cardBorder, bgColor: th.panel, textColor: th.isLight ? th.text : "#FBBF24" });
        }
        if (global.CTMapExtras) global.CTMapExtras.drawTradeFlowPulses(ctx, this, vessels, this.pulseT, (v) => this._passesFilter(v), th.isLight);
      }
      for (const v of vessels) {
        if (!this._passesFilter(v)) continue;
        const dyn = global.CTSim.vesselDynamicPos(v, this.timeOffsetDays), vp = this.project(dyn.lon, dyn.lat);
        if (!vp.visible) continue;
        const [x, y] = vp, gp = this.project(dyn.expLon, dyn.expLat), [gx, gy] = gp;
        const color = colors[v.pace_status] || colors.ON_PACE, isSel = v.imo === this.selectedVesselImo;
        if (this.layers.tethers && gp.visible && Math.hypot(x - gx, y - gy) > 5 && Math.hypot(x - gx, y - gy) < this.w * 0.35) {
          ctx.save(); ctx.strokeStyle = color; ctx.lineWidth = isSel ? 2.2 : 1.6; ctx.setLineDash([4, 3]);
          ctx.beginPath(); ctx.moveTo(gx, gy); ctx.lineTo(x, y); ctx.stroke();
          ctx.setLineDash([]); ctx.strokeStyle = `${color}cc`; ctx.fillStyle = th.panel; ctx.lineWidth = 1.4;
          ctx.beginPath(); ctx.arc(gx, gy, 4.2, 0, Math.PI * 2); ctx.fill(); ctx.stroke(); ctx.restore();
        }
        if (v.silent_slip || v.pace_status === "SILENT_SLIP" || v.pace_status === "LAGGING") {
          ctx.strokeStyle = colors.LAGGING; ctx.globalAlpha = (th.isLight ? 0.2 : 0.25) + pulse * 0.48; ctx.lineWidth = 1.6;
          ctx.beginPath(); ctx.arc(x, y, 11 + pulse * 5.5, 0, Math.PI * 2); ctx.stroke(); ctx.globalAlpha = 1;
        }
        if (v.telemetry_mode === "STALE_DARK") { ctx.save(); ctx.strokeStyle = th.staleRing; ctx.setLineDash([3, 3]); ctx.lineWidth = 1.4; ctx.beginPath(); ctx.arc(x, y, 12, 0, Math.PI * 2); ctx.stroke(); ctx.restore(); }
        if (isSel) { ctx.strokeStyle = th.selRing; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, 14, 0, Math.PI * 2); ctx.stroke(); }
        let ang = ((dyn.cog - 90) * Math.PI) / 180;
        if (this.isGlobeMode()) {
          const rad = (dyn.cog * Math.PI) / 180, np = this.project(dyn.lon + (Math.sin(rad) * 0.4) / Math.max(0.25, Math.cos((dyn.lat * Math.PI) / 180)), dyn.lat + Math.cos(rad) * 0.4);
          if (np.visible && Math.hypot(np[0] - x, np[1] - y) > 0.05) ang = Math.atan2(np[1] - y, np[0] - x);
        }
        ctx.save(); ctx.translate(x, y); ctx.rotate(ang);
        ctx.strokeStyle = `${color}aa`; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(8, 0); ctx.lineTo(15 + Math.min(8, (v.sog_kn || 15) * 0.4), 0); ctx.stroke();
        ctx.fillStyle = color; ctx.strokeStyle = th.chevStroke; ctx.lineWidth = 1.1;
        ctx.beginPath(); ctx.moveTo(9, 0); ctx.lineTo(-6, -5.5); ctx.lineTo(-3, 0); ctx.lineTo(-6, 5.5); ctx.closePath();
        ctx.fill(); ctx.stroke(); ctx.restore();
        const d = v.worst_diff_vs_sys_days || 0, pill = `${v.container_count} CTN · ${d > 0 ? "+" : ""}${d.toFixed(1)}d${v.silent_slip ? " · SLIP" : ""}`;
        this.labelJobs.push({ x, y, text: pill, priority: isSel ? 1 : 2, borderColor: isSel ? th.selRing : color, accentColor: color, cardBorder: isSel ? th.selRing : th.cardBorder, bgColor: th.panel, textColor: th.isLight ? th.text : color });
        this.hitTargets.push({ type: "vessel", item: v, x, y, r: 18 });
      }
    }

    render() {
      const ctx = this.ctx, th = this._themeColors();
      this.hitTargets = []; this.labelJobs = [];
      ctx.save(); ctx.scale(this.dpr, this.dpr);
      this._drawBaseMap(ctx, th);
      if (!this.isGlobeMode() && this.layers.dayNight && global.CTMapExtras) global.CTMapExtras.drawDayNightTerminator(ctx, this, this.data, this.timeOffsetDays, th.isLight);
      if (this.data) {
        const pulse = (Math.sin(this.pulseT * 3.2) + 1) / 2;
        this._drawOverlays(ctx, th, pulse); this._drawVessels(ctx, th, pulse);
        if (global.CTMapExtras) global.CTMapExtras.flushDeclutteredLabels(ctx, this.labelJobs, this.w, this.h, th.isLight, this.canvas);
      }
      if (this.ruler.active && global.CTMapExtras) global.CTMapExtras.drawRulerOverlay(ctx, this, this.ruler, th.panel, th.isLight);
      ctx.restore();
    }

    _stepCamera(now) {
      if (!this.camAnim) return;
      const t = Math.max(0, Math.min(1, (now - this.camAnim.startMs) / this.camAnim.durationMs)), e = 1 - Math.pow(1 - t, 3);
      this.cam.lon = wrapLon(this.camAnim.from.lon + wrapLon(this.camAnim.to.lon - this.camAnim.from.lon) * e);
      this.cam.lat = this.camAnim.from.lat + (this.camAnim.to.lat - this.camAnim.from.lat) * e;
      this.cam.zoom = this.camAnim.from.zoom + (this.camAnim.to.zoom - this.camAnim.from.zoom) * e;
      if (t >= 1) { this.cam = { ...this.camAnim.to }; this.camAnim = null; }
    }

    _loop() {
      const now = performance.now();
      this.pulseT += Math.min(0.05, Math.max(0.004, (now - this.lastFrameMs) / 1000)) * 1.5;
      this.lastFrameMs = now; this._stepCamera(now); this.render();
      requestAnimationFrame(() => this._loop());
    }
  }

  const callActive = (fn, ...args) => (activeInstance && activeInstance[fn] ? activeInstance[fn](...args) : null);

  global.CTMap = {
    WorldMonitorMap, getInstance: () => activeInstance,
    flyTo: (lat, lon, zoom, ms) => callActive("flyTo", lat, lon, zoom, ms),
    flyToRegion: (key) => callActive("flyToRegion", key), zoomRegion: (key) => callActive("flyToRegion", key),
    zoomBy: (f) => callActive("zoomBy", f), setLayer: (n, on) => callActive("setLayer", n, on),
    toggleDayNight: (f) => callActive("toggleDayNight", f), toggleRuler: (f) => callActive("toggleRuler", f),
    isRulerActive: () => Boolean(callActive("isRulerActive")), toggleTour: (f) => callActive("toggleTour", f),
    isTourActive: () => Boolean(callActive("isTourActive")), nextTourStop: () => callActive("nextTourStop"),
    toggleGlobe: (f) => Boolean(callActive("toggleGlobe", f)), isGlobeMode: () => Boolean(callActive("isGlobeMode")),
    setProjection: (m) => callActive("setProjection", m), getProjection: () => callActive("getProjection") || "flat",
    screenToLonLat: (x, y) => callActive("screenToLonLat", x, y),
  };
})(window);
