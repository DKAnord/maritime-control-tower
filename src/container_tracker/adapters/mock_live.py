"""Deterministic offline fixtures for chokepoints, ports, weather, and AIS."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from container_tracker.models.dcsa import AdapterHealth, DCSAEvent, TelemetryMode
from container_tracker.models.domain import (
    ChokepointSignal,
    PortCongestion,
    RouteRegime,
    VesselPosition,
    WeatherAlert,
)

ASSETS_PORTS_PATH = Path(__file__).resolve().parents[3] / "assets" / "ports_unlocode_core.json"

# Fixed reference timestamp for deterministic offline tests & demos.
OFFLINE_FIXTURE_UTC = datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)

_CHOKEPOINT_SUMMARIES: dict[str, str] = {
    "suez": "Container transits -54% vs baseline; major alliances diverting via Cape (+11d).",
    "bab_el_mandeb": "High maritime security advisory; persistent container rerouting via Cape.",
    "cape_good_hope": "Elevated diverted Asia-EU volume (+64% transits); bunker queues at Cape Town.",
    "hormuz": "Heightened naval advisories; moderate schedule buffer recommended.",
    "malacca": "High traffic density; normal transit flow with minor Singapore approach queues.",
    "panama": "Restricted Neopanamax daily slot quota; average +3.2d transit queue.",
    "taiwan_strait": "Periodic seasonal monsoon swells and tactical vessel spacing advisories.",
    "gibraltar": "Normal two-way separation flow; minor Tanger-Med / Algeciras feeder buildup.",
    "skagerrak_kattegat": "Normal Nordic gateway approach to Aarhus, Copenhagen, and Gothenburg; light feeder spacing.",
}

_PORT_OVERRIDES: dict[str, tuple[float, int, float, str, float]] = {
    # locode: (anchorage_wait_days, vessels_waiting, congestion_index, trend, pod_dwell_days)
    # South / SE / East Asia & Turkey sourcing origins & T/S hubs
    "BDCGP": (4.4, 26, 86.0, "WORSENING", 5.8),
    "BDMGL": (2.6, 12, 62.0, "STABLE", 4.8),
    "PKKHI": (2.3, 14, 59.0, "STABLE", 4.6),
    "PKBQM": (2.0, 11, 54.0, "STABLE", 4.4),
    "INNSA": (1.9, 12, 53.0, "STABLE", 4.8),
    "INMUN": (1.4, 8, 42.0, "IMPROVING", 3.9),
    "INMAA": (1.7, 9, 47.0, "STABLE", 4.2),
    "INTUT": (1.5, 7, 43.0, "STABLE", 4.0),
    "LKCMB": (2.8, 21, 73.0, "WORSENING", 3.9),
    "SGSIN": (3.0, 25, 76.0, "WORSENING", 3.5),
    "MYTPP": (2.6, 22, 72.0, "WORSENING", 3.6),
    "OMSLL": (1.5, 9, 44.0, "STABLE", 2.9),
    "MAPTM": (2.3, 17, 64.0, "WORSENING", 3.3),
    "VNSGN": (1.8, 13, 51.0, "STABLE", 4.1),
    "VNHPH": (1.5, 9, 44.0, "STABLE", 3.8),
    "KHKOS": (1.6, 8, 45.0, "STABLE", 3.9),
    "CNSHA": (1.9, 19, 55.0, "STABLE", 3.5),
    "CNNGB": (1.6, 14, 48.0, "STABLE", 3.2),
    "CNYTN": (1.3, 9, 41.0, "IMPROVING", 3.0),
    "CNXMN": (1.2, 8, 39.0, "STABLE", 3.1),
    "TRIZM": (1.1, 7, 36.0, "IMPROVING", 3.3),
    "TRAMB": (1.4, 10, 44.0, "STABLE", 3.6),
    # Northern Europe & Denmark gateways
    "NLRTM": (3.5, 22, 78.0, "WORSENING", 4.7),
    "DEHAM": (3.2, 18, 74.0, "WORSENING", 4.5),
    "DEBRV": (2.5, 14, 65.0, "WORSENING", 4.1),
    "BEANR": (2.6, 13, 64.0, "WORSENING", 4.5),
    "DKAAR": (1.4, 6, 38.0, "STABLE", 3.5),
    "DKCPH": (0.9, 4, 27.0, "IMPROVING", 3.2),
    "DKFRC": (1.1, 5, 32.0, "STABLE", 2.0),
    "SEGOT": (1.2, 5, 34.0, "STABLE", 3.4),
    # Global comparison / diversion hubs
    "USLAX": (2.2, 12, 58.0, "STABLE", 4.8),
    "USLGB": (1.9, 10, 52.0, "IMPROVING", 4.5),
    "USSAV": (2.5, 11, 63.0, "WORSENING", 4.7),
    "USNYC": (1.8, 9, 49.0, "STABLE", 4.6),
    "JPTYO": (0.8, 4, 26.0, "STABLE", 3.0),
    "ZACPT": (3.1, 9, 71.0, "WORSENING", 5.4),
    "PABLB": (2.7, 14, 67.0, "WORSENING", 3.5),
}


logger = logging.getLogger(__name__)


def _load_master_catalog() -> dict:
    if ASSETS_PORTS_PATH.exists():
        try:
            return json.loads(ASSETS_PORTS_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed reading port master catalog %s: %s", ASSETS_PORTS_PATH, exc)
    return {"ports": [], "chokepoints": []}


def default_chokepoints(
    as_of: datetime | None = None,
    source: str = "mock_live",
) -> list[ChokepointSignal]:
    """Return deterministic global chokepoint disruption signals."""
    stamp = as_of or OFFLINE_FIXTURE_UTC
    catalog = _load_master_catalog()
    signals: list[ChokepointSignal] = []
    for item in catalog.get("chokepoints", []):
        cid = str(item["id"])
        signals.append(
            ChokepointSignal(
                id=cid,
                name=str(item["name"]),
                lat=float(item["lat"]),
                lon=float(item["lon"]),
                radius_km=float(item.get("radius_km", 250.0)),
                status=item.get("default_status", "NORMAL"),
                disruption_score=float(item.get("default_disruption_score", 20.0)),
                transit_change_pct=float(item.get("default_transit_change_pct", 0.0)),
                avg_delay_days=float(item.get("default_delay_days", 0.5)),
                summary=_CHOKEPOINT_SUMMARIES.get(cid, "Standard maritime transit conditions."),
                source=source,
                data_as_of=stamp,
            )
        )
    if signals:
        return signals
    return [
        ChokepointSignal(
            id="bab_el_mandeb",
            name="Bab el-Mandeb",
            lat=12.6,
            lon=43.33,
            radius_km=260.0,
            status="CRITICAL",
            disruption_score=88.0,
            transit_change_pct=-58.0,
            avg_delay_days=11.5,
            summary=_CHOKEPOINT_SUMMARIES["bab_el_mandeb"],
            source=source,
            data_as_of=stamp,
        ),
        ChokepointSignal(
            id="suez",
            name="Suez Canal",
            lat=30.585,
            lon=32.345,
            radius_km=220.0,
            status="CRITICAL",
            disruption_score=82.0,
            transit_change_pct=-54.0,
            avg_delay_days=11.0,
            summary=_CHOKEPOINT_SUMMARIES["suez"],
            source=source,
            data_as_of=stamp,
        ),
    ]


def default_port_congestions(
    as_of: datetime | None = None,
    source: str = "mock_live",
) -> list[PortCongestion]:
    """Return deterministic global port anchorage queue and yard dwell baselines."""
    stamp = as_of or OFFLINE_FIXTURE_UTC
    catalog = _load_master_catalog()
    results: list[PortCongestion] = []
    for port in catalog.get("ports", []):
        locode = str(port["locode"])
        if locode in _PORT_OVERRIDES:
            wait_d, waiting, idx, trend, dwell = _PORT_OVERRIDES[locode]
        else:
            wait_d = float(port.get("default_anchorage_wait_days", 1.2))
            waiting = max(2, int(round(wait_d * 5.0)))
            idx = round(min(95.0, max(15.0, wait_d * 24.0)), 1)
            trend = "STABLE"
            dwell = float(port.get("default_pod_dwell_days", 3.5))
        results.append(
            PortCongestion(
                locode=locode,
                name=str(port["name"]),
                lat=float(port["lat"]),
                lon=float(port["lon"]),
                anchorage_wait_days=wait_d,
                vessels_waiting=waiting,
                congestion_index=idx,
                trend=trend,  # type: ignore[arg-type]
                pod_dwell_days=dwell,
                source=source,
                data_as_of=stamp,
            )
        )
    return results


def default_weather_alerts(source: str = "mock_live") -> list[WeatherAlert]:
    """Return deterministic marine weather / cyclone corridor warnings."""
    return [
        WeatherAlert(
            id="WX-NATL-01",
            name="North Atlantic Gale Low",
            lat=45.8,
            lon=-32.4,
            radius_km=520.0,
            severity="WARNING",
            max_wave_m=6.8,
            max_wind_kn=46.0,
            summary="Deep extratropical low across N. Atlantic boxship lane; +0.8d speed penalty.",
            source=source,
        ),
        WeatherAlert(
            id="WX-WPAC-02",
            name="Philippine Sea Tropical System",
            lat=18.4,
            lon=131.5,
            radius_km=460.0,
            severity="WATCH",
            max_wave_m=5.6,
            max_wind_kn=42.0,
            summary="Developing cyclonic circulation east of Luzon; monitor Trans-Pacific routing.",
            source=source,
        ),
    ]


class MockLiveAdapter:
    """Offline deterministic provider implementing telemetry, risk, and event interfaces."""

    name: str = "mock_live"

    def __init__(self, as_of: datetime | None = None) -> None:
        self.as_of = as_of or OFFLINE_FIXTURE_UTC

    def fetch_risk_signals(
        self,
    ) -> tuple[
        list[ChokepointSignal],
        list[PortCongestion],
        list[WeatherAlert],
        AdapterHealth,
    ]:
        """Return deterministic offline chokepoint, port, and weather signals."""
        return (
            default_chokepoints(as_of=self.as_of, source="mock_live"),
            default_port_congestions(as_of=self.as_of, source="mock_live"),
            default_weather_alerts(source="mock_live"),
            AdapterHealth(
                name="Offline Risk Baseline",
                provider="mock_live",
                mode="fallback",
                ok=True,
                latency_ms=0.5,
                data_as_of=self.as_of,
                message="Deterministic offline chokepoint, port congestion, and weather baseline.",
            ),
        )

    def fetch_positions(
        self,
        imos: list[str] | None = None,
    ) -> tuple[list[VesselPosition], AdapterHealth]:
        """Return deterministic sample vessel telemetry when no live AIS is enabled."""
        sample = [
            VesselPosition(
                imo="9811000",
                mmsi="219024001",
                vessel_name="MV NORDIC HORIZON",
                lat=50.1,
                lon=-2.4,
                sog_kn=19.4,
                cog_deg=68.0,
                expected_sog_kn=17.2,
                telemetry_mode=TelemetryMode.LIVE_COASTAL_AIS,
                fix_age_hours=0.4,
                raw_destination="NLRTM",
                route_regime=RouteRegime.SUEZ,
                last_updated_utc=self.as_of,
            ),
        ]
        if imos:
            imo_set = set(imos)
            sample = [v for v in sample if v.imo in imo_set]
        health = AdapterHealth(
            name="Offline AIS Baseline",
            provider="mock_live",
            mode="fallback",
            ok=True,
            latency_ms=0.2,
            data_as_of=self.as_of,
            message="Offline deterministic vessel telemetry mode.",
        )
        return sample, health

    def fetch_events(
        self,
        container_ids: list[str],
    ) -> tuple[list[DCSAEvent], AdapterHealth]:
        """Return empty external DCSA event delta in pure offline mode."""
        _ = container_ids
        return [], AdapterHealth(
            name="Offline Carrier Events",
            provider="mock_live",
            mode="fallback",
            ok=True,
            latency_ms=0.1,
            data_as_of=self.as_of,
            message="Using local/synthetic carrier milestones (live carrier APIs disabled).",
        )
