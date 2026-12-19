"""POD Arrival-Wave Bunching Crunch Detector & Head-to-Head Carrier Scorecards.

Identifies 48-hour destination-port container bunching waves that stress drayage/chassis
capacity and inflate D&D burn, and scores ocean carriers across reliability, ERP schedule
adherence, silent-slip transparency, and risk exposure.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from container_tracker.engine.danish_holidays import to_local_date
from container_tracker.engine.sea_router import load_port_catalog
from container_tracker.models.analytics import ArrivalWave, CarrierScorecard, LaneMetrics
from container_tracker.models.domain import PaceStatus, PortCongestion, TrackedContainer

CRUNCH_MIN_CONTAINERS = 3
CRUNCH_WINDOW_HOURS = 48.0
DEFAULT_SURGE_DAILY_RATE_USD = 175.0
CRUNCH_DRAYAGE_PREMIUM_USD = 125.0

CARRIER_NAMES: dict[str, str] = {
    "MAEU": "Maersk", "MSCU": "MSC", "CMDU": "CMA CGM", "HLCU": "Hapag-Lloyd",
    "HLAG": "Hapag-Lloyd", "ONEY": "ONE", "EGLV": "Evergreen", "COSU": "COSCO",
    "ZIMU": "ZIM", "OOLU": "OOCL", "YMLU": "Yang Ming", "HDMU": "HMM",
}

_GRADE_ORDER: dict[str, int] = {"A": 0, "B": 1, "C": 2, "D": 3}


def resolve_carrier_name(scac: str) -> str:
    """Resolve an ocean carrier SCAC code to a human-readable carrier name."""
    code = scac.strip().upper()
    return CARRIER_NAMES.get(code, code or "Unknown")


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _max_48h_window_for_day(
    pod_timestamps: list[datetime],
    day_timestamps: list[datetime],
) -> int:
    """Return max containers arriving at the POD in any 48h window touching `day_timestamps`.

    Expects `pod_timestamps` and `day_timestamps` to be sorted ascending (O(N log N) / O(M)).
    """
    if not pod_timestamps or not day_timestamps:
        return 0
    window = timedelta(hours=CRUNCH_WINDOW_HOURS)
    best = len(day_timestamps)
    n_pod = len(pod_timestamps)
    n_day = len(day_timestamps)
    lo = bisect_left(pod_timestamps, day_timestamps[0] - window)
    hi = bisect_right(pod_timestamps, day_timestamps[-1])
    right = lo
    d_ptr = 0
    for left in range(lo, hi):
        start_ts = pod_timestamps[left]
        if left > lo and start_ts == pod_timestamps[left - 1]:
            continue
        end_ts = start_ts + window
        while d_ptr < n_day and day_timestamps[d_ptr] < start_ts:
            d_ptr += 1
        if d_ptr >= n_day:
            break
        if day_timestamps[d_ptr] > end_ts:
            continue
        while right < n_pod and pod_timestamps[right] <= end_ts:
            right += 1
        count = right - left
        if count > best:
            best = count
    return best


def _estimate_wave_extra_dd_usd(
    day_containers: list[TrackedContainer],
    win_48h_count: int,
    severity: Literal["NORMAL", "ELEVATED", "CRUNCH"],
    congestion: PortCongestion | None,
) -> float:
    """Estimate incremental D&D and chassis/drayage surge risk USD for an arrival wave."""
    if severity == "NORMAL" or not day_containers:
        return 0.0

    cong_idx = congestion.congestion_index if congestion is not None else 25.0
    anch_wait = congestion.anchorage_wait_days if congestion is not None else 0.5
    bunching_extra_days = max(0.0, (win_48h_count - 1) * 0.55)
    congestion_mult = 1.0 + (cong_idx / 100.0) * 0.60 + max(0.0, anch_wait - 1.0) * 0.15

    total_usd = 0.0
    for c in day_containers:
        burn = (
            c.risk.dnd.daily_burn_rate_usd
            if c.risk.dnd.daily_burn_rate_usd > 0.0
            else DEFAULT_SURGE_DAILY_RATE_USD
        )
        if severity == "CRUNCH":
            total_usd += bunching_extra_days * congestion_mult * burn + CRUNCH_DRAYAGE_PREMIUM_USD
        else:
            total_usd += 0.50 * bunching_extra_days * congestion_mult * burn
    return round(total_usd, 2)


def compute_arrival_waves(
    containers: list[TrackedContainer],
    port_congestions: list[PortCongestion],
) -> list[ArrivalWave]:
    """Group containers by (POD, expected P50 arrival date) and flag 48h bunching crunches."""
    if not containers:
        return []

    cong_by_pod = {pc.locode.strip().upper(): pc for pc in port_congestions}
    port_catalog = load_port_catalog()

    pod_all_ts: dict[str, list[datetime]] = defaultdict(list)
    buckets: dict[tuple[str, date], list[TrackedContainer]] = defaultdict(list)

    for c in containers:
        pod_u = c.input.pod_locode.strip().upper()
        eta_utc = _to_utc(c.eta.expected_p50_pod_utc)
        pod_all_ts[pod_u].append(eta_utc)
        buckets[(pod_u, to_local_date(eta_utc, c.input.pod_timezone))].append(c)

    for ts_list in pod_all_ts.values():
        ts_list.sort()

    waves: list[ArrivalWave] = []
    for (pod_u, arrival_day), day_items in buckets.items():
        day_ts = sorted(_to_utc(c.eta.expected_p50_pod_utc) for c in day_items)
        win_48h = _max_48h_window_for_day(pod_all_ts[pod_u], day_ts)
        cong = cong_by_pod.get(pod_u)

        is_crunch = win_48h >= CRUNCH_MIN_CONTAINERS
        if is_crunch:
            severity: Literal["NORMAL", "ELEVATED", "CRUNCH"] = "CRUNCH"
        elif win_48h == 2 or (
            cong is not None and (cong.congestion_index >= 55.0 or cong.anchorage_wait_days >= 2.0)
        ):
            severity = "ELEVATED"
        else:
            severity = "NORMAL"

        vessel_keys = {
            (c.input.vessel_imo or c.input.vessel_name or c.input.shipment_ref).strip().upper()
            for c in day_items
        }
        refs = sorted(c.input.shipment_ref for c in day_items)
        pod_name = (
            cong.name
            if cong is not None
            else str(port_catalog.get(pod_u, {}).get("name", pod_u))
        )
        extra_dd = _estimate_wave_extra_dd_usd(day_items, win_48h, severity, cong)

        waves.append(
            ArrivalWave(
                pod_locode=pod_u,
                pod_name=pod_name,
                date=arrival_day.isoformat(),
                container_count=len(day_items),
                vessel_count=len(vessel_keys),
                is_crunch=is_crunch,
                crunch_severity=severity,
                estimated_extra_dd_usd=extra_dd,
                container_refs=refs,
            )
        )

    waves.sort(key=lambda w: (w.date, -w.container_count, w.pod_locode))
    return waves


def _grade_carrier(
    *,
    reliability_pm2_pct: float,
    avg_diff_vs_sys_days: float,
    silent_slip_rate_pct: float,
    avg_risk_score: float,
) -> Literal["A", "B", "C", "D"]:
    """Compute composite letter grade (A/B/C/D) from reliability, pace, transparency, and risk."""
    pace_score = max(0.0, min(100.0, 100.0 - max(0.0, avg_diff_vs_sys_days) * 12.0))
    transparency_score = max(0.0, 100.0 - silent_slip_rate_pct * 2.0)
    risk_clean_score = max(0.0, 100.0 - avg_risk_score)
    composite = (
        0.50 * reliability_pm2_pct
        + 0.20 * pace_score
        + 0.15 * transparency_score
        + 0.15 * risk_clean_score
    )
    if composite >= 78.0 and silent_slip_rate_pct <= 15.0:
        return "A"
    if composite >= 62.0:
        return "B"
    if composite >= 45.0:
        return "C"
    return "D"


def compute_carrier_scorecards(
    containers: list[TrackedContainer],
    lanes: list[LaneMetrics],
) -> list[CarrierScorecard]:
    """Compute head-to-head ocean carrier reliability, pace, D&D burn, and letter grades."""
    by_carrier_ctns: dict[str, list[TrackedContainer]] = defaultdict(list)
    by_carrier_lanes: dict[str, list[LaneMetrics]] = defaultdict(list)

    for c in containers:
        scac = c.input.carrier_scac.strip().upper()
        if scac:
            by_carrier_ctns[scac].append(c)
    for lane in lanes:
        scac = lane.carrier_scac.strip().upper()
        if scac:
            by_carrier_lanes[scac].append(lane)

    all_scacs = sorted(set(by_carrier_ctns) | set(by_carrier_lanes))
    scorecards: list[CarrierScorecard] = []

    for scac in all_scacs:
        ctns = by_carrier_ctns.get(scac, [])
        c_lanes = by_carrier_lanes.get(scac, [])
        active_n = len(ctns)
        completed_n = sum(lane.sample_size for lane in c_lanes)

        if completed_n > 0:
            rel_pm2 = round(
                sum(lane.otr_pm2_pct * lane.sample_size for lane in c_lanes) / completed_n,
                1,
            )
        elif active_n > 0:
            within_pm2 = sum(1 for c in ctns if abs(c.eta.diff_exp_vs_sys_days) <= 2.0)
            rel_pm2 = round((within_pm2 / active_n) * 100.0, 1)
        else:
            rel_pm2 = 0.0

        if active_n > 0:
            avg_diff = round(sum(c.eta.diff_exp_vs_sys_days for c in ctns) / active_n, 2)
            silent_rate = round(
                (sum(1 for c in ctns if c.eta.silent_slip) / active_n) * 100.0, 1
            )
            faster_rate = round(
                (sum(1 for c in ctns if c.eta.pace_status == PaceStatus.FASTER) / active_n)
                * 100.0,
                1,
            )
            total_dnd = round(sum(c.risk.dnd.total_exposure_usd for c in ctns), 2)
            avg_risk = round(sum(c.risk.total_score for c in ctns) / active_n, 1)
        else:
            avg_diff = (
                round(
                    sum(lane.std_lt_bias_days * lane.sample_size for lane in c_lanes)
                    / completed_n,
                    2,
                )
                if completed_n > 0
                else 0.0
            )
            silent_rate = 0.0
            faster_rate = 0.0
            total_dnd = 0.0
            avg_risk = 0.0

        grade = _grade_carrier(
            reliability_pm2_pct=rel_pm2,
            avg_diff_vs_sys_days=avg_diff,
            silent_slip_rate_pct=silent_rate,
            avg_risk_score=avg_risk,
        )
        scorecards.append(
            CarrierScorecard(
                carrier_scac=scac,
                carrier_name=resolve_carrier_name(scac),
                active_containers=active_n,
                completed_shipments=completed_n,
                reliability_pm2_pct=rel_pm2,
                avg_diff_vs_sys_days=avg_diff,
                silent_slip_rate_pct=silent_rate,
                faster_rate_pct=faster_rate,
                total_dnd_usd=total_dnd,
                avg_risk_score=avg_risk,
                grade=grade,
            )
        )

    scorecards.sort(
        key=lambda s: (_GRADE_ORDER[s.grade], -s.reliability_pm2_pct, s.avg_diff_vs_sys_days, s.carrier_scac)
    )
    return scorecards
