"""Pluggable BYOK commercial-safe HTTPS carrier & vessel AIS adapters.

Supports:
- Direct Carrier DCSA Track & Trace v2.2 (OAuth2 client credentials or API key)
- SafeCube (Sinay) container tracking REST API
- ShipsGo container tracking REST API
- VesselFinder / Datalastic commercial vessel AIS REST APIs

Strictly commercial-safe documented HTTPS REST APIs only (zero scrapers or retired feeds).
"""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from typing import Any

from container_tracker.adapters.base import (
    CircuitBreaker,
    build_corporate_http_client,
    redact_error,
)
from container_tracker.config import AppSettings, get_settings
from container_tracker.models.dcsa import (
    AdapterHealth,
    DCSAEvent,
    EventClassifier,
    EventType,
    TelemetryMode,
)
from container_tracker.models.domain import RouteRegime, VesselPosition


def _parse_iso_dt(value: Any) -> datetime:
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _unconfigured(name: str, provider: str, hint: str) -> AdapterHealth:
    return AdapterHealth(
        name=name, provider=provider, mode="unconfigured", ok=True,
        message=f"Optional BYOK {name} not configured.", setup_hint=hint,
    )


def _live_health(name: str, provider: str, msg: str, t0: float) -> AdapterHealth:
    return AdapterHealth(
        name=name, provider=provider, mode="live", ok=True,
        latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        data_as_of=datetime.now(UTC), message=msg,
    )


def _error_health(name: str, provider: str, msg: str, t0: float | None = None) -> AdapterHealth:
    latency = round((time.perf_counter() - t0) * 1000.0, 1) if t0 is not None else None
    return AdapterHealth(name=name, provider=provider, mode="error", ok=False, latency_ms=latency, message=msg)


class DirectDCSACarrierAdapter:
    """Direct Carrier DCSA Track & Trace v2.2 BYOK HTTPS adapter."""

    name: str = "carrier_dcsa_v22"
    label: str = "Direct Carrier DCSA v2.2"

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        token_url: str | None = None,
        timeout_seconds: float = 8.0,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("DCSA_CARRIER_API_BASE_URL") or os.getenv("DCSA_BASE_URL", "")
        ).rstrip("/")
        self.api_key = api_key or os.getenv("DCSA_API_KEY", "")
        self.client_id = client_id or os.getenv("DCSA_CLIENT_ID", "")
        self.client_secret = client_secret or os.getenv("DCSA_CLIENT_SECRET", "")
        self.token_url = token_url or os.getenv("DCSA_TOKEN_URL", "")
        self.timeout_seconds = timeout_seconds
        self.breaker = CircuitBreaker(name=self.name)

    @property
    def is_configured(self) -> bool:
        has_auth = bool(self.api_key or (self.client_id and self.client_secret and self.token_url))
        return bool(self.base_url and has_auth)

    def _auth_headers(self) -> dict[str, str]:
        if self.api_key:
            return {"Consumer-Key": self.api_key, "X-API-Key": self.api_key}
        with build_corporate_http_client(timeout_seconds=self.timeout_seconds) as client:
            resp = client.post(
                self.token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            resp.raise_for_status()
            token = resp.json().get("access_token", "")
        return {"Authorization": f"Bearer {token}"}

    def fetch_events(self, container_ids: list[str]) -> tuple[list[DCSAEvent], AdapterHealth]:
        """Fetch DCSA v2.2 events for equipment references when credentials are configured."""
        if not self.is_configured:
            return [], _unconfigured(
                self.label, self.name,
                "Set DCSA_CARRIER_API_BASE_URL + DCSA_API_KEY (or DCSA_CLIENT_ID/SECRET/TOKEN_URL) in .env.",
            )
        if not self.breaker.allow_request():
            return [], _error_health(self.label, self.name, f"Circuit open ({self.breaker.status_summary()}).")

        t0 = time.perf_counter()
        events: list[DCSAEvent] = []
        try:
            with build_corporate_http_client(timeout_seconds=self.timeout_seconds, headers=self._auth_headers()) as client:
                for cid in container_ids[:25]:
                    resp = client.get(f"{self.base_url}/events", params={"equipmentReference": cid})
                    if resp.status_code == 404:
                        continue
                    resp.raise_for_status()
                    body = resp.json()
                    raw_events = (body.get("events") or []) if isinstance(body, dict) else (body if isinstance(body, list) else [])
                    for raw in raw_events:
                        if not isinstance(raw, dict):
                            continue
                        et = str(raw.get("eventType", "TRANSPORT")).upper()
                        ec = str(raw.get("eventClassifierCode", "EST")).upper()
                        code = str(
                            raw.get("transportEventTypeCode")
                            or raw.get("equipmentEventTypeCode")
                            or raw.get("shipmentEventTypeCode")
                            or "ARRI"
                        )
                        tcall = raw.get("transportCall") if isinstance(raw.get("transportCall"), dict) else {}
                        ev_loc = raw.get("eventLocation") if isinstance(raw.get("eventLocation"), dict) else {}
                        tc_loc = tcall.get("location") if isinstance(tcall.get("location"), dict) else {}
                        locode = str(ev_loc.get("UNLocationCode") or tc_loc.get("UNLocationCode") or tcall.get("UNLocationCode") or "").strip().upper() or None
                        events.append(
                            DCSAEvent(
                                event_id=str(raw.get("eventID") or f"{cid}-{code}"),
                                event_type=EventType(et) if et in EventType.__members__ else EventType.TRANSPORT,
                                event_classifier=EventClassifier(ec) if ec in EventClassifier.__members__ else EventClassifier.EST,
                                event_datetime_utc=_parse_iso_dt(raw.get("eventDateTime")),
                                event_code=code,
                                equipment_reference=raw.get("equipmentReference") or cid,
                                location_locode=locode,
                                description=str(raw.get("description") or ""),
                                source=self.name,
                            )
                        )
            self.breaker.record_success()
            return events, _live_health(self.label, self.name, f"Fetched {len(events)} DCSA v2.2 events.", t0)
        except Exception as exc:
            self.breaker.record_failure(redact_error(exc))
            return [], _error_health(self.label, self.name, f"DCSA v2.2 failed ({type(exc).__name__}).", t0)


class SafeCubeAdapter:
    """SafeCube (Sinay) commercial multi-carrier container tracking BYOK adapter."""

    name: str = "safecube"
    label: str = "SafeCube (Sinay) Carrier API"
    BASE_URL = "https://api.sinay.ai/container-tracking/api/v2/shipment"

    def __init__(self, api_key: str | None = None, timeout_seconds: float = 8.0) -> None:
        self.api_key = api_key or os.getenv("SAFECUBE_API_KEY", "")
        self.timeout_seconds = timeout_seconds
        self.breaker = CircuitBreaker(name=self.name)

    def fetch_events(self, container_ids: list[str]) -> tuple[list[DCSAEvent], AdapterHealth]:
        """Query SafeCube REST API when SAFECUBE_API_KEY is configured."""
        if not self.api_key:
            return [], _unconfigured(
                self.label,
                self.name,
                "Set SAFECUBE_API_KEY in .env to enable multi-carrier live ETA enrichment.",
            )
        if not self.breaker.allow_request():
            return [], _error_health(self.label, self.name, f"Circuit open ({self.breaker.status_summary()}).")

        t0 = time.perf_counter()
        events: list[DCSAEvent] = []
        try:
            with build_corporate_http_client(
                timeout_seconds=self.timeout_seconds,
                headers={"API_KEY": self.api_key},
            ) as client:
                for cid in container_ids[:20]:
                    resp = client.get(self.BASE_URL, params={"shipmentNumber": cid, "shipmentType": "CT"})
                    if resp.status_code == 404:
                        continue
                    resp.raise_for_status()
                    pod = ((resp.json() or {}).get("route") or {}).get("pod") or {}
                    if pod.get("date"):
                        events.append(
                            DCSAEvent(
                                event_id=f"sc-{cid}-eta",
                                event_type=EventType.TRANSPORT,
                                event_classifier=EventClassifier.EST,
                                event_datetime_utc=_parse_iso_dt(pod["date"]),
                                event_code="ARRI",
                                equipment_reference=cid,
                                location_locode=pod.get("locode"),
                                description="SafeCube predictive POD arrival",
                                source=self.name,
                            )
                        )
            self.breaker.record_success()
            return events, _live_health(
                self.label, self.name, f"SafeCube returned {len(events)} live carrier ETA updates.", t0
            )
        except Exception as exc:
            self.breaker.record_failure(redact_error(exc))
            return [], _error_health(self.label, self.name, f"SafeCube error ({type(exc).__name__}).", t0)


class ShipsGoAdapter:
    """ShipsGo commercial multi-carrier container tracking BYOK adapter."""

    name: str = "shipsgo"
    label: str = "ShipsGo Carrier API"
    BASE_URL = "https://shipsgo.com/api/v1.2/ContainerService/GetContainerInfo"

    def __init__(self, api_key: str | None = None, timeout_seconds: float = 8.0) -> None:
        self.api_key = api_key or os.getenv("SHIPSGO_API_KEY", "")
        self.timeout_seconds = timeout_seconds
        self.breaker = CircuitBreaker(name=self.name)

    def fetch_events(self, container_ids: list[str]) -> tuple[list[DCSAEvent], AdapterHealth]:
        """Query ShipsGo REST API when SHIPSGO_API_KEY is configured."""
        if not self.api_key:
            return [], _unconfigured(
                self.label,
                self.name,
                "Set SHIPSGO_API_KEY in .env to enable ShipsGo container ETA lookup.",
            )
        if not self.breaker.allow_request():
            return [], _error_health(self.label, self.name, f"Circuit open ({self.breaker.status_summary()}).")

        t0 = time.perf_counter()
        events: list[DCSAEvent] = []
        try:
            with build_corporate_http_client(timeout_seconds=self.timeout_seconds) as client:
                for cid in container_ids[:20]:
                    resp = client.get(self.BASE_URL, params={"authCode": self.api_key, "requestId": cid})
                    if resp.status_code == 404:
                        continue
                    resp.raise_for_status()
                    rows = resp.json()
                    row = rows[0] if isinstance(rows, list) and rows else (rows or {})
                    eta_str = row.get("ArrivalDate") or row.get("ETA")
                    if eta_str:
                        events.append(
                            DCSAEvent(
                                event_id=f"sg-{cid}-eta",
                                event_type=EventType.TRANSPORT,
                                event_classifier=EventClassifier.EST,
                                event_datetime_utc=_parse_iso_dt(eta_str),
                                event_code="ARRI",
                                equipment_reference=cid,
                                description="ShipsGo carrier ETA update",
                                source=self.name,
                            )
                        )
            self.breaker.record_success()
            return events, _live_health(
                self.label, self.name, f"ShipsGo returned {len(events)} live carrier updates.", t0
            )
        except Exception as exc:
            self.breaker.record_failure(redact_error(exc))
            return [], _error_health(self.label, self.name, f"ShipsGo error ({type(exc).__name__}).", t0)


class VesselFinderDatalasticAdapter:
    """BYOK VesselFinder / Datalastic commercial AIS lookup by 7-digit IMO."""

    name: str = "commercial_ais_byok"
    label: str = "VesselFinder / Datalastic AIS"
    VESSELFINDER_URL = "https://api.vesselfinder.com/vessels"
    DATALASTIC_URL = "https://api.datalastic.com/api/v0/vessel"

    def __init__(
        self,
        vesselfinder_key: str | None = None,
        datalastic_key: str | None = None,
        timeout_seconds: float = 8.0,
    ) -> None:
        self.vesselfinder_key = vesselfinder_key or os.getenv("VESSELFINDER_API_KEY", "")
        self.datalastic_key = datalastic_key or os.getenv("DATALASTIC_API_KEY", "")
        self.timeout_seconds = timeout_seconds
        self.breaker = CircuitBreaker(name=self.name)

    def fetch_positions(
        self,
        imos: list[str] | None = None,
    ) -> tuple[list[VesselPosition], AdapterHealth]:
        """Lookup vessel positions by IMO via VesselFinder or Datalastic when configured."""
        if not self.vesselfinder_key and not self.datalastic_key:
            return [], _unconfigured(
                self.label, self.name, "Set VESSELFINDER_API_KEY or DATALASTIC_API_KEY in .env for global AIS."
            )
        if not self.breaker.allow_request():
            return [], _error_health(self.label, self.name, f"Circuit open ({self.breaker.status_summary()}).")
        if not imos:
            return [], AdapterHealth(
                name=self.label, provider=self.name, mode="live", ok=True,
                message="Configured; no vessel IMOs supplied for lookup.",
            )

        t0 = time.perf_counter()
        positions: list[VesselPosition] = []
        now_utc = datetime.now(UTC)
        def _mk_pos(imo_v: str, raw: dict[str, Any], vf: bool) -> VesselPosition:
            return VesselPosition(
                imo=imo_v,
                mmsi=str(raw.get("MMSI" if vf else "mmsi") or "") or None,
                vessel_name=str(raw.get("NAME" if vf else "name") or f"IMO-{imo_v}"),
                lat=float(raw.get("LATITUDE" if vf else "lat") or 0.0),
                lon=float(raw.get("LONGITUDE" if vf else "lon") or 0.0),
                sog_kn=float(raw.get("SPEED" if vf else "speed") or 0.0),
                cog_deg=float(raw.get("COURSE" if vf else "course") or 0.0),
                telemetry_mode=TelemetryMode.LIVE_COASTAL_AIS,
                fix_age_hours=0.5,
                raw_destination=raw.get("DESTINATION" if vf else "destination"),
                route_regime=RouteRegime.DIRECT,
                last_updated_utc=now_utc,
            )

        try:
            with build_corporate_http_client(timeout_seconds=self.timeout_seconds) as client:
                if self.vesselfinder_key:
                    resp = client.get(
                        self.VESSELFINDER_URL,
                        params={"userkey": self.vesselfinder_key, "imo": ",".join(imos[:20])},
                    )
                    resp.raise_for_status()
                    for item in resp.json() or []:
                        ais = item.get("AIS") if isinstance(item, dict) else None
                        if isinstance(ais, dict):
                            positions.append(_mk_pos(str(ais.get("IMO", "")), ais, vf=True))
                else:
                    for imo in imos[:15]:
                        resp = client.get(self.DATALASTIC_URL, params={"api-key": self.datalastic_key, "imo": imo})
                        if resp.status_code == 404:
                            continue
                        resp.raise_for_status()
                        d = (resp.json() or {}).get("data") or {}
                        if "lat" in d and "lon" in d:
                            positions.append(_mk_pos(str(d.get("imo", imo)), d, vf=False))
            self.breaker.record_success()
            provider = "vesselfinder" if self.vesselfinder_key else "datalastic"
            return positions, _live_health(self.label, provider, f"Fetched {len(positions)} vessel AIS fixes.", t0)
        except Exception as exc:
            self.breaker.record_failure(redact_error(exc))
            return [], _error_health(self.label, self.name, f"Commercial AIS error ({type(exc).__name__}).", t0)


def collect_byok_adapters(
    settings: AppSettings | None = None,
) -> tuple[list[DirectDCSACarrierAdapter | SafeCubeAdapter | ShipsGoAdapter], VesselFinderDatalasticAdapter]:
    """Instantiate all optional BYOK carrier and commercial AIS adapters from settings/env."""
    cfg = settings or get_settings()
    return (
        [
            DirectDCSACarrierAdapter(
                base_url=cfg.dcsa_carrier_api_base_url, api_key=cfg.dcsa_api_key,
                client_id=cfg.dcsa_client_id, client_secret=cfg.dcsa_client_secret,
                token_url=cfg.dcsa_token_url,
            ),
            SafeCubeAdapter(api_key=cfg.safecube_api_key),
            ShipsGoAdapter(api_key=cfg.shipsgo_api_key),
        ],
        VesselFinderDatalasticAdapter(
            vesselfinder_key=cfg.vesselfinder_api_key, datalastic_key=cfg.datalastic_api_key
        ),
    )
