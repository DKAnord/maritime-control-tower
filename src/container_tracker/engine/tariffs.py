"""Tiered ocean Demurrage & Detention (D&D) and Port Storage exposure engine.

Supports multi-currency tariffs, 20FT/40FT/40HC/40RF reefer (1.5x) multipliers,
Combined vs. Split D&D schedules, and CALENDAR vs. WORKING day free-time clocks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from container_tracker.engine.danish_holidays import (
    add_working_days_with_holidays,
    count_working_days_with_holidays,
    to_local_date,
)
from container_tracker.models.domain import ContainerInput, DndExposure, LifecycleStage

DdMode = Literal["combined", "split"]
CalendarMode = Literal["CALENDAR", "WORKING"]

DEFAULT_EQUIPMENT_MULTIPLIERS: dict[str, float] = {
    "20FT": 0.75, "20GP": 0.75, "20DC": 0.75,
    "40FT": 1.0, "40GP": 1.0, "40DC": 1.0, "40HC": 1.0, "45HC": 1.15,
    "20RF": 1.30, "40RF": 1.50, "40RH": 1.50,
}

# (comb_free, comb_rates, dem_free, dem_rates, det_free, det_rates)
_CARRIER_PROFILES: dict[str, tuple[int, tuple[float, float, float], int, tuple[float, float, float], int, tuple[float, float, float]]] = {
    "MAEU": (6, (155, 260, 370), 4, (150, 250, 350), 6, (95, 165, 245)),
    "MSCU": (7, (140, 235, 330), 5, (135, 225, 320), 7, (85, 150, 220)),
    "HLCU": (6, (160, 265, 380), 4, (155, 255, 365), 6, (100, 170, 250)),
    "CMDU": (7, (145, 240, 340), 4, (140, 235, 335), 7, (90, 155, 230)),
    "ONEY": (7, (140, 230, 325), 5, (135, 220, 315), 7, (85, 145, 215)),
}


@dataclass(frozen=True)
class TariffTier:
    """One escalation bracket after free time expires (`up_to_day=None` = top tier)."""

    up_to_day: int | None
    rate_per_day: float


@dataclass
class CarrierTariff:
    """Carrier D&D and terminal port storage schedule."""

    carrier_code: str = "DEFAULT"
    currency: str = "USD"
    dd_mode: DdMode = "split"
    calendar_mode: CalendarMode = "CALENDAR"
    combined_free_days: int = 7
    combined_tiers: list[TariffTier] = field(
        default_factory=lambda: [TariffTier(4, 150.0), TariffTier(9, 250.0), TariffTier(None, 350.0)]
    )
    demurrage_free_days: int = 4
    demurrage_tiers: list[TariffTier] = field(
        default_factory=lambda: [TariffTier(4, 150.0), TariffTier(9, 250.0), TariffTier(None, 350.0)]
    )
    detention_free_days: int = 7
    detention_tiers: list[TariffTier] = field(
        default_factory=lambda: [TariffTier(4, 95.0), TariffTier(9, 165.0), TariffTier(None, 240.0)]
    )
    port_storage_free_days: int = 5
    port_storage_rate_per_day: float = 45.0
    equipment_multipliers: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_EQUIPMENT_MULTIPLIERS)
    )

    def multiplier_for(self, equipment_type: str | None) -> float:
        """Return size/reefer cost multiplier (40RF -> 1.5x)."""
        if not equipment_type:
            return 1.0
        key = equipment_type.strip().upper()
        if key in self.equipment_multipliers:
            return self.equipment_multipliers[key]
        if "RF" in key or "RH" in key or "REEF" in key:
            return 1.50
        return 0.75 if key.startswith("20") else 1.0


def _normalize_calendar_mode(clock_rule: str) -> CalendarMode:
    return "WORKING" if clock_rule.strip().upper().startswith("WORK") else "CALENDAR"


def count_elapsed_days(
    start_day: date,
    end_day: date,
    calendar_mode: str = "CALENDAR",
    port_locode: str = "",
) -> int:
    """Count elapsed calendar or working (Mon-Fri, excl. DK holidays for DK*) days in `(start_day, end_day]`."""
    if end_day <= start_day:
        return 0
    if _normalize_calendar_mode(calendar_mode) == "CALENDAR":
        return (end_day - start_day).days
    working_days, _ = count_working_days_with_holidays(start_day, end_day, port_locode)
    return int(working_days)


def compute_last_free_day(
    start_day: date,
    free_days: int,
    calendar_mode: str = "CALENDAR",
    port_locode: str = "",
) -> date:
    """Return the last free day (LFD) under calendar or working-day (DK holiday-aware) rules."""
    if free_days <= 0:
        return start_day
    if _normalize_calendar_mode(calendar_mode) == "CALENDAR":
        return start_day + timedelta(days=free_days)
    lfd, _ = add_working_days_with_holidays(start_day, free_days, port_locode)
    return lfd


def default_carrier_tariffs(dd_mode: DdMode = "split", currency: str = "USD") -> dict[str, CarrierTariff]:
    """Return synthetic benchmark D&D schedules keyed by carrier SCAC."""
    fx = 0.92 if currency.upper() == "EUR" else 1.0

    def _tiers(rates: tuple[float, float, float]) -> list[TariffTier]:
        return [
            TariffTier(4, round(rates[0] * fx, 2)),
            TariffTier(9, round(rates[1] * fx, 2)),
            TariffTier(None, round(rates[2] * fx, 2)),
        ]

    out = {
        scac: CarrierTariff(
            carrier_code=scac,
            currency=currency.upper(),
            dd_mode=dd_mode,
            combined_free_days=cf,
            combined_tiers=_tiers(cr),
            demurrage_free_days=df,
            demurrage_tiers=_tiers(dr),
            detention_free_days=tf,
            detention_tiers=_tiers(tr),
            port_storage_free_days=5,
            port_storage_rate_per_day=round(45.0 * fx, 2),
        )
        for scac, (cf, cr, df, dr, tf, tr) in _CARRIER_PROFILES.items()
    }
    out["DEFAULT"] = out["MSCU"]
    return out


def resolve_carrier_tariff(
    carrier_scac: str | None, dd_mode: DdMode = "split", currency: str = "USD"
) -> CarrierTariff:
    """Resolve tariff schedule for a carrier SCAC with safe default fallback."""
    table = default_carrier_tariffs(dd_mode=dd_mode, currency=currency)
    return table.get((carrier_scac or "DEFAULT").strip().upper(), table["DEFAULT"])


def tiered_cost(
    total_days: int, free_days: int, tiers: list[TariffTier], mult: float = 1.0
) -> tuple[float, float, float, float]:
    """Compute escalating tiered cost over chargeable days past free time."""
    chargeable = max(0, total_days - free_days)
    if chargeable == 0:
        return (0.0, 0.0, 0.0, 0.0)
    buckets = [0.0, 0.0, 0.0]
    prev_cap = 0
    for idx, tier in enumerate(tiers):
        if chargeable <= prev_cap:
            break
        cap = chargeable if tier.up_to_day is None else min(chargeable, tier.up_to_day)
        buckets[min(idx, 2)] += max(0, cap - prev_cap) * tier.rate_per_day * mult
        prev_cap = cap
    return (round(sum(buckets), 2), round(buckets[0], 2), round(buckets[1], 2), round(buckets[2], 2))


def marginal_daily_rate(chargeable_day: int, tiers: list[TariffTier], mult: float = 1.0) -> float:
    """Return daily burn rate applicable on the given 1-indexed chargeable day."""
    if not tiers:
        return 0.0
    day_idx = max(1, chargeable_day)
    for tier in tiers:
        if tier.up_to_day is None or day_idx <= tier.up_to_day:
            return round(tier.rate_per_day * mult, 2)
    return round(tiers[-1].rate_per_day * mult, 2)


def compute_dnd_exposure(
    *,
    port_discharge_date: date | None,
    as_of_date: date,
    projected_gate_out_date: date | None = None,
    projected_empty_return_date: date | None = None,
    equipment_type: str = "40HC",
    carrier_scac: str = "DEFAULT",
    tariff: CarrierTariff | None = None,
    free_days_demurrage: int | None = None,
    free_days_detention: int | None = None,
    combined_dnd: bool = False,
    calendar_mode: str = "CALENDAR",
    currency: str = "USD",
    projected_pod_dwell_days: float = 3.5,
    projected_inland_turn_days: float = 3.0,
    port_locode: str = "",
    is_delivered: bool = False,
) -> DndExposure:
    """Compute live D&D free-time countdown, daily burn rate, and total exposure."""
    mode: DdMode = "combined" if combined_dnd else "split"
    t = tariff or resolve_carrier_tariff(carrier_scac, dd_mode=mode, currency=currency)
    cal_mode = _normalize_calendar_mode(calendar_mode or t.calendar_mode)
    mult = t.multiplier_for(equipment_type)

    dem_free = max(0, free_days_demurrage if free_days_demurrage is not None else t.demurrage_free_days)
    det_free = max(0, free_days_detention if free_days_detention is not None else t.detention_free_days)
    comb_free = max(
        0,
        dem_free + max(0, det_free // 2)
        if combined_dnd and free_days_demurrage is not None
        else t.combined_free_days,
    )
    primary_free = comb_free if combined_dnd else dem_free
    holidays_excluded: list[str] = []

    if port_discharge_date is None:
        port_days = max(0, math.ceil(projected_pod_dwell_days))
        det_days = max(0, math.ceil(projected_inland_turn_days))
        total_days = port_days + det_days
        days_used = 0
        free_rem = float(primary_free)
    else:
        if is_delivered:
            est_gate = min(
                as_of_date,
                port_discharge_date + timedelta(days=max(1, math.ceil(projected_pod_dwell_days))),
            )
            gate_out = projected_gate_out_date or max(port_discharge_date, est_gate)
            est_ret = min(
                as_of_date,
                gate_out + timedelta(days=max(1, math.ceil(projected_inland_turn_days))),
            )
            empty_ret = projected_empty_return_date or max(gate_out, est_ret)
            clock_end = min(as_of_date, gate_out)
        else:
            gate_out = projected_gate_out_date or max(
                as_of_date + timedelta(days=1),
                port_discharge_date + timedelta(days=max(1, math.ceil(projected_pod_dwell_days))),
            )
            empty_ret = projected_empty_return_date or (
                gate_out + timedelta(days=max(1, math.ceil(projected_inland_turn_days)))
            )
            clock_end = as_of_date
        if cal_mode == "WORKING":
            used_f, excl_used = count_working_days_with_holidays(port_discharge_date, clock_end, port_locode)
            port_f, excl_port = count_working_days_with_holidays(port_discharge_date, gate_out, port_locode)
            total_f, excl_total = count_working_days_with_holidays(port_discharge_date, empty_ret, port_locode)
            det_f, excl_det = count_working_days_with_holidays(gate_out, empty_ret, port_locode)
            days_used, port_days, total_days, det_days = int(used_f), int(port_f), int(total_f), int(det_f)
            holidays_excluded = sorted(set(excl_used) | set(excl_port) | set(excl_total) | set(excl_det))
        else:
            days_used = count_elapsed_days(port_discharge_date, clock_end, cal_mode)
            port_days = count_elapsed_days(port_discharge_date, gate_out, cal_mode)
            total_days = count_elapsed_days(port_discharge_date, empty_ret, cal_mode)
            det_days = count_elapsed_days(gate_out, empty_ret, cal_mode)
        free_rem = float(primary_free - days_used)

    storage_days = max(0, port_days - t.port_storage_free_days)
    storage_cost = round(storage_days * t.port_storage_rate_per_day * mult, 2)

    if combined_dnd:
        dem_cost, _, _, _ = tiered_cost(total_days, comb_free, t.combined_tiers, mult)
        det_cost = 0.0
        over_dem, over_det = max(0.0, float(total_days - comb_free)), 0.0
        active_tiers = t.combined_tiers
    else:
        dem_cost, _, _, _ = tiered_cost(port_days, dem_free, t.demurrage_tiers, mult)
        det_cost, _, _, _ = tiered_cost(det_days, det_free, t.detention_tiers, mult)
        over_dem, over_det = max(0.0, float(port_days - dem_free)), max(0.0, float(det_days - det_free))
        active_tiers = t.demurrage_tiers

    if is_delivered:
        burn = 0.0
    elif port_discharge_date is None:
        burn = marginal_daily_rate(int(over_dem) + 1, active_tiers, mult) if over_dem > 0 else 0.0
    elif days_used >= primary_free:
        storage_burn = t.port_storage_rate_per_day * mult if days_used >= t.port_storage_free_days else 0.0
        burn = marginal_daily_rate(days_used - primary_free + 1, active_tiers, mult) + storage_burn
    elif free_rem <= 2.0:
        burn = marginal_daily_rate(1, active_tiers, mult)
    else:
        burn = 0.0

    total_exp = round(dem_cost + det_cost + storage_cost, 2)
    return DndExposure(
        currency=t.currency,
        free_days_total=primary_free,
        free_days_used=float(days_used),
        free_days_remaining=round(free_rem, 2),
        calendar_mode=cal_mode,
        combined_dnd=combined_dnd,
        projected_demurrage_days=over_dem,
        projected_detention_days=over_det,
        demurrage_usd=dem_cost,
        detention_usd=det_cost,
        port_storage_usd=storage_cost,
        total_exposure_usd=total_exp,
        daily_burn_rate_usd=round(burn, 2),
        at_risk=(not is_delivered) and (total_exp > 0.0 or (port_discharge_date is not None and free_rem <= 2.0)),
        holidays_excluded=holidays_excluded,
    )


def compute_container_dnd(
    container: ContainerInput,
    as_of_utc: datetime,
    projected_pod_dwell_days: float = 3.5,
    tariff: CarrierTariff | None = None,
) -> DndExposure:
    """Convenience wrapper extracting D&D inputs directly from `ContainerInput`."""
    disc_dt = container.pod_discharge_actual_utc or container.pod_arrival_actual_utc
    return compute_dnd_exposure(
        port_discharge_date=to_local_date(disc_dt, container.pod_timezone) if disc_dt is not None else None,
        as_of_date=to_local_date(as_of_utc, container.pod_timezone),
        equipment_type=container.equipment_type,
        carrier_scac=container.carrier_scac,
        tariff=tariff,
        free_days_demurrage=container.free_days_demurrage,
        free_days_detention=container.free_days_detention,
        combined_dnd=container.combined_dnd,
        calendar_mode=container.free_day_calendar,
        projected_pod_dwell_days=projected_pod_dwell_days,
        projected_inland_turn_days=max(2.0, container.inland_dray_days),
        port_locode=container.pod_locode,
        is_delivered=(container.stage == LifecycleStage.S8_DELIVERED),
    )
