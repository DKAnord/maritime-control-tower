"""Maersk Developer Portal DCSA v2.2 Track & Trace + Commercial Vessel Schedules adapter.

Enterprise-safe HTTPS integration using OS native TLS truststore + HTTPS_PROXY
(never disables TLS verification), OAuth2 client_credentials with 60s pre-expiry
refresh, exponential backoff on 429/503, circuit breaker, and FileTTLCache.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from container_tracker.adapters.base import (
    CircuitBreaker,
    FileTTLCache,
    build_corporate_http_client,
    redact_error,
)
from container_tracker.config import AppSettings, get_settings
from container_tracker.models.dcsa import AdapterHealth, DCSAEvent, EventClassifier, EventType

MAERSK_TOKEN_PATH = "/customer-identity/oauth/v2/access_token"
MAERSK_EVENTS_PATH = "/track-and-trace-private/events"
MAERSK_VESSEL_SCHEDULES_PATH = "/ocean/commercial-schedules/dcsa/v1/vessel-schedules"
MAERSK_PORT_SCHEDULES_PATH = "/ocean/commercial-schedules/dcsa/v1/port-schedules"

EVENTS_TTL_SECONDS = 1800.0  # 30m TTL for container events
SCHEDULES_TTL_SECONDS = 10800.0  # 3h TTL for vessel schedules
TOKEN_REFRESH_BUFFER_SECONDS = 60.0
SETUP_DOC_PATH = "docs/MAERSK_API_SETUP.md"

GEMINI_HUB_LOCODES: frozenset[str] = frozenset({"MYTPP", "OMSLL", "MAPTM", "DEBRV", "DKAAR", "DKFRC"})
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 503})
_VOYAGE_KEYS = ("carrierImportVoyageNumber", "carrierExportVoyageNumber", "importVoyageNumber", "exportVoyageNumber")


class MaerskEventsResult(list[DCSAEvent]):
    """`list[DCSAEvent]` carrying structured lookup metadata (including BCO 404 signal)."""

    def __init__(
        self,
        events: list[DCSAEvent] | None = None,
        *,
        bco_restricted: bool = False,
        from_cache: bool = False,
        status_code: int | None = None,
        detail: str = "",
    ) -> None:
        super().__init__(events or [])
        self.bco_restricted, self.from_cache = bco_restricted, from_cache
        self.status_code, self.detail = status_code, detail


def _parse_rfc3339(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _voyage_from(obj: dict[str, Any]) -> str | None:
    return next((str(obj[k]).strip() for k in _VOYAGE_KEYS if str(obj.get(k) or "").strip()), None)


def _normalize_dcsa_event(
    raw: dict[str, Any], *, fallback_cid: str | None = None, fallback_ref: str | None = None
) -> DCSAEvent | None:
    """Normalize a Maersk DCSA v2.2 JSON event into canonical `DCSAEvent`."""
    dt = _parse_rfc3339(raw.get("eventDateTime") or raw.get("eventCreatedDateTime"))
    if dt is None:
        return None
    et_raw = str(raw.get("eventType") or "TRANSPORT").upper()
    event_type = EventType(et_raw) if et_raw in EventType.__members__ else EventType.TRANSPORT
    ec_raw = str(raw.get("eventClassifierCode") or "EST").upper()
    classifier = EventClassifier(ec_raw) if ec_raw in EventClassifier.__members__ else EventClassifier.EST
    event_code = str(
        raw.get("equipmentEventTypeCode") or raw.get("transportEventTypeCode") or raw.get("shipmentEventTypeCode")
        or ("ARRI" if event_type == EventType.TRANSPORT else "LOAD")
    ).upper()
    tcall = raw.get("transportCall") if isinstance(raw.get("transportCall"), dict) else {}
    vessel = tcall.get("vessel") if isinstance(tcall.get("vessel"), dict) else {}
    vessel_imo = str(vessel.get("vesselIMONumber") or tcall.get("vesselIMONumber") or "").strip() or None
    vessel_name = str(vessel.get("vesselName") or tcall.get("vesselName") or "").strip()
    loc = raw.get("eventLocation") if isinstance(raw.get("eventLocation"), dict) else {}
    if not loc and isinstance(tcall.get("location"), dict):
        loc = tcall["location"]
    locode = str(loc.get("UNLocationCode") or tcall.get("UNLocationCode") or "").strip().upper() or None
    loc_name = str(loc.get("locationName") or "").strip() or None
    doc_ref = next((str(d["documentReferenceValue"]) for d in (raw.get("documentReferences") or []) if isinstance(d, dict) and d.get("documentReferenceValue")), fallback_ref)
    eq_ref = str(raw.get("equipmentReference") or fallback_cid or "").strip() or None
    desc = str(raw.get("description") or "").strip() or " ".join(
        p for p in (f"Maersk DCSA {event_type.value} {event_code} ({classifier.value})", f"on {vessel_name}" if vessel_name else "", f"at {locode}" if locode else "") if p
    )
    return DCSAEvent(
        event_id=str(raw.get("eventID") or f"maeu-{eq_ref or vessel_imo or 'ev'}-{event_code}-{int(dt.timestamp())}"),
        event_type=event_type, event_classifier=classifier, event_datetime_utc=dt, event_code=event_code,
        equipment_reference=eq_ref, shipment_ref=doc_ref, carrier_scac="MAEU", vessel_imo=vessel_imo,
        voyage_number=_voyage_from(tcall), location_locode=locode, location_name=loc_name,
        description=desc, source="maersk_dcsa_v22",
    )


def _extract_schedule_calls(payload: Any, vessel_imo: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Flatten DCSA vessel-schedules or port-schedules JSON into `(vessel_meta, call)` pairs."""
    items = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("vesselSchedules"), list):
            for vs in entry["vesselSchedules"]:
                if isinstance(vs, dict):
                    vm = vs.get("vessel") if isinstance(vs.get("vessel"), dict) else {}
                    pairs.extend((vm, c) for c in (vs.get("transportCalls") or vs.get("portCalls") or []) if isinstance(c, dict))
        elif isinstance(entry.get("transportCalls"), list):
            vm = entry.get("vessel") if isinstance(entry.get("vessel"), dict) else {}
            pairs.extend((vm, c) for c in entry["transportCalls"] if isinstance(c, dict))
        elif isinstance(entry.get("timestamps"), list):
            vm = entry.get("vessel") if isinstance(entry.get("vessel"), dict) else {}
            imo_val = str(vm.get("vesselIMONumber") or entry.get("vesselIMONumber") or "").strip()
            if not imo_val or imo_val == vessel_imo:
                pairs.append((vm, entry))
    return pairs


def _normalize_schedule_payload(payload: Any, *, vessel_imo: str, pod_locode: str | None = None) -> list[DCSAEvent]:
    """Normalize Maersk DCSA Commercial Schedules payload into `DCSAEvent` items."""
    all_events: list[DCSAEvent] = []
    target_ports = set(GEMINI_HUB_LOCODES) | ({pod_locode.strip().upper()} if pod_locode else set())
    for vm, call in _extract_schedule_calls(payload, vessel_imo):
        imo = str(vm.get("vesselIMONumber") or call.get("vesselIMONumber") or vessel_imo).strip()
        vname = str(vm.get("name") or vm.get("vesselName") or call.get("vesselName") or "").strip()
        loc = call.get("location") if isinstance(call.get("location"), dict) else {}
        locode = str(loc.get("UNLocationCode") or call.get("UNLocationCode") or "").strip().upper() or None
        loc_name, voyage = str(loc.get("locationName") or "").strip() or None, _voyage_from(call)
        label = f"{vname} ({imo})" if vname else f"IMO {imo}"
        for ts in call.get("timestamps") or []:
            if not isinstance(ts, dict):
                continue
            dt = _parse_rfc3339(ts.get("eventDateTime"))
            code = str(ts.get("eventTypeCode") or ts.get("transportEventTypeCode") or "ARRI").upper()
            if dt is None or code not in {"ARRI", "DEPA"}:
                continue
            ec_raw = str(ts.get("eventClassifierCode") or "EST").upper()
            cls = EventClassifier(ec_raw) if ec_raw in EventClassifier.__members__ else EventClassifier.EST
            all_events.append(
                DCSAEvent(
                    event_id=f"maeu-sched-{imo}-{locode or 'UNK'}-{code}-{int(dt.timestamp())}",
                    event_type=EventType.TRANSPORT, event_classifier=cls, event_datetime_utc=dt,
                    event_code=code, carrier_scac="MAEU", vessel_imo=imo, voyage_number=voyage,
                    location_locode=locode, location_name=loc_name, source="maersk_schedules",
                    description=f"Maersk Vessel Schedule {code} ({cls.value}) for {label} at {locode or 'port'}",
                )
            )
    matched = [ev for ev in all_events if ev.location_locode in target_ports]
    return matched if matched else all_events


class _MaerskOAuthManager:
    """In-memory OAuth2 Client Credentials token manager with 60s pre-expiry refresh."""

    def __init__(self, token_url: str, consumer_key: str, client_id: str, client_secret: str) -> None:
        self.token_url, self.consumer_key, self.client_id, self.client_secret = token_url, consumer_key, client_id, client_secret
        self._access_token: str | None = None
        self._expires_at_monotonic: float = 0.0
        self.last_expires_in: int | None = None

    def invalidate(self) -> None:
        self._access_token, self._expires_at_monotonic = None, 0.0

    def get_token(self, request_fn: Callable[..., httpx.Response], *, force_refresh: bool = False) -> str:
        if not force_refresh and self._access_token and time.monotonic() < (self._expires_at_monotonic - TOKEN_REFRESH_BUFFER_SECONDS):
            return self._access_token
        resp = request_fn(
            "POST", self.token_url,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Consumer-Key": self.consumer_key},
            data={"grant_type": "client_credentials", "client_id": self.client_id, "client_secret": self.client_secret},
        )
        resp.raise_for_status()
        body = resp.json() or {}
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise ValueError("Maersk OAuth2 response missing access_token")
        expires_in = int(float(body.get("expires_in") or 7200))
        self._access_token, self._expires_at_monotonic, self.last_expires_in = token, time.monotonic() + max(60, expires_in), expires_in
        return token


class MaerskApiAdapter:
    """Production-grade Maersk Developer Portal DCSA v2.2 + Vessel Schedules adapter."""

    name: str = "maersk_dcsa_v22"
    label: str = "Maersk DCSA v2.2"

    def __init__(
        self,
        settings: AppSettings | None = None,
        *,
        cache_dir: Path | None = None,
        timeout_seconds: float | None = None,
        max_retries: int = 3,
        base_backoff_seconds: float = 0.5,
        client_factory: Callable[[], httpx.Client] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        cfg = settings or get_settings()
        self.consumer_key, self.client_id, self.client_secret = (cfg.maersk_consumer_key or "").strip(), (cfg.maersk_client_id or "").strip(), (cfg.maersk_client_secret or "").strip()
        self.env, self.base_url, self.customer_code = cfg.maersk_env, cfg.effective_maersk_base_url(), (cfg.maersk_customer_code or "").strip() or None
        self.timeout_seconds = float(timeout_seconds if timeout_seconds is not None else cfg.http_timeout_sec)
        self.max_retries, self.base_backoff_seconds = max(0, max_retries), max(0.0, base_backoff_seconds)
        self._client_factory, self._sleep = client_factory, sleep_fn
        self.cache = FileTTLCache(cache_dir=cache_dir)
        self.breaker = CircuitBreaker(name=self.name, failure_threshold=3, reset_timeout_seconds=300.0)
        self._oauth = _MaerskOAuthManager(f"{self.base_url}{MAERSK_TOKEN_PATH}", self.consumer_key, self.client_id, self.client_secret)
        self.last_bco_restricted, self._last_mode, self._last_latency_ms, self._last_as_of, self._last_message = False, None, None, None, ""

    @property
    def is_configured(self) -> bool:
        """Return True when Consumer-Key and OAuth2 client credentials are present."""
        return bool(self.consumer_key and self.client_id and self.client_secret)

    def _new_client(self) -> httpx.Client:
        return self._client_factory() if self._client_factory else build_corporate_http_client(timeout_seconds=self.timeout_seconds)

    def _record_error(self, label: str, exc: Exception, t0: float) -> None:
        self.breaker.record_failure(redact_error(exc))
        self._last_mode, self._last_latency_ms = "error", round((time.perf_counter() - t0) * 1000.0, 1)
        self._last_message = f"{label} ({type(exc).__name__})."

    def _send_with_backoff(self, client: httpx.Client, method: str, url: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            resp = client.request(method, url, **kwargs)
            if resp.status_code not in _RETRYABLE_STATUS_CODES or attempt == self.max_retries:
                return resp
            try:
                delay = min(8.0, max(0.1, float(resp.headers.get("Retry-After", ""))))
            except ValueError:
                delay = self.base_backoff_seconds * (2**attempt)
            self._sleep(delay)
        raise RuntimeError("Unreachable backoff termination")  # pragma: no cover

    def _authed_get(self, client: httpx.Client, path: str, *, params: dict[str, str], api_version: str) -> httpx.Response:
        def _req(method: str, url: str, **kw: Any) -> httpx.Response:
            return self._send_with_backoff(client, method, url, **kw)

        headers = {"Consumer-Key": self.consumer_key, "Authorization": f"Bearer {self._oauth.get_token(_req)}", "API-Version": api_version}
        resp = _req("GET", f"{self.base_url}{path}", params=params, headers=headers)
        if resp.status_code == 401:
            self._oauth.invalidate()
            headers["Authorization"] = f"Bearer {self._oauth.get_token(_req, force_refresh=True)}"
            resp = _req("GET", f"{self.base_url}{path}", params=params, headers=headers)
        return resp

    def fetch_container_events(
        self, container_id: str | None = None, bl_ref: str | None = None, booking_ref: str | None = None
    ) -> MaerskEventsResult:
        """Fetch Maersk DCSA v2.2 container/B/L/booking events (30m cache, 404 -> bco_restricted)."""
        self.last_bco_restricted = False
        params = {k: v for k, v in (("equipmentReference", (container_id or "").strip().upper()), ("transportDocumentReference", (bl_ref or "").strip()), ("carrierBookingReference", (booking_ref or "").strip())) if v}
        if not params or not self.is_configured or not self.breaker.allow_request():
            return MaerskEventsResult([], detail="unconfigured_or_unavailable")

        cache_key = f"maersk:events:{sorted(params.items())}"
        cached = self.cache.get(cache_key, ttl_seconds=EVENTS_TTL_SECONDS)
        if isinstance(cached, dict):
            evs = [DCSAEvent.model_validate(item) for item in cached.get("events", [])]
            self.last_bco_restricted, self._last_mode, self._last_as_of = bool(cached.get("bco_restricted", False)), "cached", datetime.now(UTC)
            self._last_message = f"Served {len(evs)} Maersk DCSA v2.2 event(s) from 30m cache."
            return MaerskEventsResult(evs, bco_restricted=self.last_bco_restricted, from_cache=True, status_code=cached.get("status_code"))

        t0 = time.perf_counter()
        try:
            with self._new_client() as client:
                resp = self._authed_get(client, MAERSK_EVENTS_PATH, params=params, api_version="2")
            self._last_latency_ms, self._last_as_of = round((time.perf_counter() - t0) * 1000.0, 1), datetime.now(UTC)
            if resp.status_code == 404:
                self.breaker.record_success()
                self.last_bco_restricted, self._last_mode = True, "live"
                self._last_message = "HTTP 404 (BCO party-scoped or unknown ref) — fallback to Vessel Schedules."
                self.cache.set(cache_key, {"events": [], "bco_restricted": True, "status_code": 404})
                return MaerskEventsResult([], bco_restricted=True, status_code=404, detail="bco_party_scoped_404")
            resp.raise_for_status()
            body = resp.json()
            raw_list = (body.get("events") or []) if isinstance(body, dict) else (body if isinstance(body, list) else [])
            events = [ev for raw in raw_list if isinstance(raw, dict) and (ev := _normalize_dcsa_event(raw, fallback_cid=container_id, fallback_ref=bl_ref or booking_ref)) is not None]
            self.breaker.record_success()
            self._last_mode, self._last_message = "live", f"Fetched {len(events)} Maersk DCSA v2.2 event(s)."
            self.cache.set(cache_key, {"events": [e.model_dump(mode="json") for e in events], "bco_restricted": False, "status_code": 200})
            return MaerskEventsResult(events, bco_restricted=False, status_code=resp.status_code)
        except Exception as exc:
            self._record_error("Maersk Track & Trace error", exc, t0)
            return MaerskEventsResult([], detail=f"error:{type(exc).__name__}")

    def fetch_vessel_schedule(
        self, vessel_imo: str, pod_locode: str | None = None, voyage_no: str | None = None
    ) -> list[DCSAEvent]:
        """Fetch live Maersk Vessel/Port Schedules for an IMO at POD + Gemini hubs (3h cache)."""
        imo, pod = vessel_imo.strip(), (pod_locode.strip().upper() if pod_locode else None)
        if not imo or not self.is_configured or not self.breaker.allow_request():
            return []
        cache_key = f"maersk:schedule:{imo}:{pod or '*'}:{voyage_no or '*'}"
        cached = self.cache.get(cache_key, ttl_seconds=SCHEDULES_TTL_SECONDS)
        if isinstance(cached, list):
            self._last_mode, self._last_as_of = "cached", datetime.now(UTC)
            self._last_message = f"Served {len(cached)} Maersk Vessel Schedule event(s) from 3h cache."
            return [DCSAEvent.model_validate(item) for item in cached]

        params = {"vesselIMONumber": imo} | ({"carrierVoyageNumber": voyage_no.strip()} if voyage_no and voyage_no.strip() else {})
        t0 = time.perf_counter()
        try:
            with self._new_client() as client:
                resp = self._authed_get(client, MAERSK_VESSEL_SCHEDULES_PATH, params=params, api_version="1")
                payload: Any = None
                if resp.status_code == 404 and pod:
                    p_resp = self._authed_get(client, MAERSK_PORT_SCHEDULES_PATH, params={"UNLocationCode": pod}, api_version="1")
                    if p_resp.status_code != 404:
                        p_resp.raise_for_status()
                        payload = p_resp.json()
                elif resp.status_code != 404:
                    resp.raise_for_status()
                    payload = resp.json()
            self._last_latency_ms, self._last_as_of = round((time.perf_counter() - t0) * 1000.0, 1), datetime.now(UTC)
            events = _normalize_schedule_payload(payload, vessel_imo=imo, pod_locode=pod) if payload else []
            self.breaker.record_success()
            self._last_mode, self._last_message = "live", f"Fetched {len(events)} Maersk schedule event(s) for IMO {imo}."
            self.cache.set(cache_key, [e.model_dump(mode="json") for e in events])
            return events
        except Exception as exc:
            self._record_error("Maersk Vessel Schedules error", exc, t0)
            return []

    def fetch_events(self, container_ids: list[str]) -> tuple[list[DCSAEvent], AdapterHealth]:
        """Batch-fetch DCSA events conforming to `CarrierEventProvider` protocol."""
        if not self.is_configured:
            return [], self.health()
        return [ev for cid in container_ids[:25] for ev in self.fetch_container_events(container_id=cid)], self.health()

    def health(self) -> AdapterHealth:
        """Return current adapter health & setup guidance for UI Feeds popover & Doctor."""
        if not self.is_configured:
            return AdapterHealth(name=self.label, provider=self.name, mode="unconfigured", ok=True, message="Maersk DCSA v2.2 keys not configured (offline/synthetic fallback active).", setup_hint=f"See {SETUP_DOC_PATH} — set MAERSK_CONSUMER_KEY, MAERSK_CLIENT_ID & MAERSK_CLIENT_SECRET.")
        if self.breaker.is_open():
            return AdapterHealth(name=self.label, provider=self.name, mode="error", ok=False, latency_ms=self._last_latency_ms, data_as_of=self._last_as_of, message=f"Circuit open ({self.breaker.status_summary()}).", setup_hint=f"Check network/credentials per {SETUP_DOC_PATH}.")
        mode = self._last_mode if self._last_mode in {"live", "cached", "error"} else "live"
        return AdapterHealth(name=self.label, provider=self.name, mode=mode, ok=(mode != "error"), latency_ms=self._last_latency_ms, data_as_of=self._last_as_of, message=self._last_message or f"Maersk DCSA v2.2 configured ({self.env}, ready for live enrichment).", setup_hint=None if mode != "error" else f"Verify OAuth2 keys & Customer Code in {SETUP_DOC_PATH}.")  # type: ignore[arg-type]

    def check_connectivity(self) -> dict[str, Any]:
        """Run diagnostic check for `python -m container_tracker doctor`."""
        missing = [k for k, v in (("MAERSK_CONSUMER_KEY", self.consumer_key), ("MAERSK_CLIENT_ID", self.client_id), ("MAERSK_CLIENT_SECRET", self.client_secret)) if not v]
        base = {"env": self.env, "base_url": self.base_url, "setup_doc": SETUP_DOC_PATH}
        if missing:
            return base | {"status": "unconfigured", "ok": True, "configured": False, "latency_ms": None, "missing_vars": missing, "message": f"Maersk API unconfigured (missing {', '.join(missing)}). Follow {SETUP_DOC_PATH} for $0 BCO credentials."}
        t0 = time.perf_counter()
        try:
            with self._new_client() as client:
                self._oauth.get_token(lambda m, u, **kw: self._send_with_backoff(client, m, u, **kw), force_refresh=True)
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            self._last_latency_ms, self._last_as_of, self._last_mode, self._last_message = ms, datetime.now(UTC), "live", f"OAuth2 token verified ({ms} ms)."
            return base | {"status": "ok", "ok": True, "configured": True, "latency_ms": ms, "token_expires_in": self._oauth.last_expires_in, "customer_code": self.customer_code, "message": f"Maersk OAuth2 token acquired ({self.env}, {ms} ms)."}
        except Exception as exc:
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return base | {"status": "error", "ok": False, "configured": True, "latency_ms": ms, "message": f"Maersk OAuth2 token request failed ({type(exc).__name__}, {ms} ms). Check {SETUP_DOC_PATH}."}
