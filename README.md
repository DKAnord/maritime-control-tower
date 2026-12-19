# Maritime Control Tower

**Enterprise-safe, zero-infrastructure Ocean Container Control Tower & 5-Clock ETA Intelligence.**

Tracks containerized ocean freight across **5 reconciled ETA clocks** (ERP System ETA, Standard Lead-Time ETA, Live Carrier ETA, AIS/Physics ETA, and Risk-Adjusted P50/P80/P90 Expected ETA), renders a **self-contained, zero-CDN HTML5 3D Orthographic Globe & Tactical Maritime Radar**, detects 48-hour destination arrival-wave crunches, and audits ERP Standard Lead-Time calibration by `(POL, POD, Carrier, Route Regime)`.

> **Live Demo (Zero Install, 100% Browser-Local):** Try it live at **[dkanord.github.io/maritime-control-tower](https://dkanord.github.io/maritime-control-tower/)** (source: **[github.com/DKAnord/maritime-control-tower](https://github.com/DKAnord/maritime-control-tower)**) — or open [`docs/index.html`](docs/index.html) directly in any modern browser. It lands straight into the interactive **3D Orthographic Globe / 5-Clock ETA Radar** preloaded with a balanced **42-container global synthetic fleet** (14 vessels, 6 carriers, 9 trade corridors) plus a 1-click **Load Your Own CSV** Column-Mapping Wizard that parses everything locally in browser memory.

---

## 5-Clock ETA Reconciliation Architecture

```mermaid
flowchart LR
    ERP["Clock 1: ERP / System ETA\n(Planned Arrival)"] --> RECON["5-Clock Reconciler\n(Aligned at POD Berth &\nBridged to Target Milestone)"]
    STDLT["Clock 2: Standard LT ETA\n(ATD/ETD + Regime Std-LT)"] --> RECON
    CAR["Clock 3: Live Carrier ETA\n(DCSA v2.2 EST/ACT or Schedules)"] --> RECON
    AIS["Clock 4: AIS / Physics ETA\n(searoute NM / Damped SOG)"] --> RECON
    PORT["Port Congestion & Storms\n(Excess Anchorage Wait)"] --> RECON
    RECON --> P50["Clock 5: Expected ETA\nP50 / P80 / P90 + Pace Badge"]
    P50 --> RISK["7-Factor Soft-Veto Risk,\nD&D Holiday Clock & Silent Slips"]
    P50 --> WAVES["48h Arrival-Wave\nCrunch Detector"]
```

Universal sign convention across all tables, badges, and radar pace tethers:
- **`-X.Xd` (Emerald — `FASTER`):** Ahead of ERP/planned clock.
- **`±1.0d` (Slate/Cyan — `ON_PACE`):** Tracking within schedule tolerance.
- **`+X.Xd` (Amber/Crimson — `SLOWER` / `LAGGING`):** Trailing ERP/planned clock.
- **`⚡ SILENT_SLIP`:** AIS physics trails carrier ETA by `> 2.0d`, transshipment connect margin `< 18h`, or required speed exceeds `22 kn`.

---

## Engineering & Performance Benchmarks

| Optimization | Before | After | Key Mechanism |
|---|---|---|---|
| **48h Port Arrival-Wave Crunch Detector** | `O(N³)` · `5.96s` | `O(M + log N)` · `8.3ms` | Sorted sliding two-pointer scan with `bisect_left` / `bisect_right` |
| **1,000-Container Reconciliation Engine** | `27s` | `1.08s` | Cached `searoute` geometries, vectorized aggregation & lean payload compaction |
| **Standalone Browser Bundle (`docs/index.html`)** | Multi-file Node/CDN app | `~853 KB` single HTML | Inline Natural Earth 110m coastlines, pure-math 3D Canvas globe, zero external CDNs |

---

## Global Demo Fleet & Sample Datasets

All bundled datasets are 100% synthetic (`seed=42`) and cover **56 UN/LOCODE ports** and **9 maritime chokepoints**:

- **Balanced 6-Carrier Mix (42 CTN / 14 Vessels):** `MAEU` (8 CTN, 19.0%), `MSCU` (8 CTN, 19.0%), `CMDU` (7 CTN, 16.7%), `HLCU` (7 CTN, 16.7%), `ONEY` (6 CTN, 14.3%), `COSU` (6 CTN, 14.3%).
- **9 Global Trade Corridors:** `CNSHA→NLRTM` (Suez & Cape side-by-side), `CNYTN→DEHAM` (Suez & Cape), `INNSA→GBFXT` (Cape), `VNSGN→USLAX` (Trans-Pacific Direct), `KRPUS→USNYC` (Panama Canal), `SGSIN→SEGOT` (Cape), `MYTPP→DKAAR` (Suez + `40RF` D&D cliff), `MYTPP→DKFRC` (Cape feeder), and `TRIZM→BEANR` (Mediterranean Direct).
- **Ready-to-Load Sample CSVs:** [`samples/sample_shipments_global.csv`](samples/sample_shipments_global.csv) (12 global shipments with valid ISO 6346 check digits and UN/LOCODE alias normalization) and [`samples/sample_lane_std_lt.csv`](samples/sample_lane_std_lt.csv).

---

## 30-Second Quickstart

### Option A — Zero-Install Single-File HTML (No Python Required)
Visit **[dkanord.github.io/maritime-control-tower](https://dkanord.github.io/maritime-control-tower/)** or open [`docs/index.html`](docs/index.html) directly in your browser:
- Explore the live **3D Orthographic Globe**, pace tethers, day/night terminator, 6 disruption scenarios (*Red Sea*, *Rotterdam Strike*, *Panama Drought*, *US East Strike*, *SCS Typhoon*), and custom what-if shock sliders.
- Click **Load Your Own CSV** (or drag and drop any `.csv`/`.tsv`) to run the fuzzy **Column-Mapping Wizard** (handles EU `;`/`,` decimals, `cp1252` encoding, ISO 6346 Mod-11 checks, and reusable `.json` presets).

Rebuild `docs/index.html` anytime with:
```bash
python scripts/build_demo.py
```

### Option B — Full Python & Streamlit Stack (Enterprise-Safe, Zero-Infrastructure)
Requires **Python 3.11+** (no Docker, no Node.js, no admin rights required).

```bash
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# Offline synthetic control tower HTML
python -m container_tracker demo

# Launch interactive Streamlit app wrapping the embedded radar
python -m container_tracker ui

# Run environment, OS TLS truststore, searoute & HTTPS diagnostics
python -m container_tracker doctor --offline
```

### Option C — Run With Your Own CSV / Excel / Parquet
```bash
python -m container_tracker run \
  --source csv \
  --input samples/sample_shipments_global.csv \
  --std-lt samples/sample_lane_std_lt.csv \
  --milestone pod \
  --output output/fleet_control_tower.html
```

---

## Optional Integrations

- **Live Public Keyless Feeds (`--live`):** IMF PortWatch chokepoint/congestion signals, NOAA NHC active cyclones, and Digitraffic Finland AIS (`CC BY 4.0`). All adapters use circuit breakers, TTL disk caching, and offline fallbacks.
- **BYOK DCSA v2.2 & Maersk Developer Portal:** Optional direct OAuth2 integration for container Track & Trace v2.2 and Commercial Vessel Schedules (automatic vessel-schedule fallback on party-scoped `404` responses). See [`docs/MAERSK_API_SETUP.md`](docs/MAERSK_API_SETUP.md).
- **Snowflake Data Warehouse:** Install `pip install -e ".[snowflake]"`, configure `.env` from `.env.example` (supports `externalbrowser` SSO or RSA key-pair auth), and deploy the clean-room SQL views in [`snowflake/`](snowflake/).

---

## CLI Reference

| Command | Purpose |
|---|---|
| `python -m container_tracker demo` | Run deterministic 42-container global fleet offline and write standalone HTML |
| `python -m container_tracker portable` | Build single-file portable HTML with live 3D Globe + Column-Mapping Wizard |
| `python -m container_tracker run` | Reconcile `synthetic`, `csv`, `excel`, `parquet`, or `snowflake` data with scenario & shock flags |
| `python -m container_tracker delta` | Print daily ETA drift ("What Changed Since `<Date>`") |
| `python -m container_tracker brief` | Generate 1-page printable Executive Standup Brief (Markdown + HTML) |
| `python -m container_tracker calibrate` | Audit ERP Standard Lead Times by route regime (`SUEZ` vs `CAPE` vs `PANAMA`) |
| `python -m container_tracker ui` | Launch thin Streamlit Control Tower app |
| `python -m container_tracker doctor` | Verify Python, OS TLS `truststore`, `HTTPS_PROXY`, `searoute`, Snowflake, and HTTPS feeds |

---

## Security & Quality Guardrails

- **Zero External CDNs & Zero Infrastructure:** Pure HTML5 Canvas + inline Natural Earth 110m coastlines; opens fully offline or as an email attachment.
- **OS TLS Truststore & Proxy Safe:** Injects native OS root certificates via `truststore` and honors `HTTPS_PROXY` — never sets `verify=False`.
- **CWE-1236 CSV Neutralization & RFC-8259 Escaping:** Exported CSVs neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`); inline `<script>` JSON escapes `</`, `<!--`, `\u2028`, `\u2029` and strips `NaN`/`Infinity`.
- **100% Browser-Local CSV Parsing:** Files dropped into the Column-Mapping Wizard never leave the browser.
- **Strict Modularity & CI:** Every authored `.py`, `.sql`, `.js`, and `.css` source file under `src/`, `tests/`, `scripts/`, and `snowflake/` is strictly `< 400` lines, verified by `make check` and GitHub Actions (`.github/workflows/ci.yml`).

Further reading: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/MAERSK_API_SETUP.md`](docs/MAERSK_API_SETUP.md) · [`LICENSE`](LICENSE) (MIT).
