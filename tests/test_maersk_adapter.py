"""Tests for Maersk DCSA v2.2 adapter, live pipeline enrichment, DKFRC aliases & Gemini hubs."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from container_tracker.adapters import GEMINI_HUB_LOCODES, MaerskApiAdapter, MaerskEventsResult
from container_tracker.adapters.maersk import (
    MAERSK_EVENTS_PATH,
    MAERSK_PORT_SCHEDULES_PATH,
    MAERSK_TOKEN_PATH,
    MAERSK_VESSEL_SCHEDULES_PATH,
)
from container_tracker.adapters.mock_live import MockLiveAdapter
from container_tracker.config import AppSettings
from container_tracker.inputs.base import normalize_locode, validate_iso6346
from container_tracker.inputs.synthetic import SyntheticInputAdapter
from container_tracker.models.dcsa import AdapterHealth, EventClassifier, EventType
from container_tracker.pipeline import run_control_tower

MAP_SIM_JS = Path(__file__).resolve().parents[1] / "src" / "container_tracker" / "render" / "map_sim.js"


def _maersk_settings(tmp_path: Path, *, env: str = "production", configured: bool = True) -> AppSettings:
    return AppSettings(
        _env_file=None,
        CT_DB_PATH=tmp_path / "control_tower.duckdb",
        MAERSK_ENV=env,
        MAERSK_CONSUMER_KEY="ck-test-123" if configured else None,
        MAERSK_CLIENT_ID="cid-test-456" if configured else None,
        MAERSK_CLIENT_SECRET="csec-test-789" if configured else None,
        MAERSK_CUSTOMER_CODE="DK-BCO-001" if configured else None,
    )


def _make_adapter(
    tmp_path: Path,
    handler: Any,
    *,
    env: str = "production",
    configured: bool = True,
    base_backoff_seconds: float = 0.25,
    sleep_fn: Any = None,
) -> MaerskApiAdapter:
    transport = httpx.MockTransport(handler)
    return MaerskApiAdapter(
        settings=_maersk_settings(tmp_path, env=env, configured=configured),
        cache_dir=tmp_path / "maersk_cache",
        base_backoff_seconds=base_backoff_seconds,
        client_factory=lambda: httpx.Client(transport=transport),
        sleep_fn=sleep_fn or (lambda _s: None),
    )


def _dcsa_events_payload(cid: str) -> dict[str, Any]:
    vessel = {"vesselIMONumber": "9812142", "vesselName": "MV FREDERICIA MAERSK-SIM"}
    return {
        "events": [
            {
                "eventID": f"{cid}-eq-1", "eventType": "EQUIPMENT", "eventClassifierCode": "ACT",
                "eventDateTime": "2026-06-01T08:00:00Z", "equipmentEventTypeCode": "LOAD", "equipmentReference": cid,
                "eventLocation": {"UNLocationCode": "PKKHI", "locationName": "Karachi"},
                "transportCall": {"carrierExportVoyageNumber": "1426W", "vessel": vessel},
                "documentReferences": [{"documentReferenceValue": "MAEU-BL-991"}],
            },
            {
                "eventID": f"{cid}-tr-2", "eventType": "TRANSPORT", "eventClassifierCode": "EST",
                "eventDateTime": "2026-06-28T14:30:00Z", "transportEventTypeCode": "ARRI", "equipmentReference": cid,
                "transportCall": {
                    "carrierImportVoyageNumber": "1426E", "vessel": vessel,
                    "location": {"UNLocationCode": "DKFRC", "locationName": "Fredericia"},
                },
            },
            {
                "eventID": f"{cid}-sh-3", "eventType": "SHIPMENT", "eventClassifierCode": "ACT",
                "eventDateTime": "2026-05-30T10:00:00Z", "shipmentEventTypeCode": "APPR",
                "documentReferences": [{"documentReferenceValue": "BKG-DKFRC-1"}],
            },
        ]
    }


def _arri_event(event_id: str, dt_iso: str, locode: str, cid: str | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "eventID": event_id, "eventType": "TRANSPORT", "eventClassifierCode": "EST",
        "eventDateTime": dt_iso, "transportEventTypeCode": "ARRI",
        "transportCall": {"location": {"UNLocationCode": locode}},
    }
    if cid:
        ev["equipmentReference"] = cid
    return ev


def _vessel_sched_payload(imo: str, name: str, calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"vesselSchedules": [{"vessel": {"vesselIMONumber": imo, "name": name}, "transportCalls": calls}]}]


def _sched_call(locode: str, name: str, code: str, cls: str, dt_iso: str, voyage: str = "1426E") -> dict[str, Any]:
    return {
        "location": {"UNLocationCode": locode, "locationName": name},
        "carrierImportVoyageNumber": voyage,
        "timestamps": [{"eventTypeCode": code, "eventClassifierCode": cls, "eventDateTime": dt_iso}],
    }


class TestMaerskApiAdapter:
    def test_oauth_caching_headers_and_dcsa_v22_event_parsing(self, tmp_path: Path) -> None:
        calls: list[tuple[str, str, dict[str, str]]] = []
        token_hits = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal token_hits
            hdrs = {k.lower(): v for k, v in request.headers.items()}
            calls.append((request.method, request.url.path, hdrs))
            if request.url.path == MAERSK_TOKEN_PATH:
                token_hits += 1
                assert hdrs["consumer-key"] == "ck-test-123"
                body = request.content.decode("utf-8")
                assert "grant_type=client_credentials" in body and "client_id=cid-test-456" in body
                return httpx.Response(200, json={"access_token": "tok-alpha", "expires_in": 7200})

            assert request.url.path == MAERSK_EVENTS_PATH
            assert hdrs["consumer-key"] == "ck-test-123" and hdrs["api-version"] == "2"
            assert hdrs["authorization"] == "Bearer tok-alpha"
            return httpx.Response(200, json=_dcsa_events_payload(request.url.params["equipmentReference"]))

        adapter = _make_adapter(tmp_path, handler)
        r1 = adapter.fetch_container_events(container_id="MSKU1042014")
        r2 = adapter.fetch_container_events(container_id="MRKU1042020")
        r1_cached = adapter.fetch_container_events(container_id="MSKU1042014")

        assert token_hits == 1, "OAuth2 token must be cached across subsequent API calls"
        assert isinstance(r1, MaerskEventsResult) and len(r1) == 3
        assert r1.bco_restricted is False and r1.from_cache is False and r1.status_code == 200
        assert len(r2) == 3 and r1_cached.from_cache is True and len(r1_cached) == 3
        assert sum(1 for _, p, _ in calls if p == MAERSK_EVENTS_PATH) == 2

        by_type = {ev.event_type: ev for ev in r1}
        assert set(by_type) == {EventType.EQUIPMENT, EventType.TRANSPORT, EventType.SHIPMENT}
        eq, tr, sh = by_type[EventType.EQUIPMENT], by_type[EventType.TRANSPORT], by_type[EventType.SHIPMENT]
        assert eq.event_code == "LOAD" and eq.event_classifier == EventClassifier.ACT
        assert eq.location_locode == "PKKHI" and eq.shipment_ref == "MAEU-BL-991" and eq.source == "maersk_dcsa_v22"
        assert tr.event_code == "ARRI" and tr.event_classifier == EventClassifier.EST
        assert tr.location_locode == "DKFRC" and tr.vessel_imo == "9812142" and tr.voyage_number == "1426E"
        assert sh.event_code == "APPR" and sh.shipment_ref == "BKG-DKFRC-1"

    def test_401_retry_refreshes_oauth_token(self, tmp_path: Path) -> None:
        token_seq = iter(["tok-expired", "tok-refreshed"])
        seen_auth: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == MAERSK_TOKEN_PATH:
                return httpx.Response(200, json={"access_token": next(token_seq), "expires_in": 3600})
            auth = request.headers["Authorization"]
            seen_auth.append(auth)
            if auth == "Bearer tok-expired":
                return httpx.Response(401, json={"error": "invalid_token"})
            return httpx.Response(200, json={"events": [_arri_event("ev-after-401", "2026-06-29T12:00:00Z", "DKFRC")]})

        adapter = _make_adapter(tmp_path, handler)
        res = adapter.fetch_container_events(container_id="MAEU1042031")
        assert seen_auth == ["Bearer tok-expired", "Bearer tok-refreshed"]
        assert len(res) == 1 and res[0].event_id == "ev-after-401" and res[0].location_locode == "DKFRC"

    def test_404_bco_restricted_no_breaker_trip_and_schedule_fallback(self, tmp_path: Path) -> None:
        schedule_headers: list[dict[str, str]] = []
        schedule_paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == MAERSK_TOKEN_PATH:
                return httpx.Response(200, json={"access_token": "tok-sched", "expires_in": 7200})
            if request.url.path == MAERSK_EVENTS_PATH:
                return httpx.Response(404, json={"message": "Not a party to shipment"})
            schedule_paths.append(request.url.path)
            schedule_headers.append({k.lower(): v for k, v in request.headers.items()})
            if request.url.path == MAERSK_VESSEL_SCHEDULES_PATH:
                if request.url.params.get("vesselIMONumber") == "9999999":
                    return httpx.Response(404, json={"message": "No direct vessel schedule"})
                calls = [
                    _sched_call("OMSLL", "Salalah", "DEPA", "ACT", "2026-06-10T06:00:00Z"),
                    _sched_call("DKFRC", "Fredericia", "ARRI", "EST", "2026-07-02T10:00:00Z"),
                ]
                return httpx.Response(200, json=_vessel_sched_payload("9812142", "MV FREDERICIA MAERSK-SIM", calls))
            assert request.url.path == MAERSK_PORT_SCHEDULES_PATH
            port_call = _sched_call("DKFRC", "Fredericia", "ARRI", "EST", "2026-07-04T09:00:00Z")
            port_call["vessel"] = {"vesselIMONumber": "9999999", "vesselName": "MV FALLBACK-SIM"}
            return httpx.Response(200, json=[port_call])

        adapter = _make_adapter(tmp_path, handler)
        for cid in ("MSKU1042014", "MRKU1042020", "MAEU1042031", "SUDU1042042"):
            res = adapter.fetch_container_events(container_id=cid)
            assert res == [] and res.bco_restricted is True and res.status_code == 404
        assert adapter.breaker.is_open() is False and adapter.breaker.allow_request() is True

        sched = adapter.fetch_vessel_schedule("9812142", pod_locode="DKFRC", voyage_no="1426E")
        assert len(sched) == 2 and {e.location_locode for e in sched} == {"OMSLL", "DKFRC"}
        assert all(e.source == "maersk_schedules" for e in sched)
        assert schedule_headers[0]["api-version"] == "1" and schedule_headers[0]["consumer-key"] == "ck-test-123"

        port_fb = adapter.fetch_vessel_schedule("9999999", pod_locode="DKFRC")
        assert len(port_fb) == 1 and port_fb[0].location_locode == "DKFRC"
        assert MAERSK_PORT_SCHEDULES_PATH in schedule_paths

    def test_429_exponential_backoff_and_retry_after(self, tmp_path: Path) -> None:
        sleeps: list[float] = []
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            if request.url.path == MAERSK_TOKEN_PATH:
                return httpx.Response(200, json={"access_token": "tok-429", "expires_in": 7200})
            attempts += 1
            if attempts == 1:
                return httpx.Response(429, json={"message": "rate limited"})
            if attempts == 2:
                return httpx.Response(429, headers={"Retry-After": "1.5"}, json={"message": "still limited"})
            if attempts == 3:
                return httpx.Response(429, json={"message": "third backoff"})
            return httpx.Response(200, json={"events": [_arri_event("ev-after-429", "2026-07-01T08:00:00Z", "DKAAR")]})

        adapter = _make_adapter(tmp_path, handler, base_backoff_seconds=0.25, sleep_fn=sleeps.append)
        res = adapter.fetch_container_events(container_id="MSKU1042099")
        assert attempts == 4 and sleeps == [0.25, 1.5, 1.0]
        assert len(res) == 1 and res[0].event_id == "ev-after-429"

    def test_check_connectivity_unconfigured_ok_and_error(self, tmp_path: Path) -> None:
        unconf = _make_adapter(tmp_path, lambda _r: httpx.Response(500), configured=False)
        res_unconf = unconf.check_connectivity()
        assert res_unconf["status"] == "unconfigured" and res_unconf["ok"] is True and res_unconf["configured"] is False
        assert len(res_unconf["missing_vars"]) == 3 and res_unconf["setup_doc"] == "docs/MAERSK_API_SETUP.md"
        assert unconf.health().mode == "unconfigured"

        seen_hosts: list[str] = []

        def ok_handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(request.url.host)
            return httpx.Response(200, json={"access_token": "tok-stage", "expires_in": 3600})

        sandbox_adapter = _make_adapter(tmp_path, ok_handler, env="sandbox")
        res_ok = sandbox_adapter.check_connectivity()
        assert res_ok["status"] == "ok" and res_ok["ok"] is True and res_ok["configured"] is True
        assert res_ok["base_url"] == "https://api-stage.maersk.com" and seen_hosts == ["api-stage.maersk.com"]
        assert res_ok["token_expires_in"] == 3600 and res_ok["latency_ms"] >= 0.0

        err_adapter = _make_adapter(tmp_path, lambda _r: httpx.Response(401, json={"error": "bad_client"}))
        res_err = err_adapter.check_connectivity()
        assert res_err["status"] == "error" and res_err["ok"] is False

    def test_pipeline_live_maersk_enrichment_end_to_end(self, tmp_path: Path) -> None:
        ds = SyntheticInputAdapter(seed=42).load()
        maeu_ctns = [c for c in ds.containers if c.carrier_scac == "MAEU"]
        direct_cid, direct_pod = maeu_ctns[0].container_id, maeu_ctns[0].pod_locode
        sched_ctn = next(c for c in maeu_ctns if c.container_id != direct_cid)
        direct_eta = datetime(2026, 7, 20, 9, 0, tzinfo=UTC)
        sched_eta = datetime(2026, 7, 22, 15, 0, tzinfo=UTC)
        hit_paths: set[str] = set()

        def handler(request: httpx.Request) -> httpx.Response:
            hit_paths.add(request.url.path)
            if request.url.path == MAERSK_TOKEN_PATH:
                return httpx.Response(200, json={"access_token": "tok-pipe", "expires_in": 7200})
            if request.url.path == MAERSK_EVENTS_PATH:
                if request.url.params.get("equipmentReference") == direct_cid:
                    ev = _arri_event("live-maersk-direct-1", direct_eta.isoformat(), direct_pod, direct_cid)
                    return httpx.Response(200, json={"events": [ev]})
                return httpx.Response(404, json={"message": "BCO party-scoped"})
            if request.url.path == MAERSK_VESSEL_SCHEDULES_PATH:
                imo = request.url.params.get("vesselIMONumber", "")
                if imo == sched_ctn.vessel_imo:
                    calls = [_sched_call(sched_ctn.pod_locode, sched_ctn.pod_locode, "ARRI", "EST", sched_eta.isoformat())]
                    return httpx.Response(200, json=_vessel_sched_payload(imo, sched_ctn.vessel_name or imo, calls))
                return httpx.Response(200, json=[])
            return httpx.Response(404)

        mock_offline = MockLiveAdapter()
        chokes, ports, weather, _ = mock_offline.fetch_risk_signals()
        ok_h = lambda n: AdapterHealth(name=n, provider="mock", mode="fallback", ok=True, message="mocked")  # noqa: E731
        transport = httpx.MockTransport(handler)

        with (
            patch("container_tracker.adapters.maersk.build_corporate_http_client", side_effect=lambda **_kw: httpx.Client(transport=transport)),
            patch("container_tracker.pipeline.ImfPortWatchAdapter.fetch_risk_signals", return_value=(chokes, ports, weather, ok_h("IMF"))),
            patch("container_tracker.pipeline.NoaaWeatherAdapter.fetch_weather_alerts", return_value=(weather, ok_h("NOAA"))),
            patch("container_tracker.pipeline.DigitrafficAisAdapter.fetch_positions", return_value=([], ok_h("Digi"))),
            patch("container_tracker.pipeline.collect_byok_adapters", return_value=([], mock_offline)),
        ):
            payload = run_control_tower(source="synthetic", live_feeds=True, settings=_maersk_settings(tmp_path))

        assert {MAERSK_TOKEN_PATH, MAERSK_EVENTS_PATH, MAERSK_VESSEL_SCHEDULES_PATH} <= hit_paths
        mh = [h for h in payload.adapters_health if h.name == "Maersk DCSA v2.2"]
        assert len(mh) == 1 and mh[0].ok is True and mh[0].mode == "live"

        by_ref = {tc.input.shipment_ref: tc for tc in payload.containers}
        direct_tc, sched_tc = by_ref[maeu_ctns[0].shipment_ref], by_ref[sched_ctn.shipment_ref]
        assert direct_tc.input.carrier_eta_utc == direct_eta
        assert any(e.event_id == "live-maersk-direct-1" and e.source == "maersk_dcsa_v22" for e in direct_tc.input.events)
        assert sched_tc.input.carrier_eta_utc == sched_eta
        assert any(e.source == "maersk_schedules" and e.location_locode == sched_ctn.pod_locode for e in sched_tc.input.events)


class TestFredericiaAndGlobalCorridors:
    @pytest.mark.parametrize(
        "raw_alias",
        ["DKFRE", "DK FRE", "dk fre", "Fredericia", "PORT OF FREDERICIA", "ADP Fredericia", "DKFRC", "FRE", "FRC"],
    )
    def test_fredericia_aliases_normalize_to_dkfrc(self, raw_alias: str) -> None:
        assert normalize_locode(raw_alias) == "DKFRC"

    def test_global_multi_carrier_balanced_fleet_and_corridors(self) -> None:
        from collections import Counter

        payload = run_control_tower(source="synthetic", live_feeds=False, scenario="baseline")
        total = len(payload.containers)
        assert total == 42
        carrier_counts = Counter(tc.input.carrier_scac for tc in payload.containers)
        assert set(carrier_counts) == {"MAEU", "MSCU", "CMDU", "HLCU", "ONEY", "COSU"}
        assert max(carrier_counts.values()) / total <= 0.25

        maeu = [tc for tc in payload.containers if tc.input.carrier_scac == "MAEU"]
        assert all(validate_iso6346(tc.input.container_id) for tc in payload.containers)
        assert {tc.input.container_id[:4] for tc in maeu if tc.input.container_id} <= {"MSKU", "MRKU", "MAEU", "SUDU"}

        active_lanes = {(tc.input.pol_locode, tc.input.pod_locode) for tc in payload.containers}
        required_lanes = {
            ("CNSHA", "NLRTM"),
            ("CNYTN", "DEHAM"),
            ("INNSA", "GBFXT"),
            ("VNSGN", "USLAX"),
            ("KRPUS", "USNYC"),
            ("SGSIN", "SEGOT"),
            ("MYTPP", "DKAAR"),
            ("TRIZM", "BEANR"),
        }
        assert required_lanes <= active_lanes
        hist_lanes = {(m.pol_locode, m.pod_locode) for m in payload.lanes}
        assert required_lanes <= hist_lanes
        assert any(h.name == "Maersk DCSA v2.2" for h in payload.adapters_health)

    def test_gemini_hubs_in_congestion_and_tour_stops(self) -> None:
        expected_hubs = {"MYTPP", "OMSLL", "MAPTM", "DEBRV", "DKAAR", "DKFRC"}
        assert expected_hubs == GEMINI_HUB_LOCODES

        _, ports, _, _ = MockLiveAdapter().fetch_risk_signals()
        by_locode = {p.locode: p for p in ports}
        assert expected_hubs <= set(by_locode)
        for hub in expected_hubs:
            assert by_locode[hub].anchorage_wait_days > 0.0 and by_locode[hub].pod_dwell_days > 0.0
        assert by_locode["DKFRC"].anchorage_wait_days == 1.1 and by_locode["DKFRC"].pod_dwell_days == 2.0

        js_src = MAP_SIM_JS.read_text(encoding="utf-8")
        match = re.search(r"const TOUR_STOPS\s*=\s*\[(.*?)\];", js_src, re.DOTALL)
        assert match is not None, "TOUR_STOPS definition missing in map_sim.js"
        for hub in expected_hubs:
            assert hub in match.group(1), f"Gemini hub {hub} missing from TOUR_STOPS in map_sim.js"
