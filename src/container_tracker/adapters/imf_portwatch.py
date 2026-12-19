"""IMF PortWatch keyless ArcGIS HTTPS client with 6h TTL cache & offline fallback."""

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
from container_tracker.adapters.mock_live import (
    default_chokepoints,
    default_port_congestions,
)
from container_tracker.models.dcsa import AdapterHealth
from container_tracker.models.domain import ChokepointSignal, PortCongestion, WeatherAlert

CHOKEPOINTS_URL = (
    "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
    "Daily_Chokepoints_Data/FeatureServer/0/query"
)
PORTS_URL = (
    "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
    "Daily_Ports_Data/FeatureServer/0/query"
)

# Map PortWatch chokepoint names (lowercased substrings) to internal chokepoint IDs.
_CHOKEPOINT_NAME_MAP: dict[str, str] = {
    "suez": "suez",
    "bab el-mandeb": "bab_el_mandeb",
    "bab el mandeb": "bab_el_mandeb",
    "cape of good hope": "cape_good_hope",
    "hormuz": "hormuz",
    "malacca": "malacca",
    "panama": "panama",
    "taiwan": "taiwan_strait",
    "gibraltar": "gibraltar",
}

_PORT_NAME_MAP: dict[str, str] = {
    "rotterdam": "NLRTM",
    "hamburg": "DEHAM",
    "antwerp": "BEANR",
    "singapore": "SGSIN",
    "shanghai": "CNSHA",
    "ningbo": "CNNGB",
    "yantian": "CNYTN",
    "shenzhen": "CNSZX",
    "los angeles": "USLAX",
    "long beach": "USLGB",
    "savannah": "USSAV",
    "new york": "USNYC",
    "cape town": "ZACPT",
    "balboa": "PABLB",
    "tokyo": "JPTYO",
    "aarhus": "DKAAR",
}

_SIX_HOURS_SEC = 6 * 3600.0


def _parse_arcgis_date(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # ArcGIS epoch milliseconds
        sec = value / 1000.0 if value > 1e11 else float(value)
        return datetime.fromtimestamp(sec, tz=UTC)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _match_chokepoint_id(raw_name: str) -> str | None:
    low = raw_name.lower()
    for needle, cid in _CHOKEPOINT_NAME_MAP.items():
        if needle in low:
            return cid
    return None


def _match_port_locode(raw_name: str) -> str | None:
    low = raw_name.lower()
    for needle, locode in _PORT_NAME_MAP.items():
        if needle in low:
            return locode
    return None


class ImfPortWatchAdapter:
    """Commercial-safe public-sector IMF PortWatch ArcGIS FeatureServer adapter."""

    name: str = "imf_portwatch"

    def __init__(
        self,
        cache: FileTTLCache | None = None,
        cache_dir: Path | None = None,
        timeout_seconds: float = 6.0,
        ttl_seconds: float = _SIX_HOURS_SEC,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self.cache = cache or FileTTLCache(cache_dir=cache_dir)
        self.timeout_seconds = timeout_seconds
        self.ttl_seconds = ttl_seconds
        self.breaker = breaker or CircuitBreaker(name="imf_portwatch")

    def _query_arcgis(self, url: str, result_record_count: int = 120) -> list[dict[str, Any]]:
        params = {
            "where": "1=1",
            "outFields": "*",
            "orderByFields": "date DESC",
            "resultRecordCount": str(result_record_count),
            "f": "json",
        }
        with build_corporate_http_client(timeout_seconds=self.timeout_seconds) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        features = data.get("features") or []
        return [f.get("attributes", {}) for f in features if isinstance(f, dict)]

    def _apply_chokepoint_rows(
        self,
        rows: list[dict[str, Any]],
        baseline: list[ChokepointSignal],
    ) -> tuple[list[ChokepointSignal], datetime | None]:
        by_id: dict[str, list[dict[str, Any]]] = {}
        latest_dt: datetime | None = None
        for row in rows:
            raw_name = str(row.get("portname") or row.get("chokepoint") or row.get("name") or "")
            cid = _match_chokepoint_id(raw_name)
            if not cid:
                continue
            by_id.setdefault(cid, []).append(row)
            dt = _parse_arcgis_date(row.get("date"))
            if dt and (latest_dt is None or dt > latest_dt):
                latest_dt = dt

        updated: list[ChokepointSignal] = []
        for item in baseline:
            obs = by_id.get(item.id)
            if not obs:
                updated.append(item)
                continue
            recent_vals = [
                float(val)
                for r in obs[:7]
                if (val := (r["n_container"] if r.get("n_container") is not None else r.get("n_total"))) is not None
            ]
            if not recent_vals:
                updated.append(item)
                continue
            avg_recent = sum(recent_vals) / len(recent_vals)
            obs_dt = _parse_arcgis_date(obs[0].get("date")) or latest_dt
            # Compare against historical expectation encoded in baseline
            expected_daily = max(8.0, 25.0 if item.id in {"suez", "bab_el_mandeb", "panama"} else 35.0)
            pct_change = round(((avg_recent - expected_daily) / expected_daily) * 100.0, 1)
            pct_change = max(-85.0, min(90.0, pct_change))
            disruption = item.disruption_score
            status = item.status
            if item.id in {"suez", "bab_el_mandeb"} and pct_change < -30.0:
                disruption = min(95.0, max(75.0, abs(pct_change) * 1.25))
                status = "CRITICAL"
            elif pct_change < -15.0:
                disruption = max(45.0, min(74.0, abs(pct_change) * 1.8))
                status = "ELEVATED"
            updated.append(
                item.model_copy(
                    update={
                        "disruption_score": round(disruption, 1),
                        "status": status,
                        "transit_change_pct": pct_change,
                        "source": "imf_portwatch",
                        "data_as_of": obs_dt or item.data_as_of,
                        "summary": (
                            f"IMF PortWatch 7d avg {avg_recent:.1f} vessel calls/day "
                            f"({pct_change:+.1f}% vs baseline)."
                        ),
                    }
                )
            )
        return updated, latest_dt

    def _apply_port_rows(
        self,
        rows: list[dict[str, Any]],
        baseline: list[PortCongestion],
    ) -> tuple[list[PortCongestion], datetime | None]:
        by_loc: dict[str, list[dict[str, Any]]] = {}
        latest_dt: datetime | None = None
        for row in rows:
            raw_name = str(row.get("portname") or row.get("name") or "")
            locode = _match_port_locode(raw_name)
            if not locode:
                continue
            by_loc.setdefault(locode, []).append(row)
            dt = _parse_arcgis_date(row.get("date"))
            if dt and (latest_dt is None or dt > latest_dt):
                latest_dt = dt

        updated: list[PortCongestion] = []
        for port in baseline:
            obs = by_loc.get(port.locode)
            if not obs:
                updated.append(port)
                continue
            calls = [
                float(
                    r["portcalls_container"]
                    if r.get("portcalls_container") is not None
                    else (r.get("portcalls") if r.get("portcalls") is not None else 0.0)
                )
                for r in obs[:7]
            ]
            avg_calls = sum(calls) / max(1, len(calls))
            obs_dt = _parse_arcgis_date(obs[0].get("date")) or latest_dt
            # Slight adjustment to congestion index from observed daily container calls
            adj_index = round(min(96.0, max(18.0, port.congestion_index * 0.7 + avg_calls * 1.6)), 1)
            updated.append(
                port.model_copy(
                    update={
                        "congestion_index": adj_index,
                        "source": "imf_portwatch",
                        "data_as_of": obs_dt or port.data_as_of,
                    }
                )
            )
        return updated, latest_dt

    def fetch_risk_signals(
        self,
    ) -> tuple[
        list[ChokepointSignal],
        list[PortCongestion],
        list[WeatherAlert],
        AdapterHealth,
    ]:
        """Fetch live/cached IMF PortWatch chokepoint & port signals with graceful fallback."""
        base_chokes = default_chokepoints()
        base_ports = default_port_congestions()

        cached = self.cache.get("imf_portwatch_signals", self.ttl_seconds)
        if cached is not None:
            chokes = [ChokepointSignal.model_validate(c) for c in cached["chokepoints"]]
            ports = [PortCongestion.model_validate(p) for p in cached["ports"]]
            as_of = _parse_arcgis_date(cached.get("data_as_of"))
            return (
                chokes,
                ports,
                [],
                AdapterHealth(
                    name="IMF PortWatch",
                    provider="imf_portwatch",
                    mode="cached",
                    ok=True,
                    latency_ms=0.5,
                    data_as_of=as_of,
                    message="Serving 6h cached IMF PortWatch ArcGIS signals (weekly Tuesday cadence).",
                ),
            )

        if not self.breaker.allow_request():
            return (
                base_chokes,
                base_ports,
                [],
                AdapterHealth(
                    name="IMF PortWatch",
                    provider="imf_portwatch",
                    mode="fallback",
                    ok=False,
                    message=f"Circuit open ({self.breaker.status_summary()}); using offline baseline.",
                ),
            )

        t0 = time.perf_counter()
        choke_rows: list[dict[str, Any]] | None = None
        port_rows: list[dict[str, Any]] | None = None
        choke_err: Exception | None = None
        port_err: Exception | None = None

        try:
            choke_rows = self._query_arcgis(CHOKEPOINTS_URL, result_record_count=100)
        except Exception as exc:
            choke_err = exc

        try:
            port_rows = self._query_arcgis(PORTS_URL, result_record_count=120)
        except Exception as exc:
            port_err = exc

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if choke_rows is None and port_rows is None:
            err = choke_err or port_err or RuntimeError("PortWatch query failed")
            self.breaker.record_failure(redact_error(err))
            return (
                base_chokes,
                base_ports,
                [],
                AdapterHealth(
                    name="IMF PortWatch",
                    provider="imf_portwatch",
                    mode="fallback",
                    ok=False,
                    latency_ms=elapsed_ms,
                    message=f"Live PortWatch unreachable ({type(err).__name__}); using offline baseline.",
                ),
            )

        chokes, dt_c = (
            self._apply_chokepoint_rows(choke_rows, base_chokes)
            if choke_rows is not None
            else (base_chokes, None)
        )
        ports, dt_p = (
            self._apply_port_rows(port_rows, base_ports)
            if port_rows is not None
            else (base_ports, None)
        )
        latest_dt = max((d for d in (dt_c, dt_p) if d is not None), default=datetime.now(UTC))
        self.breaker.record_success()
        self.cache.set(
            "imf_portwatch_signals",
            {
                "chokepoints": [c.model_dump(mode="json") for c in chokes],
                "ports": [p.model_dump(mode="json") for p in ports],
                "data_as_of": latest_dt.isoformat(),
            },
        )
        if choke_rows is not None and port_rows is not None:
            msg = (
                f"Live ArcGIS snapshot ({len(choke_rows)} chokepoint / "
                f"{len(port_rows)} port records; weekly Tue updates)."
            )
        elif choke_rows is not None:
            msg = (
                f"Live ArcGIS chokepoints ({len(choke_rows)} records); "
                f"ports fallback ({type(port_err).__name__ if port_err else 'unavailable'})."
            )
        else:
            msg = (
                f"Live ArcGIS ports ({len(port_rows or [])} records); "
                f"chokepoints fallback ({type(choke_err).__name__ if choke_err else 'unavailable'})."
            )
        return (
            chokes,
            ports,
            [],
            AdapterHealth(
                name="IMF PortWatch",
                provider="imf_portwatch",
                mode="live",
                ok=True,
                latency_ms=elapsed_ms,
                data_as_of=latest_dt,
                message=msg,
            ),
        )
