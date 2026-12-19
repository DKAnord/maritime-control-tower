# LinkedIn Launch Draft — Maritime Control Tower

## Post Copy

Most ocean freight trackers still hand planners one static date—and hide whether a ship is actually slow-steaming off South Africa until the carrier finally updates the PDF three days late.

So I built **Maritime Control Tower**: an open-source, **zero-CDN, enterprise-safe, zero-infrastructure** Ocean Container Control Tower powered by pure Python + a single offline HTML5 Canvas app.

What makes it different from a typical dashboard?
- **5-Clock ETA Reconciliation:** Aligns ERP System ETA, Regime Standard Lead-Time, Live Carrier (DCSA v2.2) ETA, AIS/Physics ETA (`searoute` NM ÷ damped SOG), and Risk-Adjusted `P50 / P80 / P90` Expected ETA at the same milestone before comparing them.
- **Silent Slip Detection:** Flags vessels where physics trails the carrier's promised ETA by `>2 days` or a transshipment connect margin drops below `18h`.
- **Global 3D Orthographic Globe (Zero WebGL, Zero CDNs):** Pure math on HTML5 Canvas with inline Natural Earth coastlines, solar day/night terminator, live pace tethers, and 6 what-if disruption scenarios (*Red Sea Escalation*, *Rotterdam Strike*, *Panama Drought*, *US East Strike*, *SCS Typhoon*).
- **Real Algorithmic Engineering:** Cut 48-hour arrival-wave crunch detection from **O(N³) (`5.96s`) → O(M + log N) (`8.3ms`)** and trimmed the 1,000-container engine from **`27s` → `1.08s`**.
- **Enterprise-Safe by Default:** OS native TLS `truststore` (never `verify=False`), CWE-1236 CSV formula neutralization, strict `<400`-line source files, and a **100% browser-local Column-Mapping Wizard** (your CSV never leaves your laptop).

Try the interactive demo straight in your browser — no Python, no Docker, no API keys needed (42 synthetic containers across 6 global carriers and 9 major trade lanes).

Link in comments 👇

- Live Demo: https://dkanord.github.io/maritime-control-tower/
- GitHub Repo: https://github.com/DKAnord/maritime-control-tower

#SupplyChain #MaritimeLogistics #OceanFreight #Python #DataEngineering #OpenSource #LogisticsTech

---

## 15-Second Screen-Recording Script

- **0:00–0:03 — Hook (Global 3D Globe):** Open `docs/index.html` full-screen in Nordic Light mode. Slowly drag/rotate the 3D Orthographic Globe showing elevated maritime arcs across Asia–Europe, Trans-Pacific, and Panama corridors with glowing pace tethers.
- **0:03–0:06 — Scenario Shock:** Click **`Red Sea`** scenario pill — watch Suez vessels reroute visually around the Cape of Good Hope, KPI counters jump, and D&D exposure climb instantaneously.
- **0:06–0:09 — Silent Slip Inspector:** Click a **`⚡ Slip`** pill in the Priority Triage Rail to open the 5-Clock ETA Inspector and show the AIS physics vs. Carrier ETA divergence.
- **0:09–0:12 — Dark Mode & Waves:** Press **`T`** to toggle **Obsidian Dark** mode, then click **`▲ Analytics Dock` → `Congestion & Waves`** to flash the 48-hour crunch bars and Carrier Scorecard grades.
- **0:12–0:15 — Plug-and-Play Proof:** Click **`📂 Load Your Own CSV`** (or drag `samples/sample_shipments_global.csv` onto the window) so the **Browser-Local Column-Mapping Wizard** pops up cleanly with auto-mapped headers and ISO 6346 Mod-11 checks. Freeze on the clean globe for 1 second.
