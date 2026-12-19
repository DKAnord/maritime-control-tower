"""Fleet 'What Changed Since Selected Date?' diff engine.

Combines optional DuckDB SnapshotDB history with each container's embedded
`eta.slip_history` so planners immediately get selectable historical baselines
(defaulting to Yesterday) even on first offline run.
"""

from __future__ import annotations

from bisect import bisect_left
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from container_tracker.engine.danish_holidays import (
    count_working_days_with_holidays,
    to_local_date,
)
from container_tracker.models.analytics import ChangeItem, ChangeLogSnapshot
from container_tracker.models.domain import EtaSlipPoint, RouteRegime, TrackedContainer

ChangeKind = Literal["SLIPPED", "SPED_UP", "REGIME_SWITCH", "NEW_SILENT_SLIP", "NEW_DND_BURN"]

SLIP_THRESHOLD_DAYS = 0.8
CAPE_REGIME_JUMP_DAYS = 5.0


def _parse_iso_date(text: str | None) -> date | None:
    if not text:
        return None
    raw = str(text)[:10]
    if len(raw) != 10 or raw[4] != "-" or raw[7] != "-":
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _normalize_snapshot_history(
    snapshot_history: dict[str, list[dict[str, Any]]] | None,
) -> dict[str, dict[tuple[str, str], dict[str, Any]]]:
    """Normalize `{date: [rows]}` or `{shipment_ref: [rows]}` into `{date: {(ref, cid): row}}`."""
    by_date: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    for key, rows in (snapshot_history or {}).items():
        if not rows:
            continue
        if _parse_iso_date(key) is not None:
            bucket = by_date.setdefault(key[:10], {})
            for row in rows:
                ref = str(row.get("shipment_ref") or row.get("container_id") or "")
                cid = str(row.get("container_id") or "")
                if ref:
                    bucket[(ref, cid)] = row
        else:
            for row in rows:
                d_str = str(row.get("snapshot_date") or row.get("date") or "")[:10]
                if _parse_iso_date(d_str) is not None:
                    ref = str(row.get("shipment_ref") or key)
                    cid = str(row.get("container_id") or "")
                    by_date.setdefault(d_str, {})[(ref, cid)] = row
    return by_date


def _format_since_label(since_iso: str, ref_date: date) -> str:
    days_ago = (ref_date - date.fromisoformat(since_iso)).days
    return f"Yesterday ({since_iso})" if days_ago == 1 else f"{days_ago} days ago ({since_iso})"


def _index_slip_history(
    slip_history: list[EtaSlipPoint],
) -> tuple[dict[str, EtaSlipPoint], list[date], list[EtaSlipPoint]]:
    """Pre-index slip history once per container for O(1) exact and O(log K) interpolated lookups."""
    by_iso: dict[str, EtaSlipPoint] = {}
    dated_pairs: list[tuple[date, EtaSlipPoint]] = []
    for pt in slip_history:
        by_iso[pt.date] = pt
        parsed = _parse_iso_date(pt.date)
        if parsed is not None:
            dated_pairs.append((parsed, pt))
    dated_pairs.sort(key=lambda pair: pair[0])
    return by_iso, [d for d, _ in dated_pairs], [p for _, p in dated_pairs]


def _lookup_slip_baseline_indexed(
    index: tuple[dict[str, EtaSlipPoint], list[date], list[EtaSlipPoint]],
    target_iso: str,
    target_d: date | None,
) -> dict[str, Any] | None:
    """Return exact or linearly interpolated historical baseline using a pre-built slip index."""
    by_iso, dates_only, ordered_pts = index
    if not by_iso:
        return None
    exact = by_iso.get(target_iso)
    if exact is not None:
        return {
            "system_eta": exact.system_eta,
            "carrier_eta": exact.carrier_eta,
            "ais_eta": exact.ais_eta,
            "expected_p50": exact.expected_p50,
            "diff_vs_sys_days": exact.diff_vs_sys_days,
        }
    if target_d is None or not dates_only:
        return None
    pos = bisect_left(dates_only, target_d)
    if pos <= 0 or pos >= len(dates_only):
        return None
    lo_d, hi_d = dates_only[pos - 1], dates_only[pos]
    lo, hi = ordered_pts[pos - 1], ordered_pts[pos]
    frac = (target_d - lo_d).days / max(1, (hi_d - lo_d).days)
    interp_diff = round(lo.diff_vs_sys_days + frac * (hi.diff_vs_sys_days - lo.diff_vs_sys_days), 2)
    sys_d = _parse_iso_date(lo.system_eta) or _parse_iso_date(hi.system_eta)
    interp_p50 = (sys_d + timedelta(days=round(interp_diff))).isoformat() if sys_d else lo.expected_p50
    return {
        "system_eta": lo.system_eta,
        "carrier_eta": lo.carrier_eta,
        "ais_eta": lo.ais_eta,
        "expected_p50": interp_p50,
        "diff_vs_sys_days": interp_diff,
    }


def _lookup_slip_baseline(slip_history: list[EtaSlipPoint], target_iso: str) -> dict[str, Any] | None:
    """Return exact or linearly interpolated historical baseline from `slip_history`."""
    if not slip_history:
        return None
    return _lookup_slip_baseline_indexed(_index_slip_history(slip_history), target_iso, _parse_iso_date(target_iso))


def _extract_prev_diff(baseline: dict[str, Any]) -> float:
    if baseline.get("diff_vs_sys_days") is not None:
        return round(float(baseline["diff_vs_sys_days"]), 2)
    p50_d, sys_d = _parse_iso_date(baseline.get("expected_p50")), _parse_iso_date(baseline.get("system_eta"))
    return float((p50_d - sys_d).days) if (p50_d and sys_d) else 0.0


def _was_silent_slip_on_date(baseline: dict[str, Any], prev_diff: float) -> bool:
    prev_pace = str(baseline.get("pace_status") or "").upper()
    if prev_pace:
        return prev_pace == "SILENT_SLIP"
    ais_d, car_d = _parse_iso_date(baseline.get("ais_eta")), _parse_iso_date(baseline.get("carrier_eta"))
    return (ais_d - car_d).days > 2 if (ais_d and car_d) else prev_diff >= 3.0


def _entered_dnd_burn_since(container: TrackedContainer, baseline: dict[str, Any], since_iso: str) -> bool:
    dnd = container.risk.dnd
    if dnd.total_exposure_usd <= 0.0:
        return False
    if baseline.get("dnd_exposure_usd") is not None:
        return float(baseline["dnd_exposure_usd"]) <= 0.0
    disc_dt = container.input.pod_discharge_actual_utc or container.input.pod_arrival_actual_utc
    if disc_dt is None:
        return False
    since_d, disc_d = date.fromisoformat(since_iso), to_local_date(disc_dt, container.input.pod_timezone)
    if since_d <= disc_d:
        return True
    if dnd.calendar_mode == "WORKING":
        prev_used, _ = count_working_days_with_holidays(disc_d, since_d, container.input.pod_locode)
    else:
        prev_used = float((since_d - disc_d).days)
    return prev_used <= float(dnd.free_days_total) and dnd.free_days_used > float(dnd.free_days_total)


def _classify_container_delta(
    container: TrackedContainer,
    baseline: dict[str, Any],
    since_iso: str,
) -> tuple[float, ChangeItem | None]:
    """Compare one container's current state against `baseline` on `since_iso`."""
    prev_diff = _extract_prev_diff(baseline)
    curr_diff = round(float(container.eta.diff_exp_vs_sys_days), 2)
    delta_days = round(curr_diff - prev_diff, 2)

    curr_eta = to_local_date(container.eta.expected_p50_target_utc, container.input.pod_timezone).isoformat()
    sys_date = to_local_date(container.eta.system_eta_target_utc, container.input.pod_timezone)
    prev_eta = str(baseline.get("expected_p50") or (sys_date + timedelta(days=round(prev_diff))).isoformat())[:10]

    regime = container.vessel.route_regime if container.vessel is not None else container.input.route_regime
    change_type: ChangeKind | None = None
    summary = ""

    if regime == RouteRegime.CAPE and delta_days >= CAPE_REGIME_JUMP_DAYS:
        change_type = "REGIME_SWITCH"
        summary = f"Cape reroute regime jump ({delta_days:+.1f}d vs {since_iso}; ETA {prev_eta} → {curr_eta})"
    elif container.eta.silent_slip and not _was_silent_slip_on_date(baseline, prev_diff):
        change_type = "NEW_SILENT_SLIP"
        reason = container.eta.silent_slip_reason or "AIS physics trails quoted carrier ETA"
        summary = f"New silent slip ({delta_days:+.1f}d vs {since_iso}): {reason}"
    elif _entered_dnd_burn_since(container, baseline, since_iso):
        change_type = "NEW_DND_BURN"
        dnd = container.risk.dnd
        summary = (
            f"Entered D&D burn at {container.input.pod_locode} "
            f"(${dnd.total_exposure_usd:,.0f} exposure, ${dnd.daily_burn_rate_usd:,.0f}/d)"
        )
    elif delta_days >= SLIP_THRESHOLD_DAYS:
        change_type = "SLIPPED"
        summary = f"ETA slipped {delta_days:+.1f}d vs {since_iso} ({prev_eta} → {curr_eta}, {curr_diff:+.1f}d vs ERP)"
    elif delta_days <= -SLIP_THRESHOLD_DAYS:
        change_type = "SPED_UP"
        summary = f"ETA improved {delta_days:+.1f}d vs {since_iso} ({prev_eta} → {curr_eta}, {curr_diff:+.1f}d vs ERP)"

    if change_type is None:
        return (delta_days, None)

    vessel_name = (
        (container.vessel.vessel_name if container.vessel is not None else container.input.vessel_name)
        or "Unassigned"
    )
    return (
        delta_days,
        ChangeItem(
            container_id=container.input.container_id or container.input.shipment_ref,
            shipment_ref=container.input.shipment_ref,
            lane=f"{container.input.pol_locode}→{container.input.pod_locode}",
            carrier_scac=container.input.carrier_scac,
            vessel_name=vessel_name,
            change_type=change_type,
            prev_diff_days=prev_diff,
            curr_diff_days=curr_diff,
            delta_days=delta_days,
            prev_eta=prev_eta,
            curr_eta=curr_eta,
            summary=summary,
        ),
    )


def _collect_candidate_dates(
    containers: list[TrackedContainer],
    ref_date: date,
    snap_by_date: dict[str, dict[tuple[str, str], dict[str, Any]]],
) -> list[str]:
    ref_iso = ref_date.isoformat()
    yesterday_iso = (ref_date - timedelta(days=1)).isoformat()
    dates: set[str] = {d for d in snap_by_date if d < ref_iso}
    has_bracket = False

    for c in containers:
        valid = [pt.date for pt in c.eta.slip_history if _parse_iso_date(pt.date) is not None]
        dates.update(d for d in valid if d < ref_iso)
        if valid and min(valid) < yesterday_iso < max(valid):
            has_bracket = True

    if yesterday_iso not in dates and has_bracket:
        dates.add(yesterday_iso)
    return sorted(dates, reverse=True)


def build_change_logs(
    containers: list[TrackedContainer],
    reference_now: datetime,
    snapshot_history: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[list[str], str | None, dict[str, ChangeLogSnapshot]]:
    """Build 'What Changed Since <Date>' snapshots across all historical dates.

    Returns `(available_since_dates, default_since_date, change_logs)` with dates
    sorted newest-first and `default_since_date` defaulting to Yesterday.
    """
    ref_utc = reference_now.astimezone(UTC) if reference_now.tzinfo else reference_now.replace(tzinfo=UTC)
    ref_date = ref_utc.date()
    yesterday_iso = (ref_date - timedelta(days=1)).isoformat()

    snap_by_date = _normalize_snapshot_history(snapshot_history)
    available_dates = _collect_candidate_dates(containers, ref_date, snap_by_date)
    if not available_dates:
        return ([], None, {})

    slip_indices = [_index_slip_history(c.eta.slip_history) for c in containers]
    change_logs: dict[str, ChangeLogSnapshot] = {}
    for since_iso in available_dates:
        since_d = _parse_iso_date(since_iso)
        snap_rows = snap_by_date.get(since_iso, {})
        items: list[ChangeItem] = []
        deltas: list[float] = []

        for c, slip_idx in zip(containers, slip_indices, strict=True):
            baseline = snap_rows.get((c.input.shipment_ref, c.input.container_id or "")) or _lookup_slip_baseline_indexed(
                slip_idx, since_iso, since_d
            )
            if baseline is None:
                continue
            delta_d, item = _classify_container_delta(c, baseline, since_iso)
            deltas.append(delta_d)
            if item is not None:
                items.append(item)

        items.sort(key=lambda it: (-abs(it.delta_days), it.shipment_ref))
        change_logs[since_iso] = ChangeLogSnapshot(
            since_date=since_iso,
            label=_format_since_label(since_iso, ref_date),
            slipped_count=sum(1 for it in items if it.change_type == "SLIPPED"),
            sped_up_count=sum(1 for it in items if it.change_type == "SPED_UP"),
            regime_switched_count=sum(1 for it in items if it.change_type == "REGIME_SWITCH"),
            new_silent_slips=sum(1 for it in items if it.change_type == "NEW_SILENT_SLIP"),
            new_dnd_entries=sum(1 for it in items if it.change_type == "NEW_DND_BURN"),
            avg_diff_delta_days=round(sum(deltas) / len(deltas), 2) if deltas else 0.0,
            items=items,
        )

    default_since = yesterday_iso if yesterday_iso in change_logs else available_dates[0]
    return (available_dates, default_since, change_logs)


__all__ = ["build_change_logs"]
