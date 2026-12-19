/* WorldMonitor Tactical Map Extras — Nordic Editorial & Dark Atlas Helpers */
(function (global) {
  "use strict";

  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const fmtDelta = (d) => (d == null || Number.isNaN(Number(d)) ? "—" : `${Number(d) > 0 ? "+" : ""}${Number(d).toFixed(1)}d`);
  const isLightTheme = () => document.documentElement.getAttribute("data-theme") !== "dark";

  /* 1. Smart Screen-Space Label Collision Avoidance */
  const COMPASS = [[0, -1], [1, 0], [0.85, -0.75], [0.85, 0.75], [0, 1], [-1, 0], [-0.85, -0.75], [-0.85, 0.75]];

  function overlapArea(a, b, pad) {
    return Math.max(0, Math.min(a.x2 + pad, b.x2) - Math.max(a.x1 - pad, b.x1)) *
           Math.max(0, Math.min(a.y2 + pad, b.y2) - Math.max(a.y1 - pad, b.y1));
  }

  function drawPillBox(ctx, cx, cy, bw, bh, text, o) {
    const light = o.isLight !== undefined ? o.isLight : isLightTheme();
    const x = cx - bw / 2, y = cy - bh / 2;
    ctx.save();
    ctx.font = o.font || '600 10px "Helvetica Neue", "Inter", -apple-system, ui-sans-serif, sans-serif';
    if (light) { ctx.shadowColor = "rgba(29, 26, 23, 0.08)"; ctx.shadowBlur = 6; ctx.shadowOffsetY = 2; }
    ctx.fillStyle = o.bgColor || (light ? "#FFFFFF" : "#0d1524");
    ctx.strokeStyle = light ? (o.cardBorder || "#D8CFC4") : (o.borderColor || "#38BDF8");
    ctx.lineWidth = o.lineWidth || 1;
    ctx.beginPath(); ctx.roundRect(x, y, bw, bh, 4); ctx.fill();
    ctx.shadowColor = "transparent"; ctx.stroke();
    if (light && o.accentColor) {
      ctx.fillStyle = o.accentColor; ctx.beginPath(); ctx.arc(x + 7, cy, 2.6, 0, Math.PI * 2); ctx.fill();
    }
    ctx.fillStyle = light ? (o.textColor || "#1D1A17") : (o.textColor || "#e6f0ff");
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(text, light && o.accentColor ? cx + 4 : cx, cy + 0.5);
    ctx.restore();
  }

  function placeDeclutteredLabel(ctx, placedRects, anchorX, anchorY, text, priority, opts) {
    const o = opts || {}, bwB = o.boundsW || 1200, bhB = o.boundsH || 800;
    const light = o.isLight !== undefined ? o.isLight : isLightTheme();
    if (anchorX < -40 || anchorX > bwB + 40 || anchorY < -30 || anchorY > bhB + 30) return null;
    ctx.save();
    ctx.font = o.font || '600 10px "Helvetica Neue", "Inter", -apple-system, ui-sans-serif, sans-serif';
    const extraW = light && o.accentColor ? 18 : (o.padX || 11);
    const bw = Math.ceil(ctx.measureText(text).width + extraW), bh = o.height || 17;
    ctx.restore();

    const baseDx = bw / 2 + 12, baseDy = bh / 2 + 12, tiers = [1.0, 1.75, 2.5];
    let best = null, bestOv = Infinity;
    for (let t = 0; t < tiers.length && bestOv > 0; t++) {
      for (let d = 0; d < COMPASS.length; d++) {
        const [ux, uy] = COMPASS[d];
        const cx = anchorX + (ux ? ux * baseDx * tiers[t] : 0);
        const cy = anchorY + (uy ? uy * baseDy * tiers[t] : 0);
        const rect = { x1: cx - bw / 2, y1: cy - bh / 2, x2: cx + bw / 2, y2: cy + bh / 2 };
        if (rect.x1 < 6 || rect.x2 > bwB - 6 || rect.y1 < 8 || rect.y2 > bhB - 8) continue;
        let ov = 0, hitsHud = false;
        for (let i = 0; i < placedRects.length; i++) {
          const area = overlapArea(rect, placedRects[i], placedRects[i].hud ? 4 : 3);
          if (area > 0) { if (placedRects[i].hud) { hitsHud = true; break; } ov += area; }
        }
        if (hitsHud) continue;
        if (ov === 0) { best = { cx, cy, rect, nudged: !(t === 0 && d === 0) }; bestOv = 0; break; }
        if (ov < bestOv) { bestOv = ov; best = { cx, cy, rect, nudged: true }; }
      }
    }
    if (!best || (bestOv > 0 && priority >= 4)) return null;
    placedRects.push(best.rect);
    if (best.nudged && Math.hypot(best.cx - anchorX, best.cy - anchorY) > 18) {
      ctx.save(); ctx.strokeStyle = light ? "#9C9184" : (o.leaderColor || o.borderColor || "rgba(148,163,184,0.55)");
      ctx.globalAlpha = light ? 0.65 : 0.55; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(anchorX, anchorY); ctx.lineTo(best.cx, best.cy); ctx.stroke(); ctx.restore();
    }
    drawPillBox(ctx, best.cx, best.cy, bw, bh, text, o);
    return { placed: true, rect: best.rect, nudged: best.nudged };
  }

  function getHudExclusionRects(canvas, bw, bh) {
    const out = [], doc = global.document;
    if (canvas && canvas.getBoundingClientRect && doc && doc.querySelectorAll) {
      const cr = canvas.getBoundingClientRect();
      doc.querySelectorAll(".ct-hud-top-left,.ct-hud-top-right,.ct-hud-bottom,.ct-legend,.ct-inspector.open,#ct-tour-banner.visible,#ct-cursor-coords").forEach((el) => {
        const r = el.getBoundingClientRect();
        if (r.width > 4 && r.height > 4) out.push({ x1: r.left - cr.left - 4, y1: r.top - cr.top - 4, x2: r.right - cr.left + 4, y2: r.bottom - cr.top + 4, hud: true });
      });
    }
    if (!out.length) {
      out.push({ x1: 0, y1: 0, x2: Math.min(bw, 560), y2: 78, hud: true }, { x1: Math.max(0, bw - 440), y1: 0, x2: bw, y2: 72, hud: true }, { x1: 0, y1: Math.max(0, bh - 76), x2: bw, y2: bh, hud: true });
    }
    return out;
  }

  function flushDeclutteredLabels(ctx, jobs, boundsW, boundsH, isLight, canvas) {
    const light = isLight !== undefined ? isLight : isLightTheme();
    const placed = getHudExclusionRects(canvas, boundsW, boundsH);
    const sorted = jobs.slice().sort((a, b) => (a.priority || 5) - (b.priority || 5));
    for (let i = 0; i < sorted.length; i++) {
      const j = sorted[i];
      placeDeclutteredLabel(ctx, placed, j.x, j.y, j.text, j.priority || 5, {
        isLight: light, borderColor: j.borderColor, cardBorder: j.cardBorder, accentColor: j.accentColor || j.borderColor,
        bgColor: j.bgColor, textColor: j.textColor, lineWidth: j.priority === 1 ? 1.5 : 1, boundsW, boundsH,
      });
    }
    return placed.filter((r) => !r.hud).length;
  }

  /* 2. Real-Time Solar Day/Night Terminator Overlay */
  const getEffectiveUtcDate = (payload, dt) => {
    const ms = payload && payload.generated_at_utc ? Date.parse(payload.generated_at_utc) : Date.now();
    return new Date((Number.isFinite(ms) ? ms : Date.now()) + (Number(dt) || 0) * 86400000);
  };
  const toUtcDate = (v) => (v && typeof v.getUTCHours === "function" ? v : Number.isFinite(Date.parse(v)) ? new Date(Date.parse(v)) : new Date());

  function computeSubsolarPoint(utcDate) {
    const d = toUtcDate(utcDate), doy = (d.getTime() - Date.UTC(d.getUTCFullYear(), 0, 0)) / 86400000;
    const declDeg = -23.44 * Math.cos(((2 * Math.PI) / 365) * (doy + 10));
    let subLon = (12 - (d.getUTCHours() + d.getUTCMinutes() / 60 + d.getUTCSeconds() / 3600)) * 15;
    while (subLon > 180) subLon -= 360; while (subLon < -180) subLon += 360;
    return { lat: declDeg, lon: subLon, declRad: (declDeg * Math.PI) / 180, subLonRad: (subLon * Math.PI) / 180 };
  }

  function getPortLocalStatus(lon, utcDate) {
    const d = toUtcDate(utcDate), localH = ((d.getUTCHours() + d.getUTCMinutes() / 60 + Number(lon || 0) / 15) % 24 + 24) % 24;
    const isOpen = localH >= 6 && localH < 20;
    return { isOpen, label: isOpen ? "OPEN" : "NIGHT", localTimeStr: `${String(Math.floor(localH)).padStart(2, "0")}:${String(Math.floor((localH % 1) * 60)).padStart(2, "0")} LT` };
  }

  function drawDayNightTerminator(ctx, map, payload, timeOffsetDays, isLight) {
    const light = isLight !== undefined ? isLight : isLightTheme();
    const sun = computeSubsolarPoint(getEffectiveUtcDate(payload, timeOffsetDays));
    const tanD = Math.abs(Math.tan(sun.declRad)) < 1e-3 ? (sun.declRad >= 0 ? 1e-3 : -1e-3) : Math.tan(sun.declRad);
    const scale = (map.w * map.cam.zoom) / (2 * Math.PI), camMerc = global.CTSim.mercY(map.cam.lat);
    const poleY = map.h / 2 - (global.CTSim.mercY(sun.lat >= 0 ? -74 : 78) - camMerc) * scale;
    const pts = [];
    for (let deg = 0; deg <= 360; deg += 3) {
      let lon = map.cam.lon - 180 + deg;
      while (lon > 180) lon -= 360; while (lon < -180) lon += 360;
      const lat = Math.max(-74, Math.min(78, (Math.atan(-Math.cos((lon * Math.PI) / 180 - sun.subLonRad) / tanD) * 180) / Math.PI));
      pts.push([map.w / 2 + (((deg - 180) * Math.PI) / 180) * scale, map.h / 2 - (global.CTSim.mercY(lat) - camMerc) * scale]);
    }
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    ctx.lineTo(pts[pts.length - 1][0], poleY); ctx.lineTo(pts[0][0], poleY); ctx.closePath();
    ctx.fillStyle = light ? "rgba(38, 31, 24, 0.12)" : "rgba(2, 6, 18, 0.34)";
    ctx.fill();

    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    ctx.strokeStyle = light ? "rgba(166, 124, 82, 0.15)" : "rgba(245, 158, 11, 0.13)";
    ctx.lineWidth = 4.5; ctx.stroke();
    ctx.strokeStyle = light ? "rgba(166, 124, 82, 0.45)" : "rgba(251, 191, 36, 0.34)";
    ctx.lineWidth = 1.4; ctx.stroke();

    const [sx, sy] = map.project(sun.lon, sun.lat);
    if (sx >= -30 && sx <= map.w + 30 && sy >= -30 && sy <= map.h + 30) {
      const sg = ctx.createRadialGradient(sx, sy, 1, sx, sy, 16);
      sg.addColorStop(0, light ? "rgba(180, 130, 68, 0.34)" : "rgba(253, 224, 71, 0.55)");
      sg.addColorStop(1, "rgba(180, 130, 68, 0)");
      ctx.fillStyle = sg; ctx.beginPath(); ctx.arc(sx, sy, 16, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
  }

  /* 3. Animated Trade-Flow Energy Pulses & Rotating Typhoon Eye */
  function sampleRouteAt(coords, frac) {
    if (!coords || coords.length < 2) return null;
    const f = Math.max(0, Math.min(0.9999, frac)) * (coords.length - 1);
    const i = Math.floor(f), t = f - i, a = coords[i], b = coords[Math.min(coords.length - 1, i + 1)];
    return Math.abs(b[0] - a[0]) > 180 ? null : [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  }

  function drawTradeFlowPulses(ctx, map, vessels, pulseT, passesFilter, isLight) {
    const light = isLight !== undefined ? isLight : isLightTheme();
    const colors = global.CTSim.getPaceColors ? global.CTSim.getPaceColors(light) : global.CTSim.PACE_COLORS;
    ctx.save();
    for (let i = 0; i < vessels.length; i++) {
      const v = vessels[i];
      if (!passesFilter(v)) continue;
      const isFast = v.pace_status === "FASTER";
      const isWarn = v.silent_slip || v.pace_status === "SILENT_SLIP" || v.pace_status === "LAGGING";
      const speed = isFast ? 0.24 : isWarn ? 0.08 : (v.pace_status === "SLOWER" || v.diversion_extra_days > 0) ? 0.12 : 0.17;
      const col = colors[v.pace_status] || colors.ON_PACE, count = isFast ? 3 : 2;
      const tracks = [v.completed_coords, v.remaining_coords];
      for (let t = 0; t < tracks.length; t++) {
        const coords = tracks[t];
        if (!coords || coords.length < 2) continue;
        for (let k = 0; k < count; k++) {
          const frac = (pulseT * speed + k / count + i * 0.13 + t * 0.25) % 1;
          const pt = sampleRouteAt(coords, frac);
          if (!pt) continue;
          const [px, py] = map.project(pt[0], pt[1]);
          if (px < -10 || px > map.w + 10 || py < -10 || py > map.h + 10) continue;
          if (isFast) {
            const tail = sampleRouteAt(coords, Math.max(0, frac - 0.035));
            if (tail) {
              const [tx, ty] = map.project(tail[0], tail[1]);
              if (Math.hypot(px - tx, py - ty) < 80) {
                ctx.strokeStyle = col; ctx.globalAlpha = light ? 0.52 : 0.65; ctx.lineWidth = 2.0;
                ctx.beginPath(); ctx.moveTo(tx, ty); ctx.lineTo(px, py); ctx.stroke();
              }
            }
          }
          const glowR = isWarn ? 5.0 + Math.sin(pulseT * 5 + k) * 1.5 : isFast ? 4.2 : 3.6;
          ctx.fillStyle = col; ctx.globalAlpha = light ? 0.2 : (isWarn ? 0.35 : 0.26);
          ctx.beginPath(); ctx.arc(px, py, glowR, 0, Math.PI * 2); ctx.fill();
          ctx.globalAlpha = light ? 0.85 : 0.92;
          ctx.beginPath(); ctx.arc(px, py, isFast ? 2.1 : 1.8, 0, Math.PI * 2); ctx.fill();
        }
      }
    }
    ctx.restore();
  }

  function drawTyphoonOverlay(ctx, map, w, pulse, pulseT, isLight) {
    const light = isLight !== undefined ? isLight : isLightTheme();
    const [x, y] = map.project(w.lon, w.lat), r = Math.max(18, (w.radius_km / 28) * map.cam.zoom);
    const isTyp = Boolean(w.is_typhoon || w.severity === "EXTREME" || /typhoon|cyclone|hurricane/i.test(w.name || ""));
    ctx.save();
    if (isTyp && w.track_coords && w.track_coords.length > 1) {
      const proj = w.track_coords.map((c) => map.project(c[0], c[1]));
      ctx.strokeStyle = light ? "rgba(143, 90, 110, 0.55)" : "rgba(232,121,249,0.55)";
      ctx.lineWidth = 1.5; ctx.setLineDash([5, 4]);
      ctx.beginPath(); proj.forEach((p, i) => (i === 0 ? ctx.moveTo(p[0], p[1]) : ctx.lineTo(p[0], p[1]))); ctx.stroke();
      ctx.setLineDash([]);
      proj.forEach((p, i) => { ctx.fillStyle = light ? "rgba(143, 90, 110, 0.1)" : "rgba(217,70,239,0.11)"; ctx.beginPath(); ctx.arc(p[0], p[1], 6 + i * 5.5, 0, Math.PI * 2); ctx.fill(); });
    }
    const grad = ctx.createRadialGradient(x, y, 2, x, y, r);
    grad.addColorStop(0, light ? (isTyp ? "rgba(143,90,110,0.34)" : "rgba(126,107,143,0.28)") : (isTyp ? "rgba(232,121,249,0.52)" : "rgba(167,139,250,0.42)"));
    grad.addColorStop(0.55, light ? "rgba(126,107,143,0.14)" : "rgba(168,85,247,0.2)");
    grad.addColorStop(1, "rgba(126,107,143,0.01)");
    ctx.fillStyle = grad; ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
    if (isTyp) {
      ctx.save(); ctx.translate(x, y); ctx.rotate(-pulseT * 1.6);
      ctx.strokeStyle = light ? "rgba(143, 90, 110, 0.68)" : "rgba(240,171,252,0.72)"; ctx.lineWidth = 1.5;
      for (let arm = 0; arm < 4; arm++) {
        ctx.beginPath();
        for (let s = 0; s <= 16; s++) {
          const f = s / 16, a = (arm * Math.PI) / 2 + f * 2.1, rad = 4.5 + f * (r * 0.82);
          if (s === 0) ctx.moveTo(Math.cos(a) * rad, Math.sin(a) * rad); else ctx.lineTo(Math.cos(a) * rad, Math.sin(a) * rad);
        }
        ctx.stroke();
      }
      ctx.fillStyle = light ? "#FAF8F5" : "#060b14"; ctx.strokeStyle = light ? "#8F5A6E" : "#f5d0fe"; ctx.lineWidth = 1.8;
      ctx.beginPath(); ctx.arc(0, 0, 4.4, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.restore();
    }
    ctx.strokeStyle = light ? (isTyp ? "rgba(143,90,110,0.7)" : "rgba(126,107,143,0.6)") : (isTyp ? "rgba(232,121,249,0.82)" : "rgba(167,139,250,0.75)");
    ctx.setLineDash([4, 3]); ctx.lineWidth = 1.25;
    ctx.beginPath(); ctx.arc(x, y, r * (0.68 + pulse * 0.18), 0, Math.PI * 2); ctx.stroke();
    ctx.setLineDash([]); ctx.restore();
    return { x, y, r };
  }

  /* 4. Interactive Geodesic Nautical-Mile & Steaming-ETA Ruler */
  function drawRulerOverlay(ctx, map, ruler, panelBg, isLight) {
    if (!ruler || !ruler.active) return;
    const light = isLight !== undefined ? isLight : isLightTheme();
    const p1 = ruler.p1, p2 = ruler.p2 || ruler.hover;
    const lineCol = light ? "#4A6572" : "#38BDF8";
    const haloCol = light ? "rgba(140,109,79,0.22)" : "rgba(56,189,248,0.28)";
    ctx.save();
    if (p1 && p2) {
      const geo = global.CTSim.geodesicPoints(p1[0], p1[1], p2[0], p2[1], 40);
      const drawGeo = (color, width, dash) => {
        ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash || []);
        ctx.beginPath();
        let prevX = null;
        for (let i = 0; i < geo.length; i++) {
          const pr = map.project(geo[i][0], geo[i][1]);
          if (pr.visible === false) { prevX = null; continue; }
          const [gx, gy] = pr;
          if (prevX === null || Math.abs(gx - prevX) > map.w * 0.45) ctx.moveTo(gx, gy); else ctx.lineTo(gx, gy);
          prevX = gx;
        }
        ctx.stroke();
      };
      drawGeo(haloCol, 5.5, []); drawGeo(lineCol, 2.0, ruler.p2 ? [] : [6, 4]); ctx.setLineDash([]);
      const nm = global.CTSim.haversineNm(p1[0], p1[1], p2[0], p2[1]);
      const mid = geo[Math.floor(geo.length / 2)], mpr = map.project(mid[0], mid[1]);
      if (mpr.visible !== false) {
        const [mx, my] = mpr;
        const label = `${Math.round(nm).toLocaleString()} NM · 14kn ${(nm / 336).toFixed(1)}d | 17kn ${(nm / 408).toFixed(1)}d | 20kn ${(nm / 480).toFixed(1)}d`;
        ctx.font = '600 10.5px "JetBrains Mono", ui-monospace, monospace';
        const bw = Math.ceil(ctx.measureText(label).width + 20);
        drawPillBox(ctx, Math.max(bw / 2 + 8, Math.min(map.w - bw / 2 - 8, mx)), Math.max(22, my - 16), bw, 22, label, {
          isLight: light, borderColor: lineCol, cardBorder: "#C8BEB0", accentColor: lineCol,
          bgColor: panelBg || (light ? "#FFFFFF" : "#0d1524"), textColor: light ? "#1D1A17" : "#7dd3fc",
          lineWidth: 1.3, font: '600 10.5px "JetBrains Mono", ui-monospace, monospace',
        });
      }
    }
    const drawPin = (pt, tag) => {
      if (!pt) return;
      const pr = map.project(pt[0], pt[1]);
      if (pr.visible === false) return;
      const [px, py] = pr;
      ctx.fillStyle = lineCol; ctx.strokeStyle = light ? "#FAF8F5" : "#040811"; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(px, py, 5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.strokeStyle = light ? "rgba(74,101,114,0.5)" : "rgba(56,189,248,0.65)"; ctx.beginPath(); ctx.arc(px, py, 9, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = light ? "#1D1A17" : "#e0f2fe"; ctx.font = '700 9px "JetBrains Mono", monospace'; ctx.fillText(tag, px + 9, py - 6);
    };
    drawPin(p1, "A"); if (ruler.p2) drawPin(ruler.p2, "B");
    ctx.restore();
  }

  /* 5. Live Cursor Readout, Tactical Hover Tooltip & Tour Banner */
  function updateCursorCoords(lon, lat, zoom) {
    const el = document.getElementById("ct-cursor-coords");
    if (!el || !Number.isFinite(lon) || !Number.isFinite(lat)) return;
    const latS = Math.abs(lat).toFixed(1).padStart(4, "0"), lonS = Math.abs(lon).toFixed(1).padStart(5, "0");
    el.textContent = `${latS}°${lat >= 0 ? "N" : "S"} ${lonS}°${lon >= 0 ? "E" : "W"} · Z ${Number(zoom || 1).toFixed(1)}x`;
  }

  function renderHoverTooltip(hit, clientX, clientY, payload, timeOffsetDays) {
    const el = document.getElementById("ct-map-tooltip") || document.getElementById("ct-tooltip");
    if (!el) return;
    if (!hit) { el.classList.remove("visible"); el.style.display = "none"; return; }
    const light = isLightTheme(), utcDate = getEffectiveUtcDate(payload, timeOffsetDays);
    const pacePal = global.CTSim && global.CTSim.getPaceColors ? global.CTSim.getPaceColors(light) : { ON_PACE: "#4A6572" };
    let html = "";
    if (hit.type === "vessel") {
      const v = hit.item, col = pacePal[v.pace_status] || pacePal.ON_PACE, pace = v.silent_slip ? "SILENT SLIP" : String(v.pace_status || "ON_PACE").replace("_", " ");
      html = `<div class="ct-tt-head mono"><strong>${esc(v.vessel_name)}</strong> <span style="opacity:.65">IMO ${esc(v.imo)}</span></div><div class="ct-tt-row mono"><span>${esc(v.carrier_scac)} · ${esc(v.pol_locode)} → ${esc(v.pod_locode)}</span><span style="color:${col};font-weight:700">${esc(pace)} ${fmtDelta(v.worst_diff_vs_sys_days)}</span></div><div class="ct-tt-row mono">SOG <strong>${Number(v.sog_kn || 0).toFixed(1)} kn</strong> vs Exp ${Number(v.expected_sog_kn || 17).toFixed(1)} kn · <strong>${v.container_count} CTN</strong></div>${v._scenario_note ? `<div class="ct-tt-note">${esc(v._scenario_note)}</div>` : ""}`;
    } else if (hit.type === "port") {
      const p = hit.item, loc = getPortLocalStatus(p.lon, utcDate), openCol = light ? (loc.isOpen ? "#2D6A4F" : "#8E847A") : (loc.isOpen ? "#10B981" : "#94A3B8");
      html = `<div class="ct-tt-head mono"><strong>${esc(p.locode)}</strong> ${esc(p.name)} <span style="color:${openCol};font-weight:700">● ${loc.label}</span></div><div class="ct-tt-row mono">Wait <strong>${Number(p.anchorage_wait_days || 0).toFixed(1)}d</strong> · ${p.vessels_waiting || 0} ships · Dwell ${Number(p.pod_dwell_days || 0).toFixed(1)}d</div><div class="ct-tt-row mono">Trend: <strong>${esc(p.trend || "STABLE")}</strong> · Local ${loc.localTimeStr}</div>`;
    } else if (hit.type === "chokepoint") {
      const cp = hit.item, pct = cp.transit_change_pct > 0 ? `+${Math.round(cp.transit_change_pct)}%` : `${Math.round(cp.transit_change_pct || 0)}%`;
      html = `<div class="ct-tt-head"><strong>${esc(cp.name)}</strong> <span class="mono">(${esc(cp.status)})</span></div><div class="ct-tt-row mono">Disruption <strong>${Math.round(cp.disruption_score || 0)}/100</strong> · Transit ${pct} · +${Number(cp.avg_delay_days || 0).toFixed(1)}d</div>${cp.summary ? `<div class="ct-tt-note">${esc(cp.summary)}</div>` : ""}`;
    } else if (hit.type === "storm") {
      const w = hit.item;
      html = `<div class="ct-tt-head"><strong>🌀 ${esc(w.name)}</strong> <span class="mono">(${esc(w.severity || "ALERT")})</span></div><div class="ct-tt-row mono">Max Wind <strong>${Math.round(w.max_wind_kn || 0)} kt</strong> · Wave <strong>${Number(w.max_wave_m || 0).toFixed(1)} m</strong> · R ${Math.round(w.radius_km || 0)} km</div>${w.summary ? `<div class="ct-tt-note">${esc(w.summary)}</div>` : ""}`;
    }
    el.innerHTML = html; el.style.display = "block"; el.classList.add("visible");
    const tw = Math.min(320, el.offsetWidth || 270), th = el.offsetHeight || 96;
    el.style.left = `${Math.max(8, Math.min(window.innerWidth - tw - 12, clientX + 14))}px`;
    el.style.top = `${Math.max(8, Math.min(window.innerHeight - th - 12, clientY + 14))}px`;
  }

  function renderTourBanner(stop, index, total, active) {
    const el = document.getElementById("ct-tour-banner");
    if (!el) return;
    if (!active || !stop) { el.classList.remove("visible"); el.style.display = "none"; return; }
    const col = isLightTheme() ? "#8C6D4F" : "#38BDF8";
    el.innerHTML = `<span class="mono" style="color:${col};font-weight:700">📺 TOUR ${index + 1}/${total}</span>` +
      `<strong>${esc(stop.title)}</strong><span style="opacity:.78">${esc(stop.subtitle)}</span>`;
    el.style.display = "flex"; el.classList.add("visible");
  }

  function drawBaseMap(ctx, map, th) {
    ctx.fillStyle = th.ocean; ctx.fillRect(0, 0, map.w, map.h);
    ctx.strokeStyle = th.grid; ctx.lineWidth = 1;
    for (let lon = -180; lon <= 180; lon += 20) { const [x] = map.project(lon, 0); if (x >= 0 && x <= map.w) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, map.h); ctx.stroke(); } }
    for (let lat = -60; lat <= 70; lat += 20) { const [, y] = map.project(0, lat); if (y >= 0 && y <= map.h) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(map.w, y); ctx.stroke(); } }
    ctx.fillStyle = th.land; ctx.strokeStyle = th.landStroke; ctx.lineWidth = th.isLight ? 1.0 : 0.85;
    for (const feat of map.coastlines.features || []) {
      const g = feat.geometry, polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
      for (const poly of polys) for (const ring of poly) {
        ctx.beginPath(); let prevX = null, wrapSkip = false;
        for (let i = 0; i < ring.length; i++) {
          const [x, y] = map.project(ring[i][0], ring[i][1]);
          if (i === 0) ctx.moveTo(x, y); else { if (Math.abs(x - prevX) > map.w * 0.45) wrapSkip = true; ctx.lineTo(x, y); }
          prevX = x;
        }
        if (!wrapSkip) { ctx.closePath(); ctx.fill(); ctx.stroke(); }
      }
    }
  }

  global.CTMapExtras = {
    drawBaseMap, placeDeclutteredLabel, flushDeclutteredLabels, getEffectiveUtcDate, computeSubsolarPoint,
    getPortLocalStatus, drawDayNightTerminator, drawTradeFlowPulses, drawTyphoonOverlay,
    drawRulerOverlay, updateCursorCoords, renderHoverTooltip, renderTourBanner,
  };
})(window);
