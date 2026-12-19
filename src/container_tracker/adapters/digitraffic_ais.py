"""Digitraffic Finland (CC BY 4.0) keyless HTTPS AIS vessel snapshot adapter."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from container_tracker.adapters.base import (
    CircuitBreaker,
    FileTTLCache,
    build_corporate_http_client,
    redact_error,
)
from container_tracker.models.dcsa import AdapterHealth, TelemetryMode
from container_tracker.models.domain import RouteRegime, VesselPosition

DIGITRAFFIC_AIS_LOCATIONS_URL = "https://meri.digitraffic.fi/api/ais/v1/locations"
_FIVE_MIN_SEC = 300.0

_NAV_STATUS_MAP: dict[int, str] = {
    0: "Under way using engine",
    1: "At anchor",
    2: "Not under command",
    3: "Restricted manoeuvrability",
    5: "Moored",
    8: "Under way sailing",
}


def _parse_digitraffic_features(
    payload: dict[str, Any],
    mmsi_to_imo: dict[str, str] | None = None,
    max_vessels: int = 50,
) -> list[VesselPosition]:
    now_utc = datetime.now(UTC)
    positions: list[VesselPosition] = []
    features = payload.get("features") or []
    for feat in features:
        if not isinstance(feat, dict):
            continue
        mmsi = str(feat.get("mmsi") or feat.get("properties", {}).get("mmsi") or "")
        if not mmsi:
            continue
        if mmsi_to_imo and mmsi not in mmsi_to_imo:
            continue
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue
        lon, lat = float(coords[0]), float(coords[1])
        props = feat.get("properties") or {}
        sog = float(props.get("sog") or 0.0)
        cog = float(props.get("cog") or 0.0) % 360.0
        nav_code = int(props.get("navStat") or 0)
        ts_ms = props.get("timestampExternal")
        updated_utc = (
            datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=UTC)
            if isinstance(ts_ms, (int, float)) and ts_ms > 0
            else now_utc
        )
        age_hrs = max(0.0, (now_utc - updated_utc).total_seconds() / 3600.0)
        mode = TelemetryMode.SPOOF_SUSPECT if sog > 30.0 else TelemetryMode.LIVE_COASTAL_AIS
        imo = (mmsi_to_imo or {}).get(mmsi, f"MMSI{mmsi}")
        positions.append(
            VesselPosition(
                imo=imo,
                mmsi=mmsi,
                vessel_name=f"MMSI-{mmsi}",
                lat=lat,
                lon=lon,
                sog_kn=round(sog, 2),
                cog_deg=round(cog, 1),
                expected_sog_kn=16.5,
                nav_status=_NAV_STATUS_MAP.get(nav_code, "Under way using engine"),
                telemetry_mode=mode,
                fix_age_hours=round(age_hrs, 2),
                route_regime=RouteRegime.DIRECT,
                last_updated_utc=updated_utc,
            )
        )
        if len(positions) >= max_vessels:
            break
    return positions


class DigitrafficAisAdapter:
    """Commercial-safe (CC BY 4.0) keyless Baltic/Nordic HTTPS AIS client."""

    name: str = "digitraffic_ais"

    def __init__(
        self,
        cache: FileTTLCache | None = None,
        cache_dir: Path | None = None,
        timeout_seconds: float = 6.0,
        ttl_seconds: float = _FIVE_MIN_SEC,
        breaker: CircuitBreaker | None = None,
        mmsi_to_imo: dict[str, str] | None = None,
    ) -> None:
        self.cache = cache or FileTTLCache(cache_dir=cache_dir)
        self.timeout_seconds = timeout_seconds
        self.ttl_seconds = ttl_seconds
        self.breaker = breaker or CircuitBreaker(name="digitraffic_ais")
        self.mmsi_to_imo = mmsi_to_imo or {}

    def fetch_positions(
        self,
        imos: list[str] | None = None,
        mmsi_to_imo: dict[str, str] | None = None,
    ) -> tuple[list[VesselPosition], AdapterHealth]:
        """Fetch live coastal AIS snapshot from Digitraffic Finland with graceful fallback."""
        mapping = mmsi_to_imo if mmsi_to_imo is not None else self.mmsi_to_imo
        if imos and mapping:
            imo_set = set(imos)
            mapping = {m: i for m, i in mapping.items() if i in imo_set}

        cached = self.cache.get("digitraffic_ais_raw", self.ttl_seconds)
        if cached is not None:
            positions = _parse_digitraffic_features(cached["payload"], mmsi_to_imo=mapping or None)
            as_of = datetime.fromisoformat(cached["fetched_at"])
            return positions, AdapterHealth(
                name="Digitraffic AIS (Baltic)",
                provider="digitraffic_ais",
                mode="cached",
                ok=True,
                latency_ms=0.4,
                data_as_of=as_of,
                message=f"Cached Digitraffic CC BY 4.0 AIS snapshot ({len(positions)} matched).",
            )

        if not self.breaker.allow_request():
            return [], AdapterHealth(
                name="Digitraffic AIS (Baltic)",
                provider="digitraffic_ais",
                mode="fallback",
                ok=False,
                message=f"Circuit open ({self.breaker.status_summary()}); skipping live AIS.",
            )

        t0 = time.perf_counter()
        try:
            headers = {
                "Digitraffic-User": "ContainerControlTower/0.1",
                "Accept-Encoding": "gzip",
            }
            with build_corporate_http_client(
                timeout_seconds=self.timeout_seconds,
                headers=headers,
            ) as client:
                resp = client.get(DIGITRAFFIC_AIS_LOCATIONS_URL)
                resp.raise_for_status()
                payload = resp.json()
            now_utc = datetime.now(UTC)
            self.breaker.record_success()
            all_features = payload.get("features") or []
            # Match mmsi_to_imo across the FULL live feature list before trimming for cache
            positions = _parse_digitraffic_features(
                {"features": all_features},
                mmsi_to_imo=mapping or None,
            )
            if mapping:
                matched_feats = [
                    feat
                    for feat in all_features
                    if isinstance(feat, dict)
                    and str(feat.get("mmsi") or (feat.get("properties") or {}).get("mmsi") or "") in mapping
                ]
                matched_ids = {id(f) for f in matched_feats}
                remainder = [f for f in all_features if id(f) not in matched_ids]
                trimmed = {"features": matched_feats + remainder[: max(0, 500 - len(matched_feats))]}
            else:
                trimmed = {"features": all_features[:500]}
            self.cache.set(
                "digitraffic_ais_raw",
                {"payload": trimmed, "fetched_at": now_utc.isoformat()},
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return positions, AdapterHealth(
                name="Digitraffic AIS (Baltic)",
                provider="digitraffic_ais",
                mode="live",
                ok=True,
                latency_ms=elapsed_ms,
                data_as_of=now_utc,
                message=(
                    f"Live Digitraffic CC BY 4.0 snapshot "
                    f"({len(positions)} fleet matches from {len(all_features)} vessels)."
                ),
            )
        except Exception as exc:
            self.breaker.record_failure(redact_error(exc))
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return [], AdapterHealth(
                name="Digitraffic AIS (Baltic)",
                provider="digitraffic_ais",
                mode="fallback",
                ok=False,
                latency_ms=elapsed_ms,
                message=f"Digitraffic AIS unreachable ({type(exc).__name__}); using synthetic/local AIS.",
            )
