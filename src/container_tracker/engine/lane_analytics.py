"""Regime-stratified Lane Performance Analytics & ERP Standard Lead-Time Drift Auditor.

Groups completed shipments by `(pol_locode, pod_locode, carrier_scac, route_regime)`
with an exponential 45-day half-life decay and a strict `n >= 5` sample guard.
"""

from __future__ import annotations

import csv
import io
import math
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from container_tracker.models.analytics import CalibrationRecommendation, LaneMetrics
from container_tracker.models.domain import HistoricalShipment, LaneStdLT, RouteRegime

MIN_SAMPLE_SIZE = 5
HALF_LIFE_DAYS = 45.0
SECONDS_PER_DAY = 86_400.0

QuadrantType = Literal[
    "CALIBRATED",
    "CONSISTENTLY_SLOW",
    "VOLATILE",
    "BROKEN_LANE",
    "INSUFFICIENT_DATA",
]
CalibrationStatus = Literal[
    "CALIBRATED",
    "INCREASE_STD_LT",
    "DECREASE_STD_LT",
    "WIDEN_BUFFER",
    "INSUFFICIENT_DATA",
]


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    """Compute linear-interpolated weighted quantile for `q` in [0, 1]."""
    if not values:
        return 0.0
    if len(values) == 1:
        return round(values[0], 2)

    pairs = sorted(zip(values, weights, strict=True), key=lambda x: x[0])
    total_w = sum(w for _, w in pairs)
    if total_w <= 0.0:
        return round(pairs[len(pairs) // 2][0], 2)

    cum = 0.0
    cdf: list[tuple[float, float]] = []
    for val, w in pairs:
        cum += w
        cdf.append((val, (cum - 0.5 * w) / total_w))

    if q <= cdf[0][1]:
        return round(cdf[0][0], 2)
    if q >= cdf[-1][1]:
        return round(cdf[-1][0], 2)

    for (v0, p0), (v1, p1) in zip(cdf[:-1], cdf[1:], strict=True):
        if p0 <= q <= p1 and p1 > p0:
            frac = (q - p0) / (p1 - p0)
            return round(v0 + frac * (v1 - v0), 2)
    return round(cdf[-1][0], 2)


def _weighted_rate_pct(flags: list[bool], weights: list[float]) -> float:
    total_w = sum(weights)
    if total_w <= 0.0:
        return 0.0
    hits = sum(w for flag, w in zip(flags, weights, strict=True) if flag)
    return round((hits / total_w) * 100.0, 1)


def resolve_lane_std_lt(
    standards: list[LaneStdLT],
    pol_locode: str,
    pod_locode: str,
    carrier_scac: str,
    route_regime: RouteRegime,
) -> LaneStdLT | None:
    """Hierarchical lookup matching exact regime before wildcard carrier/regime fallbacks."""
    pol_u = pol_locode.strip().upper()
    pod_u = pod_locode.strip().upper()
    car_u = carrier_scac.strip().upper()

    candidates = [
        s
        for s in standards
        if s.pol_locode.strip().upper() == pol_u and s.pod_locode.strip().upper() == pod_u
    ]
    if not candidates:
        return None

    def _rank(s: LaneStdLT) -> tuple[int, int]:
        s_car = s.carrier_scac.strip().upper()
        car_rank = 2 if s_car == car_u else (1 if s_car in ("*", "ANY", "ALL", "") else 0)
        reg_rank = 2 if s.route_regime == route_regime else 0
        return (reg_rank, car_rank)

    eligible = [s for s in candidates if _rank(s)[0] > 0 and _rank(s)[1] > 0]
    return max(eligible, key=_rank) if eligible else None


def _classify_lane(
    *,
    sample_size: int,
    std_op: float,
    std_buf: float,
    p10: float,
    p50: float,
    p80: float,
    p90: float,
    late_share_pct: float,
) -> tuple[QuadrantType, CalibrationStatus, float | None, float | None, str]:
    if sample_size < MIN_SAMPLE_SIZE:
        return (
            "INSUFFICIENT_DATA",
            "INSUFFICIENT_DATA",
            None,
            None,
            f"Only {sample_size} completed sailings (<{MIN_SAMPLE_SIZE} minimum for regime calibration).",
        )

    bias = round(p50 - std_op, 2)
    tail_spread = p90 - p50
    iqr_spread = p90 - p10
    tail_ratio = tail_spread / max(1.0, p50 - p10)
    gap_p80 = p80 - (std_op + std_buf)
    high_vol = tail_spread > 7.0 or (tail_ratio > 2.0 and tail_spread > 3.5) or iqr_spread > 10.0

    # 4-Quadrant classification
    if bias > 2.0 and high_vol:
        quadrant: QuadrantType = "BROKEN_LANE"
    elif bias > 2.0:
        quadrant = "CONSISTENTLY_SLOW"
    elif high_vol:
        quadrant = "VOLATILE"
    else:
        quadrant = "CALIBRATED"

    # ERP Std-LT calibration audit status
    rec_op = float(math.ceil(p50))
    rec_buf = float(max(2, math.ceil(max(0.0, p80 - p50))))

    if bias > 2.0:
        status: CalibrationStatus = "INCREASE_STD_LT"
        rationale = (
            f"Under-stated Std LT: P50 ({p50:.1f}d) exceeds ERP ({std_op:.1f}d) by {bias:+.1f}d "
            f"with {late_share_pct:.0f}% late arrivals. Raise Std LT to {rec_op:.0f}d (+{rec_buf:.0f}d buffer)."
        )
    elif high_vol or gap_p80 > 2.0:
        status = "WIDEN_BUFFER"
        rec_op = round(std_op, 1) if abs(bias) <= 2.0 else rec_op
        rec_buf = float(max(int(math.ceil(std_buf)) + 1, math.ceil(max(0.0, p80 - rec_op))))
        rationale = (
            f"High right-tail volatility (P90−P50 = {tail_spread:.1f}d, tail ratio {tail_ratio:.2f}). "
            f"Widen ERP safety buffer to {rec_buf:.0f}d or reallocate volume to a lower-variance carrier."
        )
    elif bias < -3.0 and gap_p80 < -2.0:
        status = "DECREASE_STD_LT"
        rationale = (
            f"Over-padded Std LT: P50 ({p50:.1f}d) beats ERP ({std_op:.1f}d) by {bias:+.1f}d "
            f"and P80 ({p80:.1f}d) sits well inside buffer. Tighten Std LT to {rec_op:.0f}d to free working capital."
        )
    else:
        status = "CALIBRATED"
        rec_op = round(std_op, 1)
        rec_buf = round(std_buf, 1)
        if abs(bias) <= 2.0:
            rationale = (
                f"Well calibrated: P50 bias {bias:+.1f}d within ±2.0d tolerance and P80 ({p80:.1f}d) covered."
            )
        else:
            rationale = (
                f"Acceptable fit: P50 runs {abs(bias):.1f}d faster than ERP ({std_op:.1f}d), "
                f"while P80 ({p80:.1f}d) remains covered by buffer."
            )

    return quadrant, status, rec_op, rec_buf, rationale


def compute_lane_analytics(
    shipments: list[HistoricalShipment],
    standards: list[LaneStdLT],
    *,
    as_of_utc: datetime | None = None,
) -> tuple[list[LaneMetrics], list[CalibrationRecommendation]]:
    """Compute regime-stratified `LaneMetrics` and `CalibrationRecommendation` lists."""
    if not shipments:
        return ([], [])

    ref_now = (
        _ensure_utc(as_of_utc)
        if as_of_utc is not None
        else max(_ensure_utc(s.ata_pod_utc) for s in shipments)
    )

    grouped: dict[tuple[str, str, str, RouteRegime], list[HistoricalShipment]] = defaultdict(list)
    for row in shipments:
        key = (
            row.pol_locode.strip().upper(),
            row.pod_locode.strip().upper(),
            row.carrier_scac.strip().upper(),
            row.route_regime,
        )
        grouped[key].append(row)

    lanes: list[LaneMetrics] = []
    calibrations: list[CalibrationRecommendation] = []

    for (pol, pod, carrier, regime), rows in sorted(grouped.items()):
        weights = [
            0.5 ** (max(0.0, (_ensure_utc(ref_now) - _ensure_utc(r.ata_pod_utc)).total_seconds() / SECONDS_PER_DAY) / HALF_LIFE_DAYS)
            for r in rows
        ]
        transits = [float(r.actual_transit_days) for r in rows]
        dwells = [float(r.pod_dwell_days) for r in rows]

        p10 = _weighted_quantile(transits, weights, 0.10)
        p50 = _weighted_quantile(transits, weights, 0.50)
        p80 = _weighted_quantile(transits, weights, 0.80)
        p90 = _weighted_quantile(transits, weights, 0.90)
        pod_dwell_p50 = _weighted_quantile(dwells, weights, 0.50)

        std_entry = resolve_lane_std_lt(standards, pol, pod, carrier, regime)
        std_op = round(std_entry.std_lt_op_days, 1) if std_entry else round(p50, 1)
        std_buf = round(std_entry.std_lt_buf_days, 1) if std_entry else 4.0

        abs_sys_diffs = [
            abs((_ensure_utc(r.ata_pod_utc) - _ensure_utc(r.system_eta_utc)).total_seconds() / SECONDS_PER_DAY)
            for r in rows
        ]
        otr_pm1 = _weighted_rate_pct([d <= 1.0 for d in abs_sys_diffs], weights)
        otr_pm2 = _weighted_rate_pct([d <= 2.0 for d in abs_sys_diffs], weights)
        late_share = _weighted_rate_pct([t > std_op for t in transits], weights)
        dd_breach = _weighted_rate_pct([r.dnd_breached for r in rows], weights)

        ts_pairs = [(r.ts_rolled, w) for r, w in zip(rows, weights, strict=True) if r.transshipped]
        ts_roll = (
            _weighted_rate_pct([f for f, _ in ts_pairs], [w for _, w in ts_pairs])
            if ts_pairs
            else 0.0
        )

        bias = round(p50 - std_op, 2)
        tail_ratio = round((p90 - p50) / max(1.0, p50 - p10), 2)

        quadrant, status, rec_op, rec_buf, rationale = _classify_lane(
            sample_size=len(rows),
            std_op=std_op,
            std_buf=std_buf,
            p10=p10,
            p50=p50,
            p80=p80,
            p90=p90,
            late_share_pct=late_share,
        )

        lane_id = f"{pol}-{pod}-{carrier}-{regime.value}"
        lanes.append(
            LaneMetrics(
                lane_id=lane_id,
                pol_locode=pol,
                pod_locode=pod,
                carrier_scac=carrier,
                route_regime=regime,
                sample_size=len(rows),
                otr_pm1_pct=otr_pm1,
                otr_pm2_pct=otr_pm2,
                p10_days=p10,
                p50_days=p50,
                p80_days=p80,
                p90_days=p90,
                std_lt_op_days=std_op,
                std_lt_buf_days=std_buf,
                std_lt_bias_days=bias,
                tail_ratio=tail_ratio,
                ts_roll_rate_pct=ts_roll,
                pod_dwell_p50=pod_dwell_p50,
                dd_breach_rate_pct=dd_breach,
                quadrant=quadrant,
                verdict=rationale,
                recommended_op_days=rec_op,
                recommended_buf_days=rec_buf,
            )
        )

        calibrations.append(
            CalibrationRecommendation(
                pol_locode=pol,
                pod_locode=pod,
                carrier_scac=carrier,
                route_regime=regime,
                sample_size=len(rows),
                current_op_days=std_op,
                current_buf_days=std_buf,
                observed_p50_days=p50,
                observed_p80_days=p80,
                observed_p90_days=p90,
                std_lt_bias_days=bias,
                recommended_op_days=rec_op,
                recommended_buf_days=rec_buf,
                delta_op_days=round((rec_op - std_op), 1) if rec_op is not None else 0.0,
                delta_buf_days=round((rec_buf - std_buf), 1) if rec_buf is not None else 0.0,
                status=status,
                rationale=rationale,
            )
        )

    lanes.sort(key=lambda m: (m.quadrant == "INSUFFICIENT_DATA", -abs(m.std_lt_bias_days)))
    calibrations.sort(key=lambda c: (c.status == "INSUFFICIENT_DATA", -abs(c.std_lt_bias_days)))
    return (lanes, calibrations)


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(val: object) -> object:
    """Neutralize CWE-1236 spreadsheet formula injection on string CSV cells."""
    if isinstance(val, str) and val.lstrip(" ")[:1] in _FORMULA_PREFIXES:
        return "'" + val
    return val


def export_calibrated_std_lt_csv(
    calibrations: list[CalibrationRecommendation],
    output_path: Path | str | None = None,
) -> str:
    """Serialize ERP Standard Lead-Time calibration recommendations to CSV."""
    columns = [
        "pol_locode", "pod_locode", "carrier_scac", "route_regime", "sample_size",
        "current_op_days", "current_buf_days", "observed_p50_days", "observed_p80_days",
        "observed_p90_days", "std_lt_bias_days", "recommended_op_days",
        "recommended_buf_days", "delta_op_days", "delta_buf_days", "status", "rationale",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for rec in calibrations:
        writer.writerow(
            {
                "pol_locode": _csv_safe(rec.pol_locode),
                "pod_locode": _csv_safe(rec.pod_locode),
                "carrier_scac": _csv_safe(rec.carrier_scac),
                "route_regime": _csv_safe(rec.route_regime.value),
                "sample_size": rec.sample_size,
                "current_op_days": rec.current_op_days,
                "current_buf_days": rec.current_buf_days,
                "observed_p50_days": rec.observed_p50_days,
                "observed_p80_days": rec.observed_p80_days,
                "observed_p90_days": rec.observed_p90_days,
                "std_lt_bias_days": rec.std_lt_bias_days,
                "recommended_op_days": "" if rec.recommended_op_days is None else rec.recommended_op_days,
                "recommended_buf_days": "" if rec.recommended_buf_days is None else rec.recommended_buf_days,
                "delta_op_days": rec.delta_op_days,
                "delta_buf_days": rec.delta_buf_days,
                "status": _csv_safe(rec.status),
                "rationale": _csv_safe(rec.rationale),
            }
        )
    csv_text = buf.getvalue()
    if output_path is not None:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(csv_text, encoding="utf-8")
    return csv_text
