/* WorldMonitor 3D Orthographic Globe Engine — Pure Math Canvas (Zero-CDN, Zero-WebGL, 60fps) */
(function (global) {
  "use strict";

  const DEG = Math.PI / 180, RAD = 180 / Math.PI;
  const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
  const normLon = (lon) => { let x = ((Number(lon) || 0) + 180) % 360; if (x < 0) x += 360; return x === 0 && lon > 0 ? 180 : x - 180; };

  function getView(view) {
    const v = view || {};
    return {
      centerLon: Number(v.centerLon !== undefined ? v.centerLon : v.lon) || 0,
      centerLat: clamp(Number(v.centerLat !== undefined ? v.centerLat : v.lat) || 0, -89.5, 89.5),
      zoom: clamp(Number(v.zoom) || 1, 0.7, 4.0),
    };
  }

  function getRadius(view, w, h) { return Math.min(w || 600, h || 400) * 0.43 * getView(view).zoom; }

  function makeBasis(v) {
    const lam0 = v.centerLon * DEG, phi0 = v.centerLat * DEG;
    return { lam0, phi0, cosLam0: Math.cos(lam0), sinLam0: Math.sin(lam0), cosPhi0: Math.cos(phi0), sinPhi0: Math.sin(phi0) };
  }

  function toUnit3D(lon, lat) {
    const lam = lon * DEG, phi = lat * DEG, cp = Math.cos(phi);
    return [cp * Math.cos(lam), cp * Math.sin(lam), Math.sin(phi)];
  }

  function rotateVec(ux, uy, uz, b) {
    const cLon = b.cosLam0 * ux + b.sinLam0 * uy;
    return [-b.sinLam0 * ux + b.cosLam0 * uy, b.cosPhi0 * uz - b.sinPhi0 * cLon, b.sinPhi0 * uz + b.cosPhi0 * cLon];
  }

  function project(lon, lat, view, w, h) {
    const v = getView(view), lam = (Number(lon) || 0) * DEG, phi = (Number(lat) || 0) * DEG;
    const dLam = lam - v.centerLon * DEG, phi0 = v.centerLat * DEG;
    const cosPhi = Math.cos(phi), sinPhi = Math.sin(phi), cosPhi0 = Math.cos(phi0), sinPhi0 = Math.sin(phi0);
    const sx = cosPhi * Math.sin(dLam);
    const sy = cosPhi0 * sinPhi - sinPhi0 * cosPhi * Math.cos(dLam);
    const sz = sinPhi0 * sinPhi + cosPhi0 * cosPhi * Math.cos(dLam);
    const R = getRadius(v, w, h);
    return { x: w / 2 + sx * R, y: h / 2 - sy * R, visible: sz >= -0.02, z: sz };
  }

  function unproject(x, y, view, w, h) {
    const v = getView(view), R = getRadius(v, w, h);
    if (R <= 0) return null;
    const nx = (x - w / 2) / R, ny = (h / 2 - y) / R, rho2 = nx * nx + ny * ny;
    if (rho2 > 1) return null;
    const sz = Math.sqrt(Math.max(0, 1 - rho2)), phi0 = v.centerLat * DEG;
    const cosPhi0 = Math.cos(phi0), sinPhi0 = Math.sin(phi0);
    const lat = Math.asin(clamp(ny * cosPhi0 + sz * sinPhi0, -1, 1)) * RAD;
    const lam = v.centerLon * DEG + Math.atan2(nx, cosPhi0 * sz - sinPhi0 * ny);
    return { lon: normLon(lam * RAD), lat: clamp(lat, -90, 90) };
  }

  const ringCache = new WeakMap();
  function getCachedRings(coastlines) {
    if (!coastlines || typeof coastlines !== "object") return [];
    const hit = ringCache.get(coastlines);
    if (hit) return hit;
    const out = [];
    for (const feat of coastlines.features || []) {
      const g = feat && feat.geometry;
      if (!g) continue;
      const polys = g.type === "Polygon" ? [g.coordinates] : g.type === "MultiPolygon" ? g.coordinates : [];
      for (const poly of polys) for (const ring of poly) {
        if (!ring || ring.length < 3) continue;
        const arr = new Float32Array(ring.length * 3);
        for (let i = 0; i < ring.length; i++) {
          const u = toUnit3D(ring[i][0], ring[i][1]);
          arr[i * 3] = u[0]; arr[i * 3 + 1] = u[1]; arr[i * 3 + 2] = u[2];
        }
        out.push(arr);
      }
    }
    ringCache.set(coastlines, out);
    return out;
  }

  function computeSunVector(view, timeOffsetDays, baseIso) {
    const baseMs = baseIso ? Date.parse(baseIso) : Date.now();
    const d = new Date((Number.isFinite(baseMs) ? baseMs : Date.now()) + (Number(timeOffsetDays) || 0) * 86400000);
    let sun;
    if (global.CTMapExtras && global.CTMapExtras.computeSubsolarPoint) {
      sun = global.CTMapExtras.computeSubsolarPoint(d);
    } else {
      const doy = (d.getTime() - Date.UTC(d.getUTCFullYear(), 0, 0)) / 86400000;
      const hrs = d.getUTCHours() + d.getUTCMinutes() / 60 + d.getUTCSeconds() / 3600;
      sun = { lat: -23.44 * Math.cos(((2 * Math.PI) / 365) * (doy + 10)), lon: normLon((12 - hrs) * 15) };
    }
    const b = makeBasis(getView(view)), u = toUnit3D(sun.lon, sun.lat), r = rotateVec(u[0], u[1], u[2], b);
    return { x: r[0], y: r[1], z: r[2], subLat: sun.lat, subLon: sun.lon };
  }

  function horizonScreen(ax, ay, az, bx, by, bz, cx, cy, R) {
    const t = az / (az - bz), ix = ax + (bx - ax) * t, iy = ay + (by - ay) * t, l = Math.hypot(ix, iy) || 1;
    return [cx + (ix / l) * R, cy - (iy / l) * R];
  }

  function drawGraticule(ctx, b, cx, cy, R, isLight) {
    const strokeCurve = (fn, steps) => {
      ctx.beginPath();
      let open = false, px = 0, py = 0, pz = -1;
      for (let i = 0; i <= steps; i++) {
        const [lon, lat] = fn(i / steps), u = toUnit3D(lon, lat), [sx, sy, sz] = rotateVec(u[0], u[1], u[2], b);
        if (sz >= 0) {
          if (!open && i > 0 && pz < 0) {
            const [ix, iy] = horizonScreen(px, py, pz, sx, sy, sz, cx, cy, R);
            ctx.moveTo(ix, iy); ctx.lineTo(cx + sx * R, cy - sy * R);
          } else if (!open) ctx.moveTo(cx + sx * R, cy - sy * R);
          else ctx.lineTo(cx + sx * R, cy - sy * R);
          open = true;
        } else if (open) {
          const [ix, iy] = horizonScreen(px, py, pz, sx, sy, sz, cx, cy, R);
          ctx.lineTo(ix, iy); open = false;
        }
        px = sx; py = sy; pz = sz;
      }
      ctx.stroke();
    };
    ctx.save();
    ctx.strokeStyle = isLight ? "rgba(130, 118, 104, 0.16)" : "rgba(56, 189, 248, 0.10)";
    ctx.lineWidth = 0.85;
    for (let lon = -180; lon < 180; lon += 30) strokeCurve((t) => [lon, -85 + t * 170], 48);
    for (let lat = -60; lat <= 60; lat += 30) {
      ctx.strokeStyle = lat === 0
        ? (isLight ? "rgba(140, 109, 79, 0.24)" : "rgba(56, 189, 248, 0.18)")
        : (isLight ? "rgba(130, 118, 104, 0.16)" : "rgba(56, 189, 248, 0.10)");
      strokeCurve((t) => [-180 + t * 360, lat], 72);
    }
    ctx.restore();
  }

  function drawCoastlines(ctx, rings, b, cx, cy, R, isLight) {
    ctx.save();
    ctx.fillStyle = isLight ? "#FAF8F5" : "#132036";
    ctx.strokeStyle = isLight ? "#BEB4A6" : "rgba(56, 189, 248, 0.34)";
    ctx.lineWidth = isLight ? 0.95 : 0.85;
    ctx.lineJoin = "round";
    const rim = (sx, sy) => { const l = Math.hypot(sx, sy) || 1; return [cx + (sx / l) * (R + 1), cy - (sy / l) * (R + 1)]; };

    for (let r = 0; r < rings.length; r++) {
      const arr = rings[r], n = arr.length / 3;
      let vis = 0;
      const sxA = new Float32Array(n), syA = new Float32Array(n), szA = new Float32Array(n);
      for (let i = 0; i < n; i++) {
        const ux = arr[i * 3], uy = arr[i * 3 + 1], uz = arr[i * 3 + 2];
        const cLon = b.cosLam0 * ux + b.sinLam0 * uy;
        sxA[i] = -b.sinLam0 * ux + b.cosLam0 * uy;
        syA[i] = b.cosPhi0 * uz - b.sinPhi0 * cLon;
        szA[i] = b.sinPhi0 * uz + b.cosPhi0 * cLon;
        if (szA[i] >= 0) vis++;
      }
      if (vis === 0) continue;
      if (vis === n) {
        ctx.beginPath(); ctx.moveTo(cx + sxA[0] * R, cy - syA[0] * R);
        for (let i = 1; i < n; i++) ctx.lineTo(cx + sxA[i] * R, cy - syA[i] * R);
        ctx.closePath(); ctx.fill(); ctx.stroke();
        continue;
      }
      ctx.beginPath();
      for (let i = 0; i < n; i++) {
        const j = (i + 1) % n, ax = sxA[i], ay = syA[i], az = szA[i], bx = sxA[j], by = syA[j], bz = szA[j];
        const pt = az >= 0 ? [cx + ax * R, cy - ay * R] : rim(ax, ay);
        if (i === 0) ctx.moveTo(pt[0], pt[1]); else ctx.lineTo(pt[0], pt[1]);
        if ((az >= 0 && bz < 0) || (az < 0 && bz >= 0)) {
          const [ix, iy] = horizonScreen(ax, ay, az, bx, by, bz, cx, cy, R + 1);
          ctx.lineTo(ix, iy);
        }
      }
      ctx.closePath(); ctx.fill();

      ctx.beginPath();
      let pen = false;
      for (let i = 0; i < n; i++) {
        const j = (i + 1) % n, ax = sxA[i], ay = syA[i], az = szA[i], bx = sxA[j], by = syA[j], bz = szA[j];
        if (az >= 0 && bz >= 0) {
          if (!pen) { ctx.moveTo(cx + ax * R, cy - ay * R); pen = true; }
          ctx.lineTo(cx + bx * R, cy - by * R);
        } else if (az >= 0 && bz < 0) {
          const [ix, iy] = horizonScreen(ax, ay, az, bx, by, bz, cx, cy, R);
          if (!pen) ctx.moveTo(cx + ax * R, cy - ay * R);
          ctx.lineTo(ix, iy); pen = false;
        } else if (az < 0 && bz >= 0) {
          const [ix, iy] = horizonScreen(ax, ay, az, bx, by, bz, cx, cy, R);
          ctx.moveTo(ix, iy); ctx.lineTo(cx + bx * R, cy - by * R); pen = true;
        } else pen = false;
      }
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawTerminator3D(ctx, v, cx, cy, R, isLight, timeOffsetDays, baseIso) {
    const sun = computeSunVector(v, timeOffsetDays, baseIso), len = Math.hypot(sun.x, sun.y);
    ctx.save();
    if (len < 1e-4) {
      if (sun.z < 0) {
        ctx.fillStyle = isLight ? "rgba(38, 31, 24, 0.14)" : "rgba(2, 6, 18, 0.44)";
        ctx.beginPath(); ctx.arc(cx, cy, R + 1, 0, Math.PI * 2); ctx.fill();
      }
      ctx.restore(); return;
    }
    const ux = -sun.y / len, uy = sun.x / len, vx = (-sun.x * sun.z) / len, vy = (-sun.y * sun.z) / len;
    const pts = [];
    for (let i = 0; i <= 64; i++) {
      const th = (i / 64) * Math.PI, ct = Math.cos(th), st = Math.sin(th);
      pts.push([cx + (ct * ux + st * vx) * R, cy - (ct * uy + st * vy) * R]);
    }
    ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    ctx.arc(cx, cy, R + 1, Math.atan2(uy, -ux), Math.atan2(-uy, ux), false);
    ctx.closePath();
    ctx.fillStyle = isLight ? "rgba(38, 31, 24, 0.14)" : "rgba(2, 6, 18, 0.44)"; ctx.fill();

    ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    ctx.strokeStyle = isLight ? "rgba(166, 124, 82, 0.18)" : "rgba(245, 158, 11, 0.16)";
    ctx.lineWidth = 5.0; ctx.stroke();
    ctx.strokeStyle = isLight ? "rgba(166, 124, 82, 0.48)" : "rgba(251, 191, 36, 0.42)";
    ctx.lineWidth = 1.4; ctx.stroke();

    if (sun.z > 0.04) {
      const sx = cx + sun.x * R, sy = cy - sun.y * R, sr = Math.min(34, R * 0.14);
      const sg = ctx.createRadialGradient(sx, sy, 2, sx, sy, sr);
      sg.addColorStop(0, isLight ? "rgba(180, 130, 68, 0.24)" : "rgba(253, 224, 71, 0.42)");
      sg.addColorStop(1, "rgba(180, 130, 68, 0)");
      ctx.fillStyle = sg; ctx.beginPath(); ctx.arc(sx, sy, sr, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
  }

  function drawGlobeBase(ctx, coastlines, view, w, h, isLight, timeOffsetDays, baseIso, dayNightOn) {
    const light = isLight !== false, v = getView(view), b = makeBasis(v);
    const cx = w / 2, cy = h / 2, R = getRadius(v, w, h);

    ctx.save();
    ctx.fillStyle = light ? "#F2EEE8" : "#040811";
    ctx.fillRect(0, 0, w, h);

    if (!light) {
      ctx.fillStyle = "rgba(186, 230, 253, 0.24)";
      for (let i = 0; i < 44; i++) {
        const sx = (((i * 197 + 31) % 997) / 997) * w, sy = (((i * 353 + 73) % 991) / 991) * h;
        if (Math.hypot(sx - cx, sy - cy) > R * 1.04) ctx.fillRect(sx, sy, i % 3 === 0 ? 1.5 : 1, i % 3 === 0 ? 1.5 : 1);
      }
      const halo = ctx.createRadialGradient(cx, cy, R * 0.96, cx, cy, R * 1.12);
      halo.addColorStop(0, "rgba(56, 189, 248, 0.22)"); halo.addColorStop(0.5, "rgba(56, 189, 248, 0.06)"); halo.addColorStop(1, "rgba(56, 189, 248, 0)");
      ctx.fillStyle = halo; ctx.beginPath(); ctx.arc(cx, cy, R * 1.12, 0, Math.PI * 2); ctx.fill();
    } else {
      const sh = ctx.createRadialGradient(cx + R * 0.03, cy + R * 0.05, R * 0.82, cx + R * 0.03, cy + R * 0.05, R * 1.12);
      sh.addColorStop(0, "rgba(29, 26, 23, 0.10)"); sh.addColorStop(0.65, "rgba(29, 26, 23, 0.05)"); sh.addColorStop(1, "rgba(29, 26, 23, 0)");
      ctx.fillStyle = sh; ctx.beginPath(); ctx.arc(cx + R * 0.03, cy + R * 0.05, R * 1.12, 0, Math.PI * 2); ctx.fill();
    }

    ctx.save();
    ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.clip();
    const ocean = ctx.createRadialGradient(cx - R * 0.26, cy - R * 0.26, R * 0.08, cx, cy, R * 1.06);
    ocean.addColorStop(0, light ? "#F6F3ED" : "#0E1A2E");
    ocean.addColorStop(0.68, light ? "#EDE8DF" : "#091222");
    ocean.addColorStop(1, light ? "#E4DED4" : "#060C18");
    ctx.fillStyle = ocean; ctx.fillRect(cx - R - 2, cy - R - 2, R * 2 + 4, R * 2 + 4);

    drawGraticule(ctx, b, cx, cy, R, light);
    drawCoastlines(ctx, getCachedRings(coastlines), b, cx, cy, R, light);
    if (dayNightOn !== false) drawTerminator3D(ctx, v, cx, cy, R, light, timeOffsetDays, baseIso);

    const limb = ctx.createRadialGradient(cx, cy, R * 0.78, cx, cy, R);
    limb.addColorStop(0, "rgba(0,0,0,0)");
    limb.addColorStop(1, light ? "rgba(29, 26, 23, 0.06)" : "rgba(56, 189, 248, 0.14)");
    ctx.fillStyle = limb; ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.fill();
    ctx.restore();

    ctx.strokeStyle = light ? "#C8BEB0" : "rgba(56, 189, 248, 0.52)";
    ctx.lineWidth = light ? 1.2 : 1.3;
    ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.stroke();
    ctx.restore();
  }

  function drawElevatedArc(ctx, coords, view, w, h, style) {
    if (!coords || coords.length < 2) return;
    const v = getView(view), b = makeBasis(v), cx = w / 2, cy = h / 2, R = getRadius(v, w, h);
    const st = typeof style === "string" ? { strokeStyle: style } : (style || {});
    const raw = coords.map((c) => toUnit3D(c[0], c[1])), dense = [raw[0]];
    let totalAng = 0;
    for (let i = 0; i < raw.length - 1; i++) {
      const a = raw[i], c = raw[i + 1];
      const ang = Math.acos(clamp(a[0] * c[0] + a[1] * c[1] + a[2] * c[2], -1, 1));
      totalAng += ang;
      const steps = Math.max(1, Math.min(20, Math.ceil(ang / (3.5 * DEG))));
      for (let s = 1; s <= steps; s++) {
        const f = s / steps, x = a[0] + (c[0] - a[0]) * f, y = a[1] + (c[1] - a[1]) * f, z = a[2] + (c[2] - a[2]) * f;
        const l = Math.hypot(x, y, z) || 1;
        dense.push([x / l, y / l, z / l]);
      }
    }
    const maxLift = st.maxLift !== undefined ? st.maxLift : clamp(totalAng * 0.024, 0.01, 0.048), n = dense.length;
    ctx.save();
    ctx.strokeStyle = st.strokeStyle || "#4A6572"; ctx.lineWidth = st.lineWidth || 1.5;
    if (st.alpha !== undefined) ctx.globalAlpha = st.alpha;
    ctx.setLineDash(st.dash || []); ctx.lineCap = "round"; ctx.beginPath();

    let pen = false, pSx = 0, pSy = 0, pSz = -1, pLift = 1;
    for (let i = 0; i < n; i++) {
      const u = dense[i], [sx, sy, sz] = rotateVec(u[0], u[1], u[2], b);
      const lift = 1 + maxLift * Math.sin(Math.PI * (n > 1 ? i / (n - 1) : 0));
      if (sz >= 0) {
        if (!pen && i > 0 && pSz < 0) {
          const f = -pSz / (sz - pSz), il = pLift + (lift - pLift) * f;
          ctx.moveTo(cx + (pSx + (sx - pSx) * f) * il * R, cy - (pSy + (sy - pSy) * f) * il * R);
          ctx.lineTo(cx + sx * lift * R, cy - sy * lift * R);
        } else if (!pen) ctx.moveTo(cx + sx * lift * R, cy - sy * lift * R);
        else ctx.lineTo(cx + sx * lift * R, cy - sy * lift * R);
        pen = true;
      } else if (pen) {
        const f = pSz / (pSz - sz), il = pLift + (lift - pLift) * f;
        ctx.lineTo(cx + (pSx + (sx - pSx) * f) * il * R, cy - (pSy + (sy - pSy) * f) * il * R);
        pen = false;
      }
      pSx = sx; pSy = sy; pSz = sz; pLift = lift;
    }
    ctx.stroke(); ctx.restore();
  }

  function rotateByDrag(startLon, startLat, dx, dy, view, w, h) {
    const R = Math.max(80, getRadius(view, w, h)), degPerPx = RAD / R;
    const cosLat = Math.max(0.45, Math.cos((Number(startLat) || 0) * DEG));
    return { lon: normLon((Number(startLon) || 0) - (dx * degPerPx) / cosLat), lat: clamp((Number(startLat) || 0) + dy * degPerPx, -82, 82) };
  }

  global.CTGlobe = { getRadius, project, unproject, rotateByDrag, computeSunVector, drawGlobeBase, drawElevatedArc };
})(typeof window !== "undefined" ? window : globalThis);
