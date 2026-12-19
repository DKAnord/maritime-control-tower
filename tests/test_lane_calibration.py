"""Tests for Regime-Stratified Lane Analytics and ERP Std-LT Calibration Auditor."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

from container_tracker.engine.lane_analytics import (
    compute_lane_analytics,
    export_calibrated_std_lt_csv,
    resolve_lane_std_lt,
)
from container_tracker.inputs.synthetic import SyntheticInputAdapter
from container_tracker.models.domain import HistoricalShipment, LaneStdLT, RouteRegime

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def _mk_history(
    pol: str,
    pod: str,
    scac: str,
    regime: RouteRegime,
    transits: list[float],
    std_op: float,
) -> list[HistoricalShipment]:
    rows: list[HistoricalShipment] = []
    for idx, days in enumerate(transits):
        ata = NOW - timedelta(days=idx * 3 + 2)
        atd = ata - timedelta(days=days)
        rows.append(
            HistoricalShipment(
                shipment_ref=f"H-{pol}-{pod}-{regime.value}-{idx}",
                pol_locode=pol,
                pod_locode=pod,
                carrier_scac=scac,
                route_regime=regime,
                atd_utc=atd,
                ata_pod_utc=ata,
                system_eta_utc=atd + timedelta(days=std_op),
                actual_transit_days=days,
                pod_dwell_days=3.5,
            )
        )
    return rows


class TestRegimeStratificationAndSampleGuard:
    def test_suez_vs_cape_never_blended_and_n5_guard(self) -> None:
        suez_rows = _mk_history("CNSHA", "NLRTM", "MAEU", RouteRegime.SUEZ, [32.0, 33.0, 33.5, 34.0, 32.5, 33.2], 33.0)
        cape_rows = _mk_history("CNSHA", "NLRTM", "MAEU", RouteRegime.CAPE, [43.0, 44.0, 43.5, 44.5, 42.8, 43.9], 36.0)
        tiny_rows = _mk_history("JPTYO", "USLGB", "MAEU", RouteRegime.DIRECT, [14.0, 15.0, 14.5], 12.0)  # n=3 < 5

        stds = [
            LaneStdLT(pol_locode="CNSHA", pod_locode="NLRTM", carrier_scac="MAEU", route_regime=RouteRegime.SUEZ, std_lt_op_days=33.0, std_lt_buf_days=4.0),
            LaneStdLT(pol_locode="CNSHA", pod_locode="NLRTM", carrier_scac="MAEU", route_regime=RouteRegime.CAPE, std_lt_op_days=36.0, std_lt_buf_days=4.0),
            LaneStdLT(pol_locode="JPTYO", pod_locode="USLGB", carrier_scac="MAEU", route_regime=RouteRegime.DIRECT, std_lt_op_days=12.0, std_lt_buf_days=3.0),
        ]

        lanes, cals = compute_lane_analytics(suez_rows + cape_rows + tiny_rows, stds, as_of_utc=NOW)
        assert len(lanes) == 3
        by_id = {m.lane_id: m for m in lanes}
        suez_m = by_id["CNSHA-NLRTM-MAEU-SUEZ"]
        cape_m = by_id["CNSHA-NLRTM-MAEU-CAPE"]
        tiny_m = by_id["JPTYO-USLGB-MAEU-DIRECT"]

        assert suez_m.p50_days < 35.0
        assert cape_m.p50_days > 42.0
        assert suez_m.quadrant == "CALIBRATED"
        assert cape_m.quadrant == "CONSISTENTLY_SLOW"

        # Strict n >= 5 guard
        assert tiny_m.sample_size == 3
        assert tiny_m.quadrant == "INSUFFICIENT_DATA"
        assert tiny_m.recommended_op_days is None
        assert tiny_m.recommended_buf_days is None

        cal_by_key = {(c.pol_locode, c.pod_locode, c.route_regime): c for c in cals}
        assert cal_by_key[("CNSHA", "NLRTM", RouteRegime.SUEZ)].status == "CALIBRATED"
        assert cal_by_key[("CNSHA", "NLRTM", RouteRegime.CAPE)].status == "INCREASE_STD_LT"
        assert cal_by_key[("JPTYO", "USLGB", RouteRegime.DIRECT)].status == "INSUFFICIENT_DATA"
        assert cal_by_key[("JPTYO", "USLGB", RouteRegime.DIRECT)].recommended_op_days is None

    def test_all_four_quadrants_and_decrease_widen_statuses(self) -> None:
        # 1. CALIBRATED
        q_cal = _mk_history("DEHAM", "USNYC", "HLAG", RouteRegime.DIRECT, [11.2, 11.5, 11.4, 11.6, 11.8, 11.3], 11.5)
        # 2. CONSISTENTLY_SLOW (high bias > +2d, low volatility)
        q_slow = _mk_history("CNSHA", "NLRTM", "MAEU", RouteRegime.CAPE, [43.0, 43.2, 43.5, 43.8, 44.0, 43.4], 36.0)
        # 3. VOLATILE (low bias, high right-tail spread -> WIDEN_BUFFER)
        q_vol = _mk_history("CNSHA", "USSAV", "MAEU", RouteRegime.PANAMA, [27.0, 29.0, 30.0, 30.5, 39.0, 42.0, 30.2], 30.0)
        # 4. BROKEN_LANE (high bias > +2d AND high volatility)
        q_broken = _mk_history("CNSHA", "DKAAR", "MAEU", RouteRegime.CAPE, [49.0, 50.0, 51.0, 52.0, 62.0, 65.0, 53.0], 45.0)
        # 5. Over-padded Std LT -> DECREASE_STD_LT
        q_fast = _mk_history("CNYTN", "USLAX", "ONEY", RouteRegime.DIRECT, [15.0, 15.2, 15.5, 15.3, 15.6, 15.1], 21.0)

        stds = [
            LaneStdLT(pol_locode="DEHAM", pod_locode="USNYC", carrier_scac="HLAG", route_regime=RouteRegime.DIRECT, std_lt_op_days=11.5, std_lt_buf_days=3.0),
            LaneStdLT(pol_locode="CNSHA", pod_locode="NLRTM", carrier_scac="MAEU", route_regime=RouteRegime.CAPE, std_lt_op_days=36.0, std_lt_buf_days=4.0),
            LaneStdLT(pol_locode="CNSHA", pod_locode="USSAV", carrier_scac="MAEU", route_regime=RouteRegime.PANAMA, std_lt_op_days=30.0, std_lt_buf_days=3.0),
            LaneStdLT(pol_locode="CNSHA", pod_locode="DKAAR", carrier_scac="MAEU", route_regime=RouteRegime.CAPE, std_lt_op_days=45.0, std_lt_buf_days=4.0),
            LaneStdLT(pol_locode="CNYTN", pod_locode="USLAX", carrier_scac="ONEY", route_regime=RouteRegime.DIRECT, std_lt_op_days=21.0, std_lt_buf_days=4.0),
        ]

        lanes, cals = compute_lane_analytics(q_cal + q_slow + q_vol + q_broken + q_fast, stds, as_of_utc=NOW)
        quads = {m.lane_id: m.quadrant for m in lanes}
        statuses = {f"{c.pol_locode}-{c.pod_locode}-{c.carrier_scac}-{c.route_regime.value}": c.status for c in cals}

        assert quads["DEHAM-USNYC-HLAG-DIRECT"] == "CALIBRATED"
        assert quads["CNSHA-NLRTM-MAEU-CAPE"] == "CONSISTENTLY_SLOW"
        assert quads["CNSHA-USSAV-MAEU-PANAMA"] == "VOLATILE"
        assert quads["CNSHA-DKAAR-MAEU-CAPE"] == "BROKEN_LANE"
        assert statuses["CNSHA-USSAV-MAEU-PANAMA"] == "WIDEN_BUFFER"
        assert statuses["CNYTN-USLAX-ONEY-DIRECT"] == "DECREASE_STD_LT"


class TestStdLtResolutionAndCsvExport:
    def test_resolve_lane_std_lt_prefers_exact_regime_and_carrier(self) -> None:
        stds = [
            LaneStdLT(pol_locode="CNSHA", pod_locode="NLRTM", carrier_scac="*", route_regime=RouteRegime.CAPE, std_lt_op_days=42.0),
            LaneStdLT(pol_locode="CNSHA", pod_locode="NLRTM", carrier_scac="MAEU", route_regime=RouteRegime.SUEZ, std_lt_op_days=33.0),
            LaneStdLT(pol_locode="CNSHA", pod_locode="NLRTM", carrier_scac="MAEU", route_regime=RouteRegime.CAPE, std_lt_op_days=40.0),
        ]
        exact = resolve_lane_std_lt(stds, "CNSHA", "NLRTM", "MAEU", RouteRegime.CAPE)
        assert exact is not None and exact.std_lt_op_days == 40.0

        wildcard = resolve_lane_std_lt(stds, "CNSHA", "NLRTM", "MSCU", RouteRegime.CAPE)
        assert wildcard is not None and wildcard.std_lt_op_days == 42.0

        none_found = resolve_lane_std_lt(stds, "AUSYD", "USLAX", "MAEU", RouteRegime.DIRECT)
        assert none_found is None

    def test_export_calibrated_std_lt_csv_on_synthetic_dataset(self, tmp_path: Path) -> None:
        ds = SyntheticInputAdapter(seed=42).load()
        lanes, cals = compute_lane_analytics(ds.historical, ds.std_lts)
        assert len(lanes) == 11
        assert any(c.status == "INSUFFICIENT_DATA" for c in cals)

        out_csv = tmp_path / "calibrated_std_lt.csv"
        csv_text = export_calibrated_std_lt_csv(cals, out_csv)
        assert out_csv.exists()
        assert out_csv.read_text(encoding="utf-8") == csv_text

        parsed = list(csv.DictReader(io.StringIO(csv_text)))
        assert len(parsed) == len(cals)
        insuff_rows = [r for r in parsed if r["status"] == "INSUFFICIENT_DATA"]
        assert len(insuff_rows) >= 1
        assert insuff_rows[0]["recommended_op_days"] == ""
        assert insuff_rows[0]["recommended_buf_days"] == ""
