/* Maritime Geometry Helpers, Global Regions, Tour Stops & 6-Scenario What-If Simulator */
(function (global) {
  "use strict";

  const PACE_COLORS_LIGHT = {
    FASTER: "#2D6A4F",
    ON_PACE: "#4A6572",
    SLOWER: "#B07228",
    LAGGING: "#B44332",
    SILENT_SLIP: "#B44332",
  };

  const PACE_COLORS_DARK = {
    FASTER: "#10B981",
    ON_PACE: "#38BDF8",
    SLOWER: "#F59E0B",
    LAGGING: "#EF4444",
    SILENT_SLIP: "#EF4444",
  };

  const PACE_COLORS = PACE_COLORS_LIGHT;
  const getPaceColors = (isLight) => (isLight === false ? PACE_COLORS_DARK : PACE_COLORS_LIGHT);

  const REGIONS = {
    asia_eu: { lat: 24.0, lon: 48.0, zoom: 1.85, label: "Asia → Europe" },
    south_asia: { lat: 17.5, lon: 78.5, zoom: 3.1, label: "PK / BD / IN" },
    nordics_dk: { lat: 54.6, lon: 8.6, zoom: 5.2, label: "Nordics & DK" },
    cape_route: { lat: -14.0, lon: 22.0, zoom: 2.1, label: "Cape Reroute" },
    global: { lat: 24.0, lon: 35.0, zoom: 1.05, label: "Global" },
    // Backwards-compatible aliases
    north_europe: { lat: 54.6, lon: 8.6, zoom: 5.2, label: "Nordics & DK" },
    europe: { lat: 54.6, lon: 8.6, zoom: 5.2, label: "Nordics & DK" },
    suez: { lat: 22.0, lon: 42.0, zoom: 2.8, label: "Asia–EU / Suez" },
    trans_pac: { lat: 30.0, lon: 165.0, zoom: 1.75, label: "Trans-Pac" },
    pacific: { lat: 30.0, lon: 165.0, zoom: 1.75, label: "Trans-Pac" },
    americas: { lat: 26.0, lon: -82.0, zoom: 2.25, label: "Americas" },
  };

  const TOUR_STOPS = [
    { id: "east_asia_hubs", title: "CNSHA / CNYTN → SGSIN / MYTPP", subtitle: "East & SE Asia mainline departures, typhoon watch & transshipment hubs", lat: 16.0, lon: 112.0, zoom: 2.4, region: "asia_eu" },
    { id: "bab_el_mandeb", title: "OMSLL → Bab el-Mandeb & Suez", subtitle: "Salalah relay, Red Sea disruption alert & Suez vs. Cape diversion split", lat: 18.0, lon: 43.0, zoom: 3.1, region: "asia_eu" },
    { id: "cape_tangermed", title: "Cape Reroute → Tanger Med (MAPTM)", subtitle: "+3,400 nm Cape arc & Mediterranean relay into North Europe", lat: -8.0, lon: 10.0, zoom: 2.0, region: "cape_route" },
    { id: "north_europe_nordics", title: "NLRTM / DEBRV / DKAAR / DKFRC", subtitle: "North Europe hubs, Aarhus 40RF D&D cliff, Fredericia & Scandinavian feeders", lat: 54.2, lon: 7.5, zoom: 3.9, region: "nordics_dk" },
    { id: "panama_us", title: "KRPUS → Panama Canal → USNYC", subtitle: "Trans-Pacific & Panama drought transit monitoring into US gateways", lat: 18.0, lon: -88.0, zoom: 1.8, region: "americas" },
  ];

  const SCENARIOS = [
    { key: "baseline", label: "Baseline" },
    { key: "red_sea_escalation", label: "Red Sea" },
    { key: "rotterdam_strike", label: "Rotterdam Strike" },
    { key: "panama_drought", label: "Panama Drought" },
    { key: "us_east_port_strike", label: "US East Strike" },
    { key: "typhoon_south_china_sea", label: "SCS Typhoon" },
  ];

  function mercY(lat) {
    const c = Math.max(-72, Math.min(78, lat));
    return Math.log(Math.tan(Math.PI / 4 + (c * Math.PI) / 360));
  }

  function invMercY(y) {
    return Math.max(-72, Math.min(78, ((2 * Math.atan(Math.exp(y)) - Math.PI / 2) * 180) / Math.PI));
  }

  function haversineNm(lon1, lat1, lon2, lat2) {
    const dLat = ((lat2 - lat1) * Math.PI) / 180;
    const dLon = ((lon2 - lon1) * Math.PI) / 180;
    const a = Math.sin(dLat / 2) ** 2 + Math.cos((lat1 * Math.PI) / 180) * Math.cos((lat2 * Math.PI) / 180) * Math.sin(dLon / 2) ** 2;
    return 6880.13 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
  }

  function geodesicPoints(lon1, lat1, lon2, lat2, steps) {
    const n = Math.max(8, steps || 36), toR = Math.PI / 180;
    const p1 = lat1 * toR, l1 = lon1 * toR, p2 = lat2 * toR, l2 = lon2 * toR;
    const x1 = Math.cos(p1) * Math.cos(l1), y1 = Math.cos(p1) * Math.sin(l1), z1 = Math.sin(p1);
    const x2 = Math.cos(p2) * Math.cos(l2), y2 = Math.cos(p2) * Math.sin(l2), z2 = Math.sin(p2);
    const omega = Math.acos(Math.max(-1, Math.min(1, x1 * x2 + y1 * y2 + z1 * z2)));
    const pts = [];
    for (let i = 0; i <= n; i++) {
      const t = i / n;
      let x, y, z;
      if (omega < 1e-4) {
        x = x1 + (x2 - x1) * t; y = y1 + (y2 - y1) * t; z = z1 + (z2 - z1) * t;
      } else {
        const s = Math.sin(omega), a = Math.sin((1 - t) * omega) / s, b = Math.sin(t * omega) / s;
        x = a * x1 + b * x2; y = a * y1 + b * y2; z = a * z1 + b * z2;
      }
      pts.push([(Math.atan2(y, x) * 180) / Math.PI, (Math.atan2(z, Math.hypot(x, y)) * 180) / Math.PI]);
    }
    return pts;
  }

  function interpolateAlong(coords, distNm) {
    if (!coords || !coords.length) return null;
    if (coords.length === 1 || distNm <= 0) return { lon: coords[0][0], lat: coords[0][1], cog: 90 };
    let rem = distNm;
    for (let i = 0; i < coords.length - 1; i++) {
      const [x1, y1] = coords[i], [x2, y2] = coords[i + 1];
      const seg = haversineNm(x1, y1, x2, y2);
      if (seg < 0.01) continue;
      if (rem <= seg) {
        const t = rem / seg;
        let dx = x2 - x1;
        if (dx > 180) dx -= 360; else if (dx < -180) dx += 360;
        let lon = x1 + dx * t;
        if (lon > 180) lon -= 360; else if (lon < -180) lon += 360;
        return { lon, lat: y1 + (y2 - y1) * t, cog: ((Math.atan2(dx, y2 - y1) * 180) / Math.PI + 360) % 360 };
      }
      rem -= seg;
    }
    const last = coords[coords.length - 1], prev = coords[coords.length - 2];
    let dx = last[0] - prev[0];
    if (dx > 180) dx -= 360; else if (dx < -180) dx += 360;
    return { lon: last[0], lat: last[1], cog: ((Math.atan2(dx, last[1] - prev[1]) * 180) / Math.PI + 360) % 360 };
  }

  function vesselDynamicPos(v, dt) {
    if (Math.abs(dt) < 0.05) {
      return { lat: v.lat, lon: v.lon, cog: v.cog_deg || 90, expLat: v.expected_lat || v.lat, expLon: v.expected_lon || v.lon };
    }
    const spd = Math.max(6, v.sog_kn || 16) * 24, espd = Math.max(8, v.expected_sog_kn || 17) * 24;
    const step = (rem, comp, rate, fb) => {
      if (dt > 0 && rem && rem.length > 1) return interpolateAlong(rem, dt * rate) || fb;
      if (dt < 0 && comp && comp.length > 1) {
        const p = interpolateAlong(comp.slice().reverse(), Math.abs(dt) * rate);
        return p ? { lon: p.lon, lat: p.lat, cog: (p.cog + 180) % 360 } : fb;
      }
      return fb;
    };
    const cur = step(v.remaining_coords, v.completed_coords, spd, { lon: v.lon, lat: v.lat, cog: v.cog_deg || 90 });
    const exp = step(v.remaining_coords, v.completed_coords, espd, { lon: v.expected_lon || v.lon, lat: v.expected_lat || v.lat });
    return { lat: cur.lat, lon: cur.lon, cog: cur.cog, expLat: exp.lat, expLon: exp.lon };
  }

  const ASIA_PFX = new Set(["CN", "SG", "JP", "KR", "TW", "HK", "MY", "LK", "IN", "VN", "TH", "PK", "BD", "KH"]);
  const EU_PFX = new Set(["NL", "DE", "BE", "DK", "SE", "GB", "FR", "ES", "MA"]);
  const USEC_PORTS = new Set(["USNYC", "USSAV", "USCHS", "USORF", "USHOU", "USMIA", "USJAX", "USBAL", "USPHL", "USBOS"]);
  const USWC_PORTS = new Set(["USLAX", "USLGB", "USOAK", "USSEA", "USTIW"]);
  const SCS_PORTS = new Set(["CNYTN", "HKHKG", "CNSZX", "CNSHA", "CNNGB", "CNXMN", "CNNSA", "SGSIN", "MYPKG", "MYTPP", "TWKHH", "VNSGN", "VNHPH", "KHKOS"]);
  const NEU_HUBS = new Set(["NLRTM", "BEANR", "DEHAM", "DEBRV", "DKAAR", "DKCPH", "DKFRC", "SEGOT"]);
  const isAsiaEu = (pol, pod) => ASIA_PFX.has(String(pol || "").slice(0, 2)) && EU_PFX.has(String(pod || "").slice(0, 2));

  function classifyPace(diff, silent) {
    if (silent) return "SILENT_SLIP";
    if (diff > 4.0) return "LAGGING";
    if (diff >= 1.0) return "SLOWER";
    if (diff <= -1.0) return "FASTER";
    return "ON_PACE";
  }

  function shiftIsoDays(iso, days) {
    if (!iso || !Number.isFinite(days) || Math.abs(days) < 1e-6) return iso;
    const ms = Date.parse(iso);
    return Number.isFinite(ms) ? new Date(Math.round(ms + days * 86400000)).toISOString() : iso;
  }

  function clonePayloadForSim(raw) {
    const podNames = Object.assign({}, raw._pod_names || {});
    ((raw && raw.port_congestions) || []).forEach((p) => { if (p && p.locode && p.name) podNames[p.locode] = p.name; });
    ((raw && raw.arrival_waves) || []).forEach((w) => { if (w && w.pod_locode && w.pod_name) podNames[w.pod_locode] = w.pod_name; });
    return Object.assign({}, raw, {
      _pod_names: podNames,
      arrival_waves: null,
      carrier_scorecards: null,
      kpis: Object.assign({}, raw.kpis || {}),
      chokepoints: (raw.chokepoints || []).map((cp) => Object.assign({}, cp)),
      port_congestions: (raw.port_congestions || []).map((p) => Object.assign({}, p)),
      weather_alerts: (raw.weather_alerts || []).slice(),
      vessels: (raw.vessels || []).map((v) => Object.assign({}, v)),
      containers: (raw.containers || []).map((c) => Object.assign({}, c, {
        input: Object.assign({}, c.input), eta: Object.assign({}, c.eta),
        vessel: c.vessel ? Object.assign({}, c.vessel) : c.vessel,
        risk: Object.assign({}, c.risk, { dnd: c.risk && c.risk.dnd ? Object.assign({}, c.risk.dnd) : {} }),
      })),
    });
  }

  function applyScenario(rawPayload, scenarioName, customShock) {
    const key = scenarioName || "baseline", cs = customShock || {};
    const shock = {
      speed_delta_kn: Number(cs.speed_delta_kn || 0), pod_congestion_extra_days: Number(cs.pod_congestion_extra_days || 0),
      free_time_delta_days: Math.round(Number(cs.free_time_delta_days || 0)), chokepoint_extra_days: Number(cs.chokepoint_extra_days || 0),
    };
    const hasShock = Math.abs(shock.speed_delta_kn) > 0.01 || Math.abs(shock.pod_congestion_extra_days) > 0.01 ||
      shock.free_time_delta_days !== 0 || Math.abs(shock.chokepoint_extra_days) > 0.01;
    if (key === "baseline" && !hasShock) return Object.assign({}, rawPayload, { scenario_name: key, active_shock: shock });
    const view = clonePayloadForSim(rawPayload);
    view.scenario_name = key; view.active_shock = shock;

    const bumpVessel = (v, extra, forceRegime, note) => {
      v.worst_diff_vs_sys_days = +(Number(v.worst_diff_vs_sys_days || 0) + extra).toFixed(1);
      v.avg_diff_vs_sys_days = +(Number(v.avg_diff_vs_sys_days || 0) + extra).toFixed(1);
      if (forceRegime) {
        v.route_regime = forceRegime;
        v.diversion_extra_days = Math.max(v.diversion_extra_days || 0, extra);
        v.diversion_extra_nm = Math.max(v.diversion_extra_nm || 0, 3400);
      }
      v.pace_status = classifyPace(v.worst_diff_vs_sys_days, v.silent_slip);
      v.max_risk_score = Math.max(5, Math.min(99, +(Number(v.max_risk_score || 0) + extra * 3.6).toFixed(1)));
      if (note) v._scenario_note = note;
    };

    const bumpContainer = (c, extra) => {
      c.eta.diff_exp_vs_sys_days = +(Number(c.eta.diff_exp_vs_sys_days || 0) + extra).toFixed(1);
      c.eta.pace_delta_days = +(Number(c.eta.pace_delta_days || 0) + extra).toFixed(1);
      c.eta.expected_p50_pod_utc = shiftIsoDays(c.eta.expected_p50_pod_utc, extra);
      c.eta.expected_p50_target_utc = shiftIsoDays(c.eta.expected_p50_target_utc, extra);
      if (c.eta.expected_p80_pod_utc) c.eta.expected_p80_pod_utc = shiftIsoDays(c.eta.expected_p80_pod_utc, extra);
      if (c.eta.expected_p80_target_utc) c.eta.expected_p80_target_utc = shiftIsoDays(c.eta.expected_p80_target_utc, extra);
      if (c.eta.expected_p90_pod_utc) c.eta.expected_p90_pod_utc = shiftIsoDays(c.eta.expected_p90_pod_utc, extra);
      if (c.eta.expected_p90_target_utc) c.eta.expected_p90_target_utc = shiftIsoDays(c.eta.expected_p90_target_utc, extra);
      c.eta.pace_status = classifyPace(c.eta.diff_exp_vs_sys_days, c.eta.silent_slip);
      c.risk.total_score = Math.max(5, Math.min(99, +(Number(c.risk.total_score || 0) + extra * 3.6).toFixed(1)));
      c.risk.priority_score = Math.max(5, Math.min(99, +(Number(c.risk.priority_score != null ? c.risk.priority_score : c.risk.total_score) + extra * 3.4).toFixed(1)));
      c.risk.band = c.risk.total_score >= 75 ? "CRITICAL" : c.risk.total_score >= 55 ? "HIGH" : c.risk.total_score >= 35 ? "MODERATE" : "LOW";
      const rate = String(c.input.equipment_type || "").includes("RF") ? 290 : 205;
      if (extra > 0) c.risk.dnd.total_exposure_usd = Math.round((c.risk.dnd.total_exposure_usd || 0) + extra * rate);
      else if (extra < 0 && c.risk.dnd) c.risk.dnd.total_exposure_usd = Math.max(0, Math.round((c.risk.dnd.total_exposure_usd || 0) + extra * rate * 0.6));
    };

    const bumpPort = (p, waitAdd, shipsAdd, idxAdd) => {
      p.anchorage_wait_days = Math.max(0.1, +(Number(p.anchorage_wait_days || 0) + waitAdd).toFixed(1));
      p.vessels_waiting = Math.max(0, Math.round((p.vessels_waiting || 0) + shipsAdd));
      p.congestion_index = Math.max(5, Math.min(99, Math.round((p.congestion_index || 0) + idxAdd)));
      if (waitAdd > 0.3) p.trend = "WORSENING";
    };

    if (key === "red_sea_escalation") {
      (view.chokepoints || []).forEach((cp) => {
        if (cp.id === "bab_el_mandeb" || cp.id === "suez") { cp.status = "CRITICAL"; cp.disruption_score = 95; cp.transit_change_pct = -78; cp.avg_delay_days = 13.0; }
        else if (cp.id === "cape_good_hope") { cp.status = "CRITICAL"; cp.disruption_score = 78; cp.transit_change_pct = 88; cp.avg_delay_days = 4.2; }
      });
      (view.port_congestions || []).forEach((p) => {
        if (p.locode === "ZACPT" || p.locode === "SGSIN" || p.locode === "LKCMB" || p.locode === "MYTPP" || p.locode === "OMSLL" || p.locode === "MAPTM") bumpPort(p, 2.8, 12, 18);
        else if (NEU_HUBS.has(p.locode)) bumpPort(p, 1.8, 7, 12);
      });
      (view.vessels || []).forEach((v) => {
        if (v.route_regime === "SUEZ" || v.next_chokepoint === "suez" || v.next_chokepoint === "bab_el_mandeb") {
          bumpVessel(v, 11.0, "CAPE", "Red Sea Escalation -> Cape Reroute (+11d / +3,400 nm)");
        } else if (isAsiaEu(v.pol_locode, v.pod_locode) && v.route_regime === "CAPE") {
          bumpVessel(v, 3.0, null, "Red Sea Escalation -> Cape Bunker & Feeder Surge (+3.0d)");
        }
      });
      (view.containers || []).forEach((c) => {
        if (c.input.route_regime === "SUEZ" || (c.chokepoints_crossed || []).includes("suez")) { c.input.route_regime = "CAPE"; bumpContainer(c, 11.0); }
        else if (isAsiaEu(c.input.pol_locode, c.input.pod_locode) && c.input.route_regime === "CAPE") bumpContainer(c, 3.0);
      });
    } else if (key === "rotterdam_strike") {
      (view.port_congestions || []).forEach((p) => {
        if (p.locode === "NLRTM") bumpPort(p, 4.5, 24, 32);
        else if (p.locode === "BEANR" || p.locode === "DEHAM" || p.locode === "DEBRV") bumpPort(p, 2.2, 10, 16);
        else if (p.locode === "DKAAR" || p.locode === "DKFRC" || p.locode === "DKCPH") bumpPort(p, 1.4, 5, 11);
      });
      (view.vessels || []).forEach((v) => {
        if (v.pod_locode === "NLRTM") bumpVessel(v, 4.5, null, "Rotterdam 4d Port Strike (+4.5d wait)");
        else if (v.pod_locode === "DEHAM" || v.pod_locode === "DEBRV" || v.pod_locode === "DKAAR" || v.pod_locode === "DKFRC") bumpVessel(v, 1.8, null, "Rotterdam Strike -> Gemini / DK Feeder Roll (+1.8d)");
      });
      (view.containers || []).forEach((c) => {
        if (c.input.pod_locode === "NLRTM") bumpContainer(c, 4.5);
        else if (c.input.pod_locode === "DEHAM" || c.input.pod_locode === "DEBRV" || c.input.pod_locode === "DKAAR" || c.input.pod_locode === "DKFRC") bumpContainer(c, 1.8);
      });
    } else if (key === "panama_drought") {
      (view.chokepoints || []).forEach((cp) => { if (cp.id === "panama") { cp.status = "CRITICAL"; cp.disruption_score = 92; cp.transit_change_pct = -46; cp.avg_delay_days = 6.5; } });
      let hitDirect = false;
      (view.vessels || []).forEach((v) => { if (v.route_regime === "PANAMA" || v.pod_locode === "USSAV") { hitDirect = true; bumpVessel(v, 6.0, null, "Panama Drought Slot Delay (+6.0d)"); } });
      (view.containers || []).forEach((c) => { if (c.input.route_regime === "PANAMA" || c.input.pod_locode === "USSAV") bumpContainer(c, 6.0); });
      if (!hitDirect) {
        (view.port_congestions || []).forEach((p) => { if (p.locode === "SGSIN" || p.locode === "LKCMB" || p.locode === "NLRTM") bumpPort(p, 1.4, 7, 11); });
        (view.vessels || []).forEach((v) => { if (SCS_PORTS.has(v.pol_locode)) bumpVessel(v, 1.8, null, "Panama Drought -> Global Capacity & Asian T/S Cascade (+1.8d)"); });
        (view.containers || []).forEach((c) => { if (SCS_PORTS.has(c.input.pol_locode)) bumpContainer(c, 1.8); });
      }
    } else if (key === "us_east_port_strike") {
      (view.port_congestions || []).forEach((p) => {
        if (USEC_PORTS.has(p.locode)) bumpPort(p, 5.5, 22, 34);
        else if (USWC_PORTS.has(p.locode)) bumpPort(p, 1.6, 8, 12);
        else if (p.locode === "NLRTM" || p.locode === "DEHAM") bumpPort(p, 1.2, 6, 9);
      });
      (view.vessels || []).forEach((v) => {
        if (USEC_PORTS.has(v.pod_locode)) bumpVessel(v, 5.5, null, "US East Coast Port Strike (+5.5d berth halt)");
        else if (USWC_PORTS.has(v.pod_locode)) bumpVessel(v, 1.6, null, "USEC Strike Spillover -> USWC Rail Surge (+1.6d)");
        else if (v.pod_locode === "NLRTM" || v.pod_locode === "DEHAM") bumpVessel(v, 1.2, null, "USEC Strike -> Atlantic Vessel Rotation Delay (+1.2d)");
      });
      (view.containers || []).forEach((c) => {
        if (USEC_PORTS.has(c.input.pod_locode)) bumpContainer(c, 5.5);
        else if (USWC_PORTS.has(c.input.pod_locode)) bumpContainer(c, 1.6);
        else if (c.input.pod_locode === "NLRTM" || c.input.pod_locode === "DEHAM") bumpContainer(c, 1.2);
      });
    } else if (key === "typhoon_south_china_sea") {
      view.weather_alerts = (view.weather_alerts || []).filter((w) => w.id !== "typhoon_scs_super");
      view.weather_alerts.unshift({
        id: "typhoon_scs_super", name: "Super Typhoon Haiyan-II", lat: 18.6, lon: 115.4, radius_km: 560,
        severity: "EXTREME", max_wave_m: 11.5, max_wind_kn: 128, is_typhoon: true, source: "scenario_sim",
        track_coords: [[124.8, 14.0], [120.1, 16.4], [115.4, 18.6], [111.5, 20.5], [108.4, 21.8]],
        summary: "Cat-4 Super Typhoon sweeping South China Sea; HK/Yantian/Vietnam/Singapore feeder halts.",
      });
      (view.chokepoints || []).forEach((cp) => {
        if (cp.id === "malacca" || cp.id === "taiwan_strait") { cp.status = "CRITICAL"; cp.disruption_score = 89; cp.transit_change_pct = -44; cp.avg_delay_days = 3.8; }
      });
      (view.port_congestions || []).forEach((p) => { if (SCS_PORTS.has(p.locode)) bumpPort(p, 3.2, 16, 26); });
      const hitScs = (pol, pod, lat, lon) => SCS_PORTS.has(pol) || SCS_PORTS.has(pod) || (lat >= -2 && lat <= 26 && lon >= 98 && lon <= 126);
      (view.vessels || []).forEach((v) => {
        if (hitScs(v.pol_locode, v.pod_locode, v.lat, v.lon)) {
          if ((v.sog_kn || 0) > 0) v.sog_kn = Math.max(6.5, +(v.sog_kn - 3.2).toFixed(1));
          bumpVessel(v, 3.8, null, "SCS Super Typhoon Avoidance & Slow-Steaming (+3.8d)");
        }
      });
      (view.containers || []).forEach((c) => {
        if (hitScs(c.input.pol_locode, c.input.pod_locode, c.eta.actual_pos_lat || 0, c.eta.actual_pos_lon || 0)) bumpContainer(c, 3.8);
      });
    }

    if (hasShock) {
      if (Math.abs(shock.pod_congestion_extra_days) > 0.01) {
        (view.port_congestions || []).forEach((p) => bumpPort(p, shock.pod_congestion_extra_days, shock.pod_congestion_extra_days * 3, shock.pod_congestion_extra_days * 5));
      }
      const critCp = new Set((view.chokepoints || []).filter((cp) => cp.status !== "NORMAL").map((cp) => cp.id));
      (view.vessels || []).forEach((v) => {
        let delta = shock.pod_congestion_extra_days;
        if (Math.abs(shock.speed_delta_kn) > 0.01 && (v.sog_kn || 0) > 0.5) {
          const oldS = Math.max(6, v.sog_kn), newS = Math.max(5.5, +(oldS + shock.speed_delta_kn).toFixed(1));
          v.sog_kn = newS;
          delta += Math.max(-5.5, Math.min(10, 3200 / (newS * 24) - 3200 / (oldS * 24)));
        }
        if (Math.abs(shock.chokepoint_extra_days) > 0.01 && v.next_chokepoint && critCp.has(v.next_chokepoint)) delta += shock.chokepoint_extra_days;
        if (Math.abs(delta) > 0.01) bumpVessel(v, +delta.toFixed(1), null, v._scenario_note || "Custom What-If Shock Applied");
      });
      (view.containers || []).forEach((c) => {
        let delta = shock.pod_congestion_extra_days;
        if (Math.abs(shock.speed_delta_kn) > 0.01 && c.vessel && (c.vessel.sog_kn || 0) > 0.5) {
          const oldS = Math.max(6, c.vessel.sog_kn), newS = Math.max(5.5, +(oldS + shock.speed_delta_kn).toFixed(1));
          c.vessel.sog_kn = newS;
          delta += Math.max(-5.5, Math.min(10, Math.max(400, c.eta.remaining_nm || 3200) / (newS * 24) - Math.max(400, c.eta.remaining_nm || 3200) / (oldS * 24)));
        }
        if (Math.abs(shock.chokepoint_extra_days) > 0.01 && (c.chokepoints_crossed || []).some((id) => critCp.has(id))) delta += shock.chokepoint_extra_days;
        if (Math.abs(delta) > 0.01) bumpContainer(c, +delta.toFixed(1));
        if (shock.free_time_delta_days !== 0 && c.risk && c.risk.dnd) {
          const dnd = c.risk.dnd, rate = String(c.input.equipment_type || "").includes("RF") ? 285 : 195;
          dnd.free_days_total = Math.max(0, (dnd.free_days_total || 5) + shock.free_time_delta_days);
          dnd.free_days_remaining = +((dnd.free_days_remaining || 0) + shock.free_time_delta_days).toFixed(1);
          dnd.total_exposure_usd = shock.free_time_delta_days < 0
            ? Math.round((dnd.total_exposure_usd || 0) + Math.min(-shock.free_time_delta_days, Math.max(0.5, -dnd.free_days_remaining)) * rate)
            : Math.max(0, Math.round((dnd.total_exposure_usd || 0) - shock.free_time_delta_days * rate * 0.75));
          dnd.at_risk = dnd.free_days_remaining <= 1.5;
        }
      });
    }

    const k = view.kpis, ctns = view.containers || [];
    k.faster_count = ctns.filter((c) => c.eta.pace_status === "FASTER").length;
    k.on_pace_count = ctns.filter((c) => c.eta.pace_status === "ON_PACE").length;
    k.slower_count = ctns.filter((c) => c.eta.pace_status === "SLOWER").length;
    k.lagging_count = ctns.filter((c) => c.eta.pace_status === "LAGGING").length;
    k.silent_slip_count = ctns.filter((c) => c.eta.silent_slip || c.eta.pace_status === "SILENT_SLIP").length;
    k.critical_risk_count = ctns.filter((c) => c.risk.band === "CRITICAL").length;
    k.avg_diff_vs_sys_days = ctns.length ? +(ctns.reduce((s, c) => s + Number(c.eta.diff_exp_vs_sys_days || 0), 0) / ctns.length).toFixed(2) : 0;
    k.total_dnd_exposure_usd = Math.round(ctns.reduce((s, c) => s + (c.risk.dnd.total_exposure_usd || 0), 0));
    k.active_chokepoint_alerts = (view.chokepoints || []).filter((cp) => cp.status !== "NORMAL").length;
    k.congested_ports_count = (view.port_congestions || []).filter((p) => p.anchorage_wait_days >= 2.0).length;
    if (global.CTDock) {
      if (global.CTDock.computeArrivalWavesClient) view.arrival_waves = global.CTDock.computeArrivalWavesClient(view, true);
      if (global.CTDock.computeCarrierScorecardsClient) view.carrier_scorecards = global.CTDock.computeCarrierScorecardsClient(view, true);
    }
    return view;
  }

  const api = {
    PACE_COLORS, PACE_COLORS_LIGHT, PACE_COLORS_DARK, getPaceColors, REGIONS, TOUR_STOPS, SCENARIOS,
    mercY, invMercY, haversineNm, geodesicPoints, interpolateAlong, vesselDynamicPos, shiftIsoDays,
    applyScenario, buildScenarioView: applyScenario,
  };
  global.CTSim = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
