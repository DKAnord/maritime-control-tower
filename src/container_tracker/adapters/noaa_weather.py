"""NOAA NHC public-domain tropical cyclone HTTPS adapter with offline fallback."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from container_tracker.adapters.base import (
    CircuitBreaker,
    FileTTLCache,
    build_corporate_http_client,
)
from container_tracker.adapters.mock_live import default_weather_alerts
from container_tracker.models.dcsa import AdapterHealth
from container_tracker.models.domain import ChokepointSignal, PortCongestion, WeatherAlert

NOAA_NHC_CURRENT_STORMS_URL = "https://www.nhc.noaa.gov/CurrentStorms.json"
_ONE_HOUR_SEC = 3600.0


def _severity_from_wind(wind_kn: float) -> str:
    if wind_kn >= 96:
        return "EXTREME"
    if wind_kn >= 64:
        return "WARNING"
    if wind_kn >= 34:
        return "WATCH"
    return "ADVISORY"


def _parse_noaa_storms(payload: dict[str, Any]) -> list[WeatherAlert]:
    alerts: list[WeatherAlert] = []
    for storm in payload.get("activeStorms") or []:
        if not isinstance(storm, dict):
            continue
        lat = storm.get("latitudeNumeric")
        lon = storm.get("longitudeNumeric")
        if lat is None or lon is None:
            continue
        wind_kn = float(storm.get("intensity") or 35.0)
        wave_m = round(min(14.0, max(3.0, wind_kn * 0.13)), 1)
        storm_id = str(storm.get("id") or storm.get("binNumber") or "NOAA-STORM")
        storm_name = str(storm.get("name") or storm_id)
        classification = str(storm.get("classification") or "Cyclone")
        alerts.append(
            WeatherAlert(
                id=storm_id,
                name=f"{classification} {storm_name}".strip(),
                lat=float(lat),
                lon=float(lon),
                radius_km=500.0 if wind_kn >= 64 else 380.0,
                severity=_severity_from_wind(wind_kn),  # type: ignore[arg-type]
                max_wave_m=wave_m,
                max_wind_kn=wind_kn,
                summary=(
                    f"NOAA NHC active {classification} ({wind_kn:.0f} kt max wind, "
                    f"est. {wave_m:.1f}m seas)."
                ),
                source="noaa_nhc",
            )
        )
    return alerts


class NoaaWeatherAdapter:
    """US Public Domain NOAA NHC cyclone & marine storm HTTPS feed."""

    name: str = "noaa_nhc"

    def __init__(
        self,
        cache: FileTTLCache | None = None,
        cache_dir: Path | None = None,
        timeout_seconds: float = 5.0,
        ttl_seconds: float = _ONE_HOUR_SEC,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self.cache = cache or FileTTLCache(cache_dir=cache_dir)
        self.timeout_seconds = timeout_seconds
        self.ttl_seconds = ttl_seconds
        self.breaker = breaker or CircuitBreaker(name="noaa_nhc")

    def fetch_weather_alerts(self) -> tuple[list[WeatherAlert], AdapterHealth]:
        """Fetch active NOAA NHC tropical cyclones, falling back gracefully if offline."""
        cached = self.cache.get("noaa_nhc_storms", self.ttl_seconds)
        if cached is not None:
            alerts = [WeatherAlert.model_validate(a) for a in cached["alerts"]]
            as_of = datetime.fromisoformat(cached["fetched_at"])
            return alerts, AdapterHealth(
                name="NOAA NHC Cyclones",
                provider="noaa_nhc",
                mode="cached",
                ok=True,
                latency_ms=0.3,
                data_as_of=as_of,
                message=f"Serving cached NOAA NHC snapshot ({len(alerts)} active cyclones).",
            )

        if not self.breaker.allow_request():
            return default_weather_alerts(), AdapterHealth(
                name="NOAA NHC Cyclones",
                provider="noaa_nhc",
                mode="fallback",
                ok=False,
                message=f"Circuit open ({self.breaker.status_summary()}); using offline weather fixture.",
            )

        t0 = time.perf_counter()
        try:
            with build_corporate_http_client(timeout_seconds=self.timeout_seconds) as client:
                resp = client.get(NOAA_NHC_CURRENT_STORMS_URL)
                resp.raise_for_status()
                payload = resp.json()
            alerts = _parse_noaa_storms(payload)
            now_utc = datetime.now(UTC)
            self.breaker.record_success()
            self.cache.set(
                "noaa_nhc_storms",
                {
                    "alerts": [a.model_dump(mode="json") for a in alerts],
                    "fetched_at": now_utc.isoformat(),
                },
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            msg = (
                f"Live NOAA NHC feed ({len(alerts)} active tropical systems)."
                if alerts
                else "Live NOAA NHC feed reachable (0 active Atlantic/E. Pacific cyclones)."
            )
            return alerts, AdapterHealth(
                name="NOAA NHC Cyclones",
                provider="noaa_nhc",
                mode="live",
                ok=True,
                latency_ms=elapsed_ms,
                data_as_of=now_utc,
                message=msg,
            )
        except Exception as exc:
            self.breaker.record_failure(str(exc))
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return default_weather_alerts(), AdapterHealth(
                name="NOAA NHC Cyclones",
                provider="noaa_nhc",
                mode="fallback",
                ok=False,
                latency_ms=elapsed_ms,
                message=f"NOAA NHC unreachable ({type(exc).__name__}); using offline weather baseline.",
            )

    def fetch_risk_signals(
        self,
    ) -> tuple[
        list[ChokepointSignal],
        list[PortCongestion],
        list[WeatherAlert],
        AdapterHealth,
    ]:
        """RiskFeedProvider-compatible wrapper returning weather alerts."""
        alerts, health = self.fetch_weather_alerts()
        return [], [], alerts, health
