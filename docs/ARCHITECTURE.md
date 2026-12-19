# Maritime Control Tower — Technical Architecture

## 1. Mission & Architecture Contract

Pure-Python, **enterprise-safe, zero-infrastructure** Ocean Container Control Tower designed to run on Windows, macOS, and Linux with **zero Node.js, zero Docker, and zero external CDN runtime dependencies**.

- **Input Layer (`src/container_tracker/inputs/`):** Deterministic global 42-container synthetic fleet (`seed=42`, 14 vessels, 6 carriers, 9 trade corridors, 120 historical records), local CSV/Excel/Parquet files (with `cp1252` fallback and fuzzy column mapping), or optional Snowflake (`externalbrowser` SSO / RSA key-pair) with local Parquet caching.
- **Analytical Engine (`src/container_tracker/engine/`):** Commercial sea-lane routing (`searoute`, Apache-2.0, with Suez/Cape/Panama/Direct regimes), 5-Clock ETA Reconciler, Ship Pace Engine, 7-factor Soft-Veto Risk Scorer, Tiered D&D / Port Storage calculator (including country-specific public holiday clocks such as Denmark `DKAAR`/`DKFRC`/`DKCPH`), `O(M + log N)` 48-hour Arrival-Wave Crunch Detector, and Regime-Stratified ERP Standard Lead-Time Drift Auditor.
- **Live & Offline Adapters (`src/container_tracker/adapters/`):** Offline deterministic fixtures by default; opt-in keyless HTTPS feeds (IMF PortWatch, NOAA NHC, Digitraffic AIS `CC BY 4.0`) plus optional BYOK carrier/aggregator adapters including the Maersk Developer Portal DCSA v2.2 & Vessel Schedules adapter (`docs/MAERSK_API_SETUP.md`).
- **Presentation Layer (`src/container_tracker/render/` + `streamlit_app.py`):** Self-contained, zero-CDN HTML5 Canvas 3D Orthographic Globe & Flat Tactical Map with Nordic Light / Obsidian Dark themes, interactive Column-Mapping Wizard, printable Executive Standup Brief, and thin Streamlit wrapper.

## 2. 5-Clock ETA Reconciliation & Pace Sign Convention

Universal sign convention across all tables, badges, and charts:
- **`-X.Xd` = EARLY / FASTER** than reference clock (emerald)
- **`+X.Xd` = LATE / SLOWER** than reference clock (amber/crimson)

All 5 clocks are aligned at **POD Berth (`VESSEL_POD_BERTH`)** and bridged to the requested target milestone (`CONTAINER_POD_AVAILABLE`, `POD_GATE_OUT`, or `DC_DELIVERY`) via `pod_dwell_days + inland_dray_days` so DC delivery dates never collide raw with vessel berth ETAs:

1. **Clock 1 — ERP / System ETA:** Planned arrival in ERP/TMS (`system_eta_utc`).
2. **Clock 2 — Standard Lead-Time ETA:** Anchor hierarchy (`ATD > ETD > Gate-In > PO Ship`) plus `std_lt_op_days` (+ `std_lt_buf_days`), re-anchored by lifecycle stage (`S0..S8`).
3. **Clock 3 — Live Carrier ETA:** Latest DCSA `EST`/`ACT` carrier milestone (`carrier_eta_utc`).
4. **Clock 4 — AIS / Physics ETA:** Remaining `searoute` nautical miles divided by damped SOG (filtering spoof fixes `>30 kn`, decaying mid-ocean speed toward vessel-class cruise speed, guarding against transshipment detach).
5. **Clock 5 — Risk-Adjusted Expected ETA (`P50 / P80 / P90`):** Confidence-weighted blend of Carrier & AIS clocks plus excess port anchorage congestion (zero double-counting of baseline dwell vs. excess anchorage wait).

### Pace & Silent Slip Rules
- `FASTER`: `diff_exp_vs_sys_days <= -1.0` or `sog_kn > expected_sog_kn + 1.2`
- `ON_PACE`: `-1.0 < diff_exp_vs_sys_days < +1.0`
- `SLOWER`: `+1.0 <= diff_exp_vs_sys_days <= +4.0`
- `LAGGING`: `diff_exp_vs_sys_days > +4.0`
- `SILENT_SLIP`: `T_ais - T_car > 2.0d` (with `ais_confidence >= 0.55` & known rotation), OR transshipment margin `< 18h`, OR required speed to hit carrier ETA `> 22 kn`.

## 3. Risk Scoring, Arrival Waves & Regime-Stratified Calibration

- **Soft-Veto Risk Score:** `R_total = clip(0.65 * sum(w_i * f_i) + 0.35 * max_i(f_i), 0, 100)`. The `0.35 * max` boost surfaces as `veto_pts` on the top driver so driver points sum cleanly to `R_total`.
- **48-Hour Arrival-Wave Crunch Detector:** Sorted sliding two-pointer scan with `bisect_left` / `bisect_right` detects port bunching waves (`>= 3` containers within 48 hours) in `O(M + log N)` per arrival-day bucket rather than cubic rescanning.
- **ERP Std-LT Calibration:** Grouped strictly by `(pol_locode, pod_locode, carrier_scac, route_regime)` with a `sample_size >= 5` guard (`<5` -> `INSUFFICIENT_DATA`). Never blends `SUEZ` and `CAPE` transits into one average.

## 4. Snowflake View Contract

Clean-room SQL templates live in `snowflake/`:
- `snowflake/01_input_view_template.sql` — `V_CONTAINER_TRACKING_INPUT` at composite grain `(shipment_ref, container_id)` with nullable `container_id` for vessel-only rows.
- `snowflake/02_std_lt_and_snapshots.sql` — `T_LANE_STD_LEAD_TIMES` & optional `T_CONTAINER_ETA_SNAPSHOTS`.
- `snowflake/03_calibration_export_view.sql` — `V_STD_LT_CALIBRATION_REVIEW` for ERP governance sign-off.

## 5. Security & Modularity Guardrails

- **TLS & Proxy Safety:** Calls `truststore.inject_into_ssl()` at startup and uses `httpx.Client(trust_env=True)`. Certificate verification is never disabled (`verify=False` is forbidden).
- **CWE-1236 CSV Neutralization & RFC-8259 Escaping:** Exported CSVs neutralize leading formula characters (`=`, `+`, `-`, `@`, `\t`, `\r`); embedded inline `<script>` JSON escapes `</`, `<!--`, `\u2028`, `\u2029` and rejects `NaN`/`Infinity`.
- **Browser-Local Privacy:** Uploaded CSV/TSV files in the standalone HTML Mapping Wizard are parsed entirely in browser memory with zero outbound network calls.
- **Clean-Room Modularity:** Every `.py`, `.sql`, `.js`, and `.css` source file under `src/`, `tests/`, `scripts/`, and `snowflake/` is strictly `< 400` lines, enforced by `make check` and CI.
