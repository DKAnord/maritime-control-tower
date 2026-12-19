# Maersk Developer Portal Setup Guide (DCSA v2.2 + Vessel Schedules)

Connect Maritime Control Tower directly to **A.P. Moller–Maersk's official DCSA APIs** for **$0/month** on your own Beneficial Cargo Owner (BCO) shipments—enterprise-safe, zero-infrastructure, and compatible with TLS-inspecting proxies (Zscaler, Netskope, Palo Alto).

---

## 1. Prerequisites & Security Model

- **Cost:** **$0** for direct Maersk BCO / registered shipper accounts.
- **Transport Security:** Uses Python's OS native certificate store (`truststore`) + standard `HTTPS_PROXY` environment variables. TLS verification is **never** disabled (`verify=False` is forbidden).
- **Local Secrets Only:** Store keys in `.env` (already `.gitignore`d). Never commit credentials or internal customer codes to git.

---

## 2. Register on `developer.maersk.com` (5 Minutes)

1. Go to **https://developer.maersk.com** and sign in with your Maersk.com account (or create one).
2. Open **My Apps -> Create New App** (e.g. `maritime-control-tower-local`).
3. Subscribe your app to **both** API products:
   - **Ocean — Track & Trace (DCSA v2.2)** (`/track-and-trace-private/events`)
     - Returns container-level equipment events (`GTIN`, `LOAD`, `DISC`, `GTOT`) and transport milestones (`DEPA`, `ARRI` with `ACT`/`EST`/`PLN`).
   - **Ocean — Commercial Schedules (DCSA v1)** (`/ocean/commercial-schedules/dcsa/v1/vessel-schedules` & `/port-schedules`)
     - Returns live vessel port-call rotations (`ARRI EST` / `DEPA EST`) by 7-digit IMO—even when a row has no container number or B/L access is restricted.
4. Copy the three credentials generated for your app:
   - **Consumer Key** (`Consumer-Key` header)
   - **OAuth2 Client ID**
   - **OAuth2 Client Secret**

---

## 3. Bind Your Maersk Customer Code (Track & Trace v2.2 vs. Vessel Schedules)

Maersk enforces **BCO party-scoping** on Track & Trace v2.2:

| API Product | Customer Code Binding Required? | Behavior Without Party Access |
| :--- | :--- | :--- |
| **Track & Trace v2.2** (`/track-and-trace-private/events`) | **Yes** — your App/Consumer-Key must be linked to a Maersk Customer Code that appears as Shipper, Consignee, Notify Party, or Booked-By on the Bill of Lading. | Returns **HTTP `404`** (not an outage). Control Tower catches `404` cleanly (`bco_restricted=True`) without tripping the circuit breaker. |
| **Commercial Vessel Schedules** (`/ocean/commercial-schedules/dcsa/v1/vessel-schedules`) | **No** (standard app subscription) | Automatically used as a fallback when Track & Trace returns `404` **or** for vessel-only Snowflake rows that lack a container ID! |

> **Tip:** Request your Maersk account representative or Portal Admin to link your organization's **Customer Code** to your Developer Portal App so you unlock container-level `LOAD`/`DISC`/`GTOT` milestones alongside vessel schedules.

---

## 4. Configure `.env`

Copy `.env.example` to `.env` and populate the Maersk section:

```dotenv
# Primary Carrier: Maersk Developer Portal (DCSA v2.2)
MAERSK_CONSUMER_KEY=your_consumer_key_here
MAERSK_CLIENT_ID=your_oauth2_client_id_here
MAERSK_CLIENT_SECRET=your_oauth2_client_secret_here
MAERSK_ENV=production
MAERSK_BASE_URL=https://api.maersk.com
MAERSK_CUSTOMER_CODE=optional_your_customer_code

# Optional enterprise proxy (only if required by your network)
# HTTPS_PROXY=http://proxy.corp.example:8080
```

- **Sandbox Testing:** Set `MAERSK_ENV=sandbox` (automatically routes default requests to `https://api-stage.maersk.com` unless `MAERSK_BASE_URL` is explicitly overridden).
- **Token Lifecycle:** Tokens are acquired via `POST /customer-identity/oauth/v2/access_token` (`grant_type=client_credentials`), cached in memory, and refreshed automatically **60 seconds before expiry**.
- **Local Caching & Rate Limits:** Container events are cached locally for **30 minutes** (`FileTTLCache`); vessel schedules are cached for **3 hours**. HTTP `429`/`503` responses trigger automatic exponential backoff.

---

## 5. Verify with `doctor` & Run Live Enrichment

Run the built-in Environment & TLS Doctor diagnostic:

```bash
python -m container_tracker doctor
```

Expected output when configured:
- `[OK]   OS TLS Truststore: OS TLS truststore injected via truststore.`
- `[OK]   Maersk DCSA v2.2: Maersk OAuth2 token acquired (production, ... ms).`

If keys are not yet populated, `doctor` reports `unconfigured` cleanly and the Control Tower runs 100% offline/synthetic without errors.

Once `doctor` passes, run live enrichment:

```bash
python -m container_tracker run --source snowflake --live --open
```

---

## 6. How Maersk / Gemini Hub-and-Spoke Feeds the 5-Clock Reconciler

Under the **Maersk / Hapag-Lloyd Gemini Cooperation**, South/SE/East Asia and Mediterranean cargo bound for Denmark (`DKAAR` Aarhus / `DKCPH` Copenhagen) transships through high-reliability mega-hubs rather than direct multi-port loops:

| Hub LOCODE | Hub Name | Corridor Role |
| :--- | :--- | :--- |
| **`MYTPP`** | Port of Tanjung Pelepas, MY | APM Terminals primary SE Asia transshipment hub (`BDCGP` / `VNSGN` / `CNSHA` feeders -> mainline) |
| **`OMSLL`** | Port of Salalah, OM | APM Terminals Arabian Sea hub (`PKKHI` / `PKBQM` / `INNSA` / `INMUN` -> Suez or Cape mainline) |
| **`MAPTM`** | Tanger Med, MA | West Med / Atlantic hub (`TRIZM` & Cape-rerouted mainlines -> North Europe shuttles) |
| **`DEBRV`** | Bremerhaven, DE | North Europe Gemini hub feeding Aarhus (`DKAAR`), Fredericia (`DKFRC`) & Jutland/Zealand DCs |
| **`DKAAR`** | Port of Aarhus, DK | Primary Danish POD (APM Terminals Aarhus — Combined D&D clock starts at discharge) |
| **`DKFRC`** | Port of Fredericia, DK | Secondary Danish POD (ADP Fredericia — Maersk North Europe feeder destination) |

### Mapping to the 5 Clocks

1. **Clock 1 — ERP System ETA:** Your Snowflake/ERP planned arrival date (unchanged baseline).
2. **Clock 2 — Carrier Published ETA:** Updated live from Maersk Track & Trace `TRANSPORT ARRI (EST)` at POD—or automatically filled from **Maersk Vessel Schedules** (`ARRI EST` at `DKAAR` + hub calls at `MYTPP`/`OMSLL`/`MAPTM`/`DEBRV`) on BCO `404` or vessel-only rows!
3. **Clock 3 — Physics / AIS Pace ETA:** Independently calculated from vessel position, SOG, sea-lane distance (`searoute`), and Suez vs. Cape regime—catching **Silent Slips** even before Maersk pushes a schedule update.
4. **Clock 4 — Regime Standard Lead-Time (Std-LT):** Historical P50/P80 corridor benchmark (e.g. `PKKHI -> DKAAR` Suez vs. Cape).
5. **Clock 5 — Reconciled Expected ETA (P50 / P80):** Blends live Maersk milestones + hub transshipment dwell (`MYTPP`/`OMSLL`/`MAPTM`/`DEBRV`) + POD congestion into one actionable ETA and **D&D Cliff** timer (`DISC ACT` -> `GTOT ACT`).

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `401 Unauthorized` | Invalid `MAERSK_CLIENT_ID` / `MAERSK_CLIENT_SECRET` or wrong `MAERSK_ENV` (`production` vs `sandbox`). | Verify app environment on `developer.maersk.com` and re-run `doctor`. |
| `403 Forbidden` | App not subscribed to Track & Trace v2.2 or Commercial Schedules v1. | Subscribe app to both API products in Developer Portal. |
| `404 Not Found` on Track & Trace | Shipment B/L is not bound to your App's Maersk Customer Code (e.g. third-party freight forwarder House B/L). | Adapter automatically returns `bco_restricted=True` and falls back to Vessel Schedules. Bind your Customer Code for container-level events. |
| `ConnectError` / TLS error | Proxy or firewall blocking `api.maersk.com:443`. | Set `HTTPS_PROXY` in `.env`, confirm `truststore` is installed, and verify `api.maersk.com` allowlist with IT. |
