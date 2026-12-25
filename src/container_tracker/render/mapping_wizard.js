/* Interactive Browser Column-Mapping Wizard — Pure ES6, Zero-CDN, Node-Testable */
(function (global) {
  "use strict";

  const PRESET_STORE_KEY = "ct_mapping_presets_v1";
  const PORT_COORDS = {
    PKKHI: [24.84, 66.98], PKBQM: [24.78, 67.35], BDCGP: [22.31, 91.81], BDMGL: [22.47, 89.60],
    INNSA: [18.95, 72.95], INMUN: [22.74, 69.71], INMAA: [13.09, 80.29], INTUT: [8.76, 78.18],
    LKCMB: [6.95, 79.85], SGSIN: [1.26, 103.82], MYTPP: [1.36, 103.55], MYPKG: [3.00, 101.39],
    VNSGN: [10.76, 106.79], VNHPH: [20.86, 106.68], KHKOS: [10.64, 103.50], CNSHA: [31.23, 121.49],
    CNNGB: [29.87, 121.88], CNYTN: [22.57, 114.27], CNXMN: [24.48, 118.08], TRIZM: [38.44, 27.14],
    TRAMB: [40.97, 28.69], EGPSD: [31.26, 32.30], OMSLL: [16.94, 54.00], DKAAR: [56.15, 10.22],
    DKCPH: [55.71, 12.61], DKFRC: [55.56, 9.76], SEGOT: [57.69, 11.94], DEHAM: [53.54, 9.97],
    DEBRV: [53.55, 8.57], NLRTM: [51.92, 4.48], BEANR: [51.23, 4.40], GBFXT: [51.96, 1.35],
    MATNG: [35.88, -5.50], MAPTM: [35.89, -5.51], ZACPT: [-33.90, 18.43], USLAX: [33.74, -118.26],
    USLGB: [33.76, -118.21], USSAV: [32.08, -81.09], USNYC: [40.67, -74.04], KRPUS: [35.10, 129.04], PABLB: [8.95, -79.57], PAMIT: [9.37, -79.88],
  };
  const PORT_ALIASES = {
    DKFRE: "DKFRC", FREDERICIA: "DKFRC", AARHUS: "DKAAR", ARHUS: "DKAAR", COPENHAGEN: "DKCPH",
    KOBENHAVN: "DKCPH", CHITTAGONG: "BDCGP", CHATTOGRAM: "BDCGP", KARACHI: "PKKHI", PORTQASIM: "PKBQM",
    NHAVASHEVA: "INNSA", JNPT: "INNSA", HAMBURG: "DEHAM", ROTTERDAM: "NLRTM", BREMERHAVEN: "DEBRV",
    SHANGHAI: "CNSHA", SINGAPORE: "SGSIN", COLOMBO: "LKCMB", CHENNAI: "INMAA", IZMIR: "TRIZM",
  };
  const FIELDS = [
    { key: "container_id", label: "Container #", req: false, syns: ["containerid", "container", "containerno", "containernumber", "eqid", "equipmentno", "cntr", "cntrnr", "cntrno", "unit", "unitno", "box", "boxno"] },
    { key: "shipment_ref", label: "Ref / PO / Shipment", req: false, syns: ["shipmentref", "shipment", "ref", "reference", "po", "pono", "ponumber", "order", "orderno", "bl", "blno", "booking", "bookingref"] },
    { key: "pol_locode", label: "POL / Load Port", req: true, syns: ["pollocode", "pol", "origin", "originport", "loadport", "loadingport", "portofloading", "fromport"] },
    { key: "pod_locode", label: "POD / Discharge", req: true, syns: ["podlocode", "pod", "dest", "destination", "destport", "destinationport", "discharge", "dischargeport", "portofdischarge", "toport"] },
    { key: "system_eta", label: "System / Planned ETA", req: true, syns: ["systemetautc", "systemeta", "erpeta", "plannedeta", "plannedarrival", "promisedeta", "targeteta", "eta", "etautc", "scheduledarrival", "estimatedarrival"] },
    { key: "carrier_scac", label: "Carrier / SCAC", req: false, syns: ["carrierscac", "scac", "carrier", "carriercode", "line", "liner", "ssl", "shippingline", "forwarder"] },
    { key: "carrier_eta", label: "Carrier / Live ETA", req: false, syns: ["carrieretautc", "carriereta", "updatedeta", "liveeta", "linereta", "revisedeta", "currenteta", "aiseta"] },
    { key: "etd_utc", label: "ETD / Departure", req: false, syns: ["etdutc", "etd", "departure", "planneddeparture", "estimateddeparture", "sailingdate"] },
    { key: "atd_utc", label: "ATD (Actual Dep)", req: false, syns: ["atdutc", "atd", "actualdeparture", "sailedat", "sailed", "actualdep"] },
    { key: "pod_arrival_actual_utc", label: "ATA (Actual Arr)", req: false, syns: ["podarrivalactualutc", "ata", "atapod", "actualarrival", "vesselarrival"] },
    { key: "std_lt_days", label: "Std LT / Lead Time", req: false, syns: ["stdltdays", "stdlt", "leadtime", "standardleadtime", "transitdays", "planneddays", "ltdays"] },
    { key: "quantity", label: "Quantity / TEU / Colli", req: false, syns: ["quantity", "teu", "teus", "qty", "colli", "units", "pieces", "pcs", "cartons", "packages", "volume"] },
    { key: "vessel_name", label: "Vessel Name", req: false, syns: ["vesselname", "vessel", "mothervessel", "shipname", "ship"] },
    { key: "vessel_imo", label: "Vessel IMO", req: false, syns: ["vesselimo", "imo", "imonumber", "imono"] },
    { key: "equipment_type", label: "Equipment Type", req: false, syns: ["equipmenttype", "equipment", "containertype", "size", "type"] },
    { key: "lat", label: "Latitude (Opt)", req: false, syns: ["lat", "latitude"] },
    { key: "lon", label: "Longitude (Opt)", req: false, syns: ["lon", "lng", "longitude"] },
  ];
  const FIELD_KEYS = new Set(FIELDS.map((f) => f.key));
  const SHORT_GUARD = new Set(["pol", "pod", "eta", "ata", "etd", "atd", "ref", "po", "bl", "qty", "teu", "box", "imo", "ssl", "lat", "lon", "lng"]);

  const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const csvCell = (val, isNum) => {
    let s = val == null ? "" : String(val);
    if (!isNum && /^ *[=+\-@\t\r]/.test(s)) s = "'" + s;
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const normPort = (raw, fb) => {
    const c = String(raw || "").trim().toUpperCase().replace(/Å/g, "A").replace(/Ø/g, "O").replace(/[^A-Z]/g, "");
    return !c ? fb : (PORT_ALIASES[c] || PORT_ALIASES[c.slice(0, 5)] || c.slice(0, 5) || fb);
  };
  function validateIso6346(raw) {
    const code = String(raw || "").trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (!/^[A-Z]{4}\d{7}$/.test(code)) return { valid: false, code };
    let sum = 0;
    for (let i = 0; i < 10; i++) {
      const ch = code.charCodeAt(i), idx = ch - 65;
      const val = ch >= 48 && ch <= 57 ? ch - 48 : idx === 0 ? 10 : idx <= 10 ? idx + 11 : idx <= 20 ? idx + 12 : idx + 13;
      sum += val * (1 << i);
    }
    const expected = (sum % 11) % 10;
    return { valid: expected === Number(code[10]), code, expected };
  }
  function parseNum(v) {
    let s = v == null ? "" : String(v).trim().replace(/[\s$€£]/g, "");
    s = /^[+-]?\d{1,3}(\.\d{3})+,\d+$/.test(s) ? s.replace(/\./g, "").replace(",", ".")
      : /^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$/.test(s) ? s.replace(/,/g, "")
      : /^[+-]?\d+,\d+$/.test(s) ? s.replace(",", ".") : s;
    const n = s ? Number(s) : NaN;
    return Number.isFinite(n) ? n : NaN;
  }
  const isEuDec = (v) => typeof v === "string" && /^[+-]?\d{1,3}(\.\d{3})*,\d+$|^[+-]?\d+,\d+$/.test(v.trim().replace(/\s/g, ""));
  function parseDtMs(v) {
    const s = v == null ? "" : String(v).trim();
    if (!s) return NaN;
    if (/^\d{5}(\.\d+)?$/.test(s)) {
      const n = Number(s);
      return n >= 25569 && n <= 73050 ? Date.UTC(1899, 11, 30) + n * 86400000 : NaN;
    }
    const m = s.match(/^(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$/);
    if (m) {
      const [d, mo, y, H, Mi, S] = [+m[1], +m[2], +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0)];
      const ms = Date.UTC(y, mo - 1, d, H, Mi, S), dt = new Date(ms);
      return dt.getUTCFullYear() === y && dt.getUTCMonth() === mo - 1 && dt.getUTCDate() === d ? ms : NaN;
    }
    if (!/^\d{4}-\d{2}-\d{2}/.test(s)) return NaN;
    const iso = s.includes("T") ? s : s.replace(" ", "T");
    return Date.parse(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : iso + (iso.includes("T") ? "Z" : "T00:00:00Z"));
  }
  function decodeBytes(buf) {
    try { return { text: new TextDecoder("utf-8", { fatal: true }).decode(buf), encoding: "utf-8" }; }
    catch (_) { return { text: new TextDecoder("windows-1252").decode(buf), encoding: "cp1252" }; }
  }
  function parseCsvText(text, forceDelim) {
    text = String(text || "").replace(/^\uFEFF/, "");
    const firstLine = text.split(/\r?\n/).find((ln) => ln.trim().length > 0) || "";
    const cntD = (ln, d) => {
      let q = false, n = 0;
      for (let i = 0; i < ln.length; i++) {
        if (ln[i] === '"') { if (q && ln[i + 1] === '"') i++; else q = !q; }
        else if (!q && ln[i] === d) n++;
      }
      return n;
    };
    let delim = forceDelim || ",";
    if (!forceDelim) {
      const cands = [[";", cntD(firstLine, ";")], ["\t", cntD(firstLine, "\t")], ["|", cntD(firstLine, "|")], [",", cntD(firstLine, ",")]];
      cands.sort((a, b) => b[1] - a[1] || (a[0] === ";" ? -1 : 1));
      delim = cands[0][1] > 0 ? cands[0][0] : ",";
    }
    const rows = []; let row = [], cur = "", inQ = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i], next = text[i + 1];
      if (inQ) {
        if (c === '"' && next === '"') { cur += '"'; i++; }
        else if (c === '"') inQ = false;
        else cur += c;
      } else if (c === '"') inQ = true;
      else if (c === delim) { row.push(cur.trim()); cur = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && next === "\n") i++;
        row.push(cur.trim()); if (row.some((x) => x !== "")) rows.push(row);
        row = []; cur = "";
      } else cur += c;
    }
    if (cur.length || row.length) { row.push(cur.trim()); if (row.some((x) => x !== "")) rows.push(row); }
    if (rows.length < 2) return { headers: rows[0] || [], records: [], delimiter: delim };
    const headers = rows[0];
    const records = rows.slice(1).map((r) => Object.fromEntries(headers.map((h, i) => [h, r[i] ?? ""])));
    return { headers, records, delimiter: delim };
  }
  const normKey = (s) => String(s || "").toLowerCase().replace(/#/g, "no").replace(/[^a-z0-9]/g, "");
  const tokList = (s) => String(s || "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  function diceSim(a, b) {
    if (a === b) return 1;
    if (a.length < 2 || b.length < 2) return 0;
    const bg = {};
    for (let i = 0; i < a.length - 1; i++) { const g = a.slice(i, i + 2); bg[g] = (bg[g] || 0) + 1; }
    let hits = 0;
    for (let i = 0; i < b.length - 1; i++) { const g = b.slice(i, i + 2), c = bg[g] || 0; if (c > 0) { hits++; bg[g] = c - 1; } }
    return (2 * hits) / (a.length + b.length - 2);
  }
  function scoreHeader(raw, field) {
    const nh = normKey(raw);
    if (!nh) return 0;
    if (nh === normKey(field.key) || field.syns.includes(nh)) return 1.0;
    if (field.key === "vessel_name" && nh.includes("shipment")) return 0;
    if (field.key === "system_eta" && /(carrier|live|ais|liner|revised|updated)/.test(nh)) return 0;
    const toks = new Set(tokList(raw)); let best = 0;
    for (const syn of field.syns) {
      if (SHORT_GUARD.has(syn)) { if (toks.has(syn)) best = Math.max(best, 0.88); continue; }
      if (syn.length >= 4 && nh.includes(syn)) best = Math.max(best, Math.min(0.92, 0.78 + 0.14 * (syn.length / Math.max(nh.length, 1))));
      else if (syn.length >= 5 && nh.length >= 4) { const sim = diceSim(nh, syn); if (sim >= 0.80) best = Math.max(best, sim * 0.9); }
    }
    return best;
  }
  function mapColumns(headers) {
    const cands = [];
    FIELDS.forEach((f, fi) => headers.forEach((h, hi) => {
      const sc = scoreHeader(h, f);
      if (sc >= 0.78) cands.push([sc, -fi, -hi, f.key, h]);
    }));
    cands.sort((a, b) => b[0] - a[0] || b[1] - a[1] || b[2] - a[2]);
    const out = {}, used = new Set();
    for (const [, , , key, h] of cands) if (!out[key] && !used.has(h)) { out[key] = h; used.add(h); }
    return out;
  }
  function computeStatsAndPreview(parsed, colMap) {
    let validIso = 0, invalidIso = 0, skippedDates = 0, euHits = 0;
    const numCols = ["std_lt_days", "quantity"].map((k) => colMap[k]).filter(Boolean);
    const preview = [];
    parsed.records.forEach((r, idx) => {
      const sysMs = colMap.system_eta ? parseDtMs(r[colMap.system_eta]) : NaN;
      if (!Number.isFinite(sysMs)) skippedDates++;
      const cidRaw = colMap.container_id ? String(r[colMap.container_id] || "").trim() : "";
      let isoState = "—";
      if (cidRaw) {
        if (validateIso6346(cidRaw).valid) { validIso++; isoState = "OK"; }
        else { invalidIso++; isoState = "WARN"; }
      }
      numCols.forEach((col) => { if (isEuDec(r[col])) euHits++; });
      if (preview.length < 5) {
        const lt = colMap.std_lt_days ? parseNum(r[colMap.std_lt_days]) : NaN;
        const qty = colMap.quantity ? parseNum(r[colMap.quantity]) : NaN;
        preview.push({
          row: idx + 1,
          ref: (colMap.shipment_ref && r[colMap.shipment_ref]) || `BYOD-${String(idx + 1).padStart(4, "0")}`,
          cid: cidRaw || "(vessel)", isoState,
          pol: colMap.pol_locode ? normPort(r[colMap.pol_locode], "—") : "—",
          pod: colMap.pod_locode ? normPort(r[colMap.pod_locode], "—") : "—",
          scac: colMap.carrier_scac ? String(r[colMap.carrier_scac] || "MAEU").trim().toUpperCase().slice(0, 4) : "MAEU",
          eta: Number.isFinite(sysMs) ? new Date(sysMs).toISOString().slice(0, 10) : "INVALID",
          stdLt: Number.isFinite(lt) ? lt.toFixed(1) : "—",
          qty: Number.isFinite(qty) ? String(qty) : "—",
        });
      }
    });
    const missingReq = FIELDS.filter((f) => f.req && !colMap[f.key]).map((f) => f.label);
    return {
      preview, total: parsed.records.length, matched: Math.max(0, parsed.records.length - skippedDates),
      skippedDates, validIso, invalidIso, euHits, missingReq, mappedCount: Object.keys(colMap).length,
    };
  }
  function exportPreset(colMap, name, scope, delim) {
    const cleanMap = {};
    Object.keys(colMap || {}).sort().forEach((k) => { if (FIELD_KEYS.has(k) && colMap[k]) cleanMap[k] = String(colMap[k]); });
    return JSON.stringify({ schema_version: 1, name: String(name || "custom-preset").trim() || "custom-preset", scope: scope === "DC_DELIVERY" ? "DC_DELIVERY" : "POD_BERTH", delimiter: delim || null, mapping: cleanMap }, null, 2);
  }
  function importPreset(rawJson, headers) {
    const obj = JSON.parse(String(rawJson || "{}"));
    if (!obj || typeof obj !== "object" || !obj.mapping || typeof obj.mapping !== "object") throw new Error("Preset JSON must contain a 'mapping' object.");
    const hSet = Array.isArray(headers) ? new Set(headers) : null, mapping = {}, missing = [];
    Object.entries(obj.mapping).forEach(([k, v]) => {
      if (!FIELD_KEYS.has(k) || typeof v !== "string" || !v.trim()) return;
      if (hSet && !hSet.has(v)) missing.push(`${k} ← ${v}`);
      else mapping[k] = v;
    });
    return { name: String(obj.name || "imported-preset"), scope: obj.scope === "DC_DELIVERY" ? "DC_DELIVERY" : "POD_BERTH", delimiter: obj.delimiter || null, mapping, missing };
  }
  function readSavedPresets() {
    try { return JSON.parse((global.localStorage && global.localStorage.getItem(PRESET_STORE_KEY)) || "{}") || {}; }
    catch (_) { return {}; }
  }
  function savePresetLocal(name, jsonStr) {
    try { const all = readSavedPresets(); all[name] = JSON.parse(jsonStr); global.localStorage.setItem(PRESET_STORE_KEY, JSON.stringify(all)); return true; }
    catch (_) { return false; }
  }
  function buildByodPayload(records, colMap, scope, basePayload, filename) {
    const portLookup = Object.assign({}, PORT_COORDS);
    ((basePayload && basePayload.port_congestions) || []).forEach((p) => { portLookup[p.locode] = [p.lat, p.lon]; });
    const nowMs = Date.now(), nowIso = new Date(nowMs).toISOString(), inlandAdd = scope === "DC_DELIVERY" ? 3.5 : 0.0;
    const containers = [], vesselsMap = {}, seenKeys = new Set(); let skippedRows = 0;
    records.forEach((rec, idx) => {
      const sysMs = parseDtMs(rec[colMap.system_eta]); if (!Number.isFinite(sysMs)) { skippedRows++; return; }
      const carRaw = parseDtMs(rec[colMap.carrier_eta]), hasCar = Number.isFinite(carRaw), ataRaw = parseDtMs(rec[colMap.pod_arrival_actual_utc]);
      const depMs = parseDtMs(rec[colMap.atd_utc]) || parseDtMs(rec[colMap.etd_utc]);
      const rawStd = parseNum(rec[colMap.std_lt_days]), stdLt = Math.max(7, Number.isFinite(rawStd) ? rawStd : 34);
      const rawQty = parseNum(rec[colMap.quantity]), qty = Number.isFinite(rawQty) ? rawQty : null;
      const estMs = Number.isFinite(ataRaw) ? ataRaw : (hasCar ? carRaw : sysMs);
      const stdTargetMs = Number.isFinite(depMs) ? depMs + (stdLt + inlandAdd) * 86400000 : sysMs + inlandAdd * 86400000;
      const rawCid = String(rec[colMap.container_id] || "").trim(), baseRef = String(rec[colMap.shipment_ref] || rawCid || `BYOD-${String(idx + 1).padStart(4, "0")}`).trim();
      const cid = rawCid || baseRef, dupKey = `${baseRef}|${cid}`;
      if (seenKeys.has(dupKey)) return; seenKeys.add(dupKey);
      const scac = String(rec[colMap.carrier_scac] || "MAEU").trim().toUpperCase().slice(0, 4) || "MAEU";
      const pol = normPort(rec[colMap.pol_locode], "BDCGP"), pod = normPort(rec[colMap.pod_locode], "DKAAR");
      const pPol = portLookup[pol] || [22.3, 91.8], pPod = portLookup[pod] || [56.15, 10.22];
      const csvLat = parseNum(rec[colMap.lat]), csvLon = parseNum(rec[colMap.lon]);
      const prog = Math.max(0.12, Math.min(0.92, 1 - (estMs - nowMs) / (stdLt * 86400000)));
      const lat = Number.isFinite(csvLat) ? csvLat : pPol[0] + (pPod[0] - pPol[0]) * prog, lon = Number.isFinite(csvLon) ? csvLon : pPol[1] + (pPod[1] - pPol[1]) * prog;
      const expLat = pPol[0] + (pPod[0] - pPol[0]) * Math.min(0.95, prog + 0.06), expLon = pPol[1] + (pPod[1] - pPol[1]) * Math.min(0.95, prog + 0.06);
      const diff = (hasCar || Number.isFinite(ataRaw)) ? +((estMs - sysMs) / 86400000 + (inlandAdd > 0 ? 0.5 : 0)).toFixed(1) : 0.0;
      const effPace = diff > 4 ? "LAGGING" : diff >= 1 ? "SLOWER" : diff <= -1 ? "FASTER" : "ON_PACE", sog = Math.max(8, +(17.0 - diff * 0.6).toFixed(1));
      const riskScore = Math.max(12, Math.min(96, +(32 + Math.max(0, diff) * 8.5).toFixed(1)));
      const band = riskScore >= 75 ? "CRITICAL" : riskScore >= 55 ? "HIGH" : riskScore >= 35 ? "MODERATE" : "LOW";
      const dndUsd = diff > 2 ? Math.round((diff - 1.5) * 240) : 0;
      const vName = String(rec[colMap.vessel_name] || `${scac} EXPRESS ${(idx % 5) + 1}`).trim();
      const vImo = String(rec[colMap.vessel_imo] || `99${String(10000 + (idx % 5) * 111).slice(0, 5)}`).trim();
      const targetIso = new Date(sysMs + inlandAdd * 86400000).toISOString(), p50Iso = new Date(estMs + inlandAdd * 86400000).toISOString();
      containers.push({
        input: { shipment_ref: baseRef, container_id: cid, carrier_scac: scac, pol_locode: pol, pod_locode: pod, equipment_type: String(rec[colMap.equipment_type] || "40HC").toUpperCase(), vessel_name: vName, vessel_imo: vImo, route_regime: "SUEZ", quantity: qty },
        vessel: { imo: vImo, vessel_name: vName, lat, lon, sog_kn: sog, expected_sog_kn: 17.0, telemetry_mode: "BYOD_CSV" },
        eta: {
          target_milestone: scope, anchor_type: "BYOD_CSV", system_eta_pod_utc: new Date(sysMs).toISOString(),
          system_eta_target_utc: targetIso, std_lt_eta_target_utc: new Date(stdTargetMs).toISOString(),
          carrier_eta_target_utc: hasCar ? p50Iso : null, ais_eta_target_utc: null,
          expected_p50_pod_utc: new Date(estMs).toISOString(), expected_p50_target_utc: p50Iso,
          expected_p80_target_utc: new Date(estMs + (inlandAdd + 2.2) * 86400000).toISOString(),
          diff_exp_vs_sys_days: diff, pace_delta_days: diff, pace_status: effPace, silent_slip: false,
          progress_pct: Math.round(prog * 100), remaining_nm: Math.round((1 - prog) * 6200),
          actual_pos_lat: lat, actual_pos_lon: lon, actual_sog_kn: sog, expected_sog_kn: 17.0,
          slip_history: [{ date: nowIso.slice(0, 10), diff_vs_sys_days: diff }],
        },
        risk: {
          total_score: riskScore, priority_score: Math.round(riskScore * 0.95), band,
          drivers: [{ label: "BYOD ETA Drift", base_pts: Math.round(riskScore * 0.7), veto_pts: 0, contribution_pts: riskScore, detail: `CSV ${diff >= 0 ? "+" : ""}${diff}d vs ERP${qty != null ? ` · Qty ${qty}` : ""}` }],
          playbooks: diff > 2 ? ["Verify terminal slot & pre-book customs clearance.", "Alert DC receiving desk of revised arrival window."] : ["On track — monitor standard berth release."],
          dnd: { free_days_total: 5, free_days_used: Math.min(5, Math.max(0, diff)), free_days_remaining: Math.max(0, 5 - Math.max(0, diff)), calendar_mode: "CALENDAR", daily_burn_rate_usd: 185, demurrage_usd: dndUsd, port_storage_usd: 0, total_exposure_usd: dndUsd, currency: "USD" },
        },
      });
      if (!vesselsMap[vImo]) vesselsMap[vImo] = { imo: vImo, vessel_name: vName, carrier_scac: scac, pol_locode: pol, pod_locode: pod, route_regime: "SUEZ", lat, lon, expected_lat: expLat, expected_lon: expLon, cog_deg: 295, sog_kn: sog, expected_sog_kn: 17.0, telemetry_mode: "BYOD_CSV", fix_age_hours: 0.2, container_count: 0, container_refs: [], _diffs: [], worst_diff_vs_sys_days: diff, avg_diff_vs_sys_days: diff, pace_status: effPace, silent_slip: false, max_risk_score: riskScore, completed_coords: [[pPol[1], pPol[0]], [lon, lat]], remaining_coords: [[lon, lat], [pPod[1], pPod[0]]] };
      const vg = vesselsMap[vImo]; vg.container_count += 1; vg.container_refs.push(baseRef); vg._diffs.push(diff);
      vg.max_risk_score = Math.max(vg.max_risk_score, riskScore);
    });
    const vessels = Object.values(vesselsMap).map((vg) => {
      const ds = vg._diffs; delete vg._diffs;
      vg.avg_diff_vs_sys_days = +(ds.reduce((a, b) => a + b, 0) / ds.length).toFixed(2);
      vg.worst_diff_vs_sys_days = +(ds.some((d) => d > 0) ? Math.max(...ds) : Math.min(...ds)).toFixed(2);
      vg.pace_status = vg.worst_diff_vs_sys_days > 4 ? "LAGGING" : vg.worst_diff_vs_sys_days >= 1 ? "SLOWER" : vg.worst_diff_vs_sys_days <= -1 ? "FASTER" : "ON_PACE";
      return vg;
    });
    const out = {
      generated_at_utc: nowIso, source_mode: `byod_csv (${filename})`, scenario_name: "baseline",
      kpis: {
        total_containers: containers.length, total_vessels: vessels.length,
        faster_count: containers.filter((c) => c.eta.pace_status === "FASTER").length,
        on_pace_count: containers.filter((c) => c.eta.pace_status === "ON_PACE").length,
        slower_count: containers.filter((c) => c.eta.pace_status === "SLOWER").length,
        lagging_count: containers.filter((c) => c.eta.pace_status === "LAGGING").length,
        silent_slip_count: 0, avg_diff_vs_sys_days: containers.length ? +(containers.reduce((s, c) => s + c.eta.diff_exp_vs_sys_days, 0) / containers.length).toFixed(2) : 0,
        total_dnd_exposure_usd: containers.reduce((s, c) => s + c.risk.dnd.total_exposure_usd, 0),
        active_chokepoint_alerts: ((basePayload && basePayload.chokepoints) || []).filter((c) => c.status !== "NORMAL").length,
        critical_risk_count: containers.filter((c) => c.risk.band === "CRITICAL").length,
      },
      containers, vessels, lanes: [], calibrations: [],
      chokepoints: (basePayload && basePayload.chokepoints) || [],
      port_congestions: (basePayload && basePayload.port_congestions) || [],
      weather_alerts: (basePayload && basePayload.weather_alerts) || [],
      adapters_health: [{ name: "Browser BYOD CSV", provider: filename, mode: "live", data_as_of: nowIso, message: `100% browser-local (${scope})${skippedRows ? `, ${skippedRows} skipped` : ""}` }],
      ticker_events: [], skipped_rows: skippedRows,
    };
    out.arrival_waves = global.CTDock ? global.CTDock.computeArrivalWavesClient(out) : [];
    out.carrier_scorecards = global.CTDock ? global.CTDock.computeCarrierScorecardsClient(out) : [];
    return out;
  }
  function renderWizard(mount, stateObj, onScopeChange) {
    if (!mount || !stateObj || !stateObj.parsed) return;
    const { fileName, parsed, colMap, encoding, scope } = stateObj, stats = computeStatsAndPreview(parsed, colMap);
    const saved = readSavedPresets(), delimLbl = parsed.delimiter === "\t" ? "TAB" : parsed.delimiter;
    const presetOpts = Object.keys(saved).sort().map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
    const fieldHtml = FIELDS.map((f) => {
      const sel = colMap[f.key] || "", miss = f.req && !sel, sampleVal = sel && parsed.records[0] ? String(parsed.records[0][sel] ?? "") : "";
      const opts = `<option value="">— unmapped —</option>` + parsed.headers.map((h) => `<option value="${esc(h)}"${h === sel ? " selected" : ""}>${esc(h)}</option>`).join("");
      return `<div class="ct-wiz-field${f.req ? " req" : ""}${miss ? " missing" : ""}"><label><span>${esc(f.label)}</span>${f.req ? '<span class="ct-wiz-req-tag">REQ</span>' : ""}</label><select class="ct-wiz-select mono" data-wiz-field="${esc(f.key)}">${opts}</select><div class="ct-wiz-sample mono">${sampleVal ? `e.g. ${esc(sampleVal)}` : "—"}</div></div>`;
    }).join("");
    const prevRows = stats.preview.map((r) => `<tr><td class="mono">${r.row}</td><td class="mono">${esc(r.ref)}</td><td class="mono">${esc(r.cid)} <span class="${r.isoState === "OK" ? "ct-wiz-ok" : r.isoState === "WARN" ? "ct-wiz-bad" : ""}">${esc(r.isoState)}</span></td><td class="mono">${esc(r.pol)}→${esc(r.pod)}</td><td class="mono">${esc(r.scac)}</td><td class="mono ${r.eta === "INVALID" ? "ct-wiz-bad" : "ct-wiz-ok"}">${esc(r.eta)}</td><td class="mono">${esc(r.stdLt)}</td><td class="mono">${esc(r.qty)}</td></tr>`).join("");
    const pills = [
      `<span class="ct-wiz-pill ok mono">✓ ${stats.matched} matched</span>`,
      stats.skippedDates ? `<span class="ct-wiz-pill warn mono">⚠ ${stats.skippedDates} skipped invalid dates</span>` : "",
      `<span class="ct-wiz-pill mono">ISO 6346: ${stats.validIso} ok${stats.invalidIso ? ` / ${stats.invalidIso} warn` : ""}</span>`,
      stats.euHits ? `<span class="ct-wiz-pill ok mono">EU decimals: ${stats.euHits}</span>` : "",
      `<span class="ct-wiz-pill mono">${esc(encoding)} · delim "${esc(delimLbl)}"</span>`,
      stats.missingReq.length ? `<span class="ct-wiz-pill err mono">Missing: ${esc(stats.missingReq.join(", "))}</span>` : "",
    ].join("");
    mount.innerHTML = `<div class="ct-wiz-stats" id="ct-wiz-stats">${pills}</div>` +
      `<div class="ct-wiz-preset-bar"><strong class="mono" style="font-size:10.5px">${esc(fileName)}</strong>` +
      `<input type="text" id="ct-wiz-preset-name" placeholder="Preset name" value="${esc(stateObj.presetName || "erp-default")}"/>` +
      `<button class="ct-btn" id="ct-wiz-save-local">Save Preset</button><button class="ct-btn" id="ct-wiz-export-json">Export .json</button>` +
      `<button class="ct-btn" id="ct-wiz-import-btn">Import .json</button><input type="file" id="ct-wiz-import-file" accept=".json,application/json" style="display:none"/>` +
      `${presetOpts ? `<select id="ct-wiz-load-local" class="mono"><option value="">Load saved…</option>${presetOpts}</select>` : ""}</div>` +
      `<div class="ct-wiz-status mono" id="ct-wiz-status">${esc(stateObj.statusMsg || "")}</div>` +
      `<div class="ct-section-title"><span>Column Mapping (${stats.mappedCount}/${FIELDS.length} mapped)</span><span>Edit any dropdown to override</span></div>` +
      `<div class="ct-wiz-grid">${fieldHtml}</div>` +
      `<div class="ct-section-title"><span>Live 5-Row Normalized Preview</span><span>Composite (ref, container_id) grain</span></div>` +
      `<div class="ct-wiz-preview-wrap"><table class="ct-table"><thead><tr><th>#</th><th>Ref</th><th>Container</th><th>Lane</th><th>SCAC</th><th>Sys ETA</th><th>Std LT</th><th>Qty</th></tr></thead><tbody>${prevRows || '<tr><td colspan="8">No data rows.</td></tr>'}</tbody></table></div>`;
    const applyBtn = global.document && global.document.getElementById("ct-csv-apply");
    if (applyBtn) { const dis = stats.missingReq.length > 0 || stats.matched === 0; applyBtn.disabled = dis; applyBtn.style.opacity = dis ? "0.45" : ""; }
    const applyPresetObj = (res) => {
      Object.keys(colMap).forEach((k) => delete colMap[k]); Object.assign(colMap, res.mapping);
      stateObj.presetName = res.name; stateObj.scope = res.scope;
      if (onScopeChange) onScopeChange(res.scope);
      stateObj.statusMsg = `Loaded preset "${res.name}"${res.missing.length ? ` (${res.missing.length} header(s) absent)` : ""}.`;
      renderWizard(mount, stateObj, onScopeChange);
    };
    const setMsg = (m, isErr) => { stateObj.statusMsg = m; const s = mount.querySelector && mount.querySelector("#ct-wiz-status"); if (s) { s.textContent = m; s.classList.toggle("err", !!isErr); } };
    const nameIn = mount.querySelector && mount.querySelector("#ct-wiz-preset-name");
    const on = (sel, ev, fn) => { const el = mount.querySelector && mount.querySelector(sel); if (el) el.addEventListener(ev, fn); };
    mount.querySelectorAll("[data-wiz-field]").forEach((el) => el.addEventListener("change", () => {
      const k = el.dataset.wizField;
      if (el.value) { Object.keys(colMap).forEach((ok) => { if (colMap[ok] === el.value) delete colMap[ok]; }); colMap[k] = el.value; } else delete colMap[k];
      stateObj.statusMsg = ""; renderWizard(mount, stateObj, onScopeChange);
    }));
    on("#ct-wiz-save-local", "click", () => {
      const n = (nameIn && nameIn.value.trim()) || "erp-default"; stateObj.presetName = n;
      const ok = savePresetLocal(n, exportPreset(colMap, n, scope, parsed.delimiter));
      setMsg(ok ? `Saved preset "${n}" locally.` : "Could not write localStorage.", !ok); if (ok) renderWizard(mount, stateObj, onScopeChange);
    });
    on("#ct-wiz-export-json", "click", () => {
      const n = (nameIn && nameIn.value.trim()) || "erp-default", a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([exportPreset(colMap, n, scope, parsed.delimiter)], { type: "application/json" }));
      a.download = `${n.replace(/[^a-z0-9_-]/gi, "_")}.json`; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000); setMsg(`Exported ${a.download}`);
    });
    on("#ct-wiz-import-btn", "click", () => { const fi = mount.querySelector("#ct-wiz-import-file"); if (fi) fi.click(); });
    on("#ct-wiz-import-file", "change", (e) => {
      const f = e.target.files && e.target.files[0]; if (!f) return; const rd = new FileReader();
      rd.onload = () => { try { applyPresetObj(importPreset(rd.result, parsed.headers)); } catch (err) { setMsg(`Invalid preset JSON: ${err.message}`, true); } };
      rd.readAsText(f);
    });
    on("#ct-wiz-load-local", "change", (e) => { const p = saved[e.target.value]; if (p) applyPresetObj(importPreset(JSON.stringify(p), parsed.headers)); });
  }
  const api = { FIELDS, validateIso6346, decodeBytes, parseCsvText, parseNum, parseDtMs, mapColumns, computeStatsAndPreview, exportPreset, importPreset, buildByodPayload, renderWizard, csvCell, esc };
  global.CTWizard = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
