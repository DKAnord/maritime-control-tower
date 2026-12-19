"""Deterministic seeded synthetic fleet generator (seed=42, 42 containers, 14 vessels, 120 history)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from container_tracker.inputs._synthetic_data import (
    HISTORY_STRATA,
    MAERSK_OWNER_PREFIXES,
    OWNER_PREFIXES,
    REFERENCE_NOW_UTC,
    VESSEL_SPECS,
    build_default_std_lts,
)
from container_tracker.inputs.base import (
    InputDataset,
    compute_imo_check_digit,
    compute_iso6346_check_digit,
)
from container_tracker.models.dcsa import (
    DCSAEvent,
    EventClassifier,
    EventType,
    TrackingFidelity,
)
from container_tracker.models.domain import (
    ContainerInput,
    EtaSlipPoint,
    HistoricalShipment,
    LifecycleStage,
    MilestoneScope,
    RouteRegime,
    VesselInput,
    VesselPosition,
)


def _make_iso6346(scac: str, serial_num: int) -> str:
    if scac.upper() == "MAEU":
        prefix = MAERSK_OWNER_PREFIXES[serial_num % len(MAERSK_OWNER_PREFIXES)]
    else:
        prefix = OWNER_PREFIXES.get(scac.upper(), "TRIU")
    prefix10 = f"{prefix}{serial_num:06d}"
    return f"{prefix10}{compute_iso6346_check_digit(prefix10)}"


def _make_imo(imo6: str) -> str:
    return f"{imo6}{compute_imo_check_digit(imo6)}"


def _build_slip_history(
    rng: random.Random,
    sys_eta: datetime,
    final_diff_days: float,
    tag: str,
) -> list[EtaSlipPoint]:
    """Generate a deterministic 14-day daily ETA slip trajectory."""
    pts: list[EtaSlipPoint] = []
    for day_idx in range(14):
        snap_dt = REFERENCE_NOW_UTC - timedelta(days=13 - day_idx)
        frac = day_idx / 13.0
        if tag == "cape_reroute":
            exp_diff = 0.4 + (final_diff_days - 0.4) * (1.0 if frac > 0.45 else frac * 0.4)
            car_diff = exp_diff - 0.6
        elif tag == "silent_slip":
            car_diff = 0.2 + 0.2 * frac
            exp_diff = 0.3 + (final_diff_days - 0.3) * (frac**1.2)
        else:
            exp_diff = final_diff_days * (0.25 + 0.75 * frac) + rng.uniform(-0.15, 0.15)
            car_diff = exp_diff * 0.92
        ais_diff = exp_diff + rng.uniform(-0.2, 0.25)
        pts.append(
            EtaSlipPoint(
                date=snap_dt.date().isoformat(),
                system_eta=sys_eta.date().isoformat(),
                carrier_eta=(sys_eta + timedelta(days=car_diff)).date().isoformat(),
                ais_eta=(sys_eta + timedelta(days=ais_diff)).date().isoformat(),
                expected_p50=(sys_eta + timedelta(days=exp_diff)).date().isoformat(),
                diff_vs_sys_days=round(exp_diff, 2),
            )
        )
    return pts


def _build_historical_shipments(rng: random.Random) -> list[HistoricalShipment]:
    """Generate 120 completed shipments spanning global corridors (Suez/Cape/Panama/Direct) & all 4 quadrants."""
    history: list[HistoricalShipment] = []
    seq = 1
    for pol, pod, scac, regime, count, mean_d, std_d, std_op, ts_p, roll_p, dnd_p in HISTORY_STRATA:
        for i in range(count):
            atd = REFERENCE_NOW_UTC - timedelta(days=int(65 + i * 4 + rng.uniform(0, 3)))
            tail = rng.uniform(4.5, 9.0) if (std_d > 3.5 and rng.random() < 0.25) else 0.0
            actual_d = max(5.0, round(rng.gauss(mean_d, std_d) + tail, 2))
            ata = atd + timedelta(days=actual_d)
            sys_eta = atd + timedelta(days=std_op)
            transshipped = rng.random() < ts_p
            ts_rolled = transshipped and (rng.random() < roll_p)
            dnd_breached = rng.random() < dnd_p
            history.append(
                HistoricalShipment(
                    shipment_ref=f"HIST-{seq:04d}",
                    container_id=_make_iso6346(scac, 700000 + seq),
                    pol_locode=pol,
                    pod_locode=pod,
                    carrier_scac=scac,
                    route_regime=regime,
                    atd_utc=atd,
                    ata_pod_utc=ata,
                    system_eta_utc=sys_eta,
                    actual_transit_days=actual_d,
                    pod_dwell_days=round(max(1.5, rng.gauss(3.4, 1.1)), 1),
                    transshipped=transshipped,
                    ts_rolled=ts_rolled,
                    dnd_breached=dnd_breached,
                    dnd_cost_usd=round(rng.uniform(450, 2800), 2) if dnd_breached else 0.0,
                )
            )
            seq += 1
    return history


def get_synthetic_vessel_telemetry() -> dict[str, VesselPosition]:
    """Return deterministic AIS positions keyed by 7-digit IMO for all 14 synthetic vessels."""
    positions: dict[str, VesselPosition] = {}
    for spec in VESSEL_SPECS:
        imo = _make_imo(spec["imo6"])
        positions[imo] = VesselPosition(
            imo=imo,
            mmsi=f"244{spec['imo6']}",
            vessel_name=spec["name"],
            lat=spec["lat"],
            lon=spec["lon"],
            sog_kn=spec["sog_kn"],
            cog_deg=spec["cog"],
            expected_sog_kn=spec["exp_kn"],
            nav_status="Moored" if spec["sog_kn"] == 0.0 else "Under way using engine",
            telemetry_mode=spec["mode"],
            fix_age_hours=spec["age_h"],
            raw_destination=spec["pod"],
            route_regime=spec["regime"],
            last_updated_utc=REFERENCE_NOW_UTC - timedelta(hours=spec["age_h"]),
        )
    return positions


class SyntheticInputAdapter:
    """Generates a deterministic, clean-room 42-container / 14-vessel / 120-history dataset."""

    def __init__(self, seed: int = 42) -> None:
        self.seed = seed

    def load(self) -> InputDataset:
        """Build the seeded synthetic InputDataset."""
        rng = random.Random(self.seed)
        containers: list[ContainerInput] = []
        vessels: list[VesselInput] = []
        slip_histories: dict[str, list[EtaSlipPoint]] = {}
        ctn_counter = 1

        for v_idx, spec in enumerate(VESSEL_SPECS, start=1):
            imo = _make_imo(spec["imo6"])
            vessels.append(
                VesselInput(
                    imo=imo,
                    mmsi=f"244{spec['imo6']}",
                    vessel_name=spec["name"],
                    carrier_scac=spec["scac"],
                    service_code=f"SVC-{v_idx:02d}",
                    design_speed_kn=spec["design_kn"],
                    teu_capacity=14_500 if spec["regime"] == RouteRegime.CAPE else 11_200,
                    rotation_ports=[spec["pol"], *spec["ts"], spec["pod"]],
                )
            )
            atd = REFERENCE_NOW_UTC - timedelta(days=spec["days_sailed"])
            sys_eta = atd + timedelta(days=spec["sys_days"])
            car_eta = sys_eta + timedelta(days=spec["car_delta"])

            for slot in range(spec["n_ctn"]):
                ref = f"CT-{ctn_counter:04d}"
                cid = _make_iso6346(spec["scac"], 104200 + ctn_counter)
                tag = spec["tag"]
                is_dnd_cliff = tag == "dnd_cliff" and slot == 0
                is_dc_scope = (bool(spec.get("force_dc_scope")) or (ctn_counter % 7 == 0)) and not is_dnd_cliff
                eq_type = "40RF" if is_dnd_cliff else rng.choice(["40HC", "40HC", "40FT", "20FT"])
                crit = (
                    "CRITICAL"
                    if (tag in {"cape_reroute", "silent_slip", "dnd_cliff", "tight_ts"} and slot == 0)
                    else rng.choice(["HIGH", "STANDARD", "STANDARD", "LOW"])
                )
                stage = (
                    LifecycleStage.S6_DISCHARGED_POD
                    if tag == "dnd_cliff"
                    else (LifecycleStage.S4_TRANSSHIPMENT if tag == "tight_ts" else LifecycleStage.S3_IN_TRANSIT)
                )
                pod_arr = REFERENCE_NOW_UTC - timedelta(days=6.2) if tag == "dnd_cliff" else None
                pod_disc = (
                    REFERENCE_NOW_UTC - timedelta(days=5.5 if is_dnd_cliff else (3.5 if slot == 1 else 2.0))
                    if tag == "dnd_cliff"
                    else None
                )
                free_dem = 3 if is_dnd_cliff else (4 if (tag == "dnd_cliff" and slot == 1) else 5)
                free_det = 2 if is_dnd_cliff else 7
                combined_dnd = is_dnd_cliff
                stockout = (
                    (sys_eta + timedelta(days=2 if crit == "CRITICAL" else 7)).date()
                    if crit in {"CRITICAL", "HIGH"}
                    else None
                )
                ms_scope = MilestoneScope.DC_DELIVERY if is_dc_scope else MilestoneScope.VESSEL_POD_BERTH
                dc_offset = float(spec.get("dc_offset", 6.5))
                adjusted_sys_eta = sys_eta + timedelta(days=dc_offset) if is_dc_scope else sys_eta
                dc_code = str(spec.get("dc_code") or f"DC-{spec['pod'][-3:]}") if is_dc_scope else None
                commodity = str(spec.get("commodity", "Knitwear / Cotton Apparel"))

                events = [
                    DCSAEvent(
                        event_id=f"{ref}-DEPA",
                        event_type=EventType.TRANSPORT,
                        event_classifier=EventClassifier.ACT,
                        event_datetime_utc=atd,
                        event_code="DEPA",
                        equipment_reference=cid,
                        shipment_ref=ref,
                        carrier_scac=spec["scac"],
                        vessel_imo=imo,
                        location_locode=spec["pol"],
                        description=f"Departed {spec['pol']} aboard {spec['name']}",
                    )
                ]
                if pod_disc:
                    events.append(
                        DCSAEvent(
                            event_id=f"{ref}-DISC",
                            event_type=EventType.EQUIPMENT,
                            event_classifier=EventClassifier.ACT,
                            event_datetime_utc=pod_disc,
                            event_code="DISC",
                            equipment_reference=cid,
                            shipment_ref=ref,
                            carrier_scac=spec["scac"],
                            vessel_imo=imo,
                            location_locode=spec["pod"],
                            description=f"Discharged at {spec['pod']} terminal yard",
                        )
                    )

                containers.append(
                    ContainerInput(
                        shipment_ref=ref,
                        container_id=cid,
                        carrier_scac=spec["scac"],
                        vessel_imo=imo,
                        vessel_name=spec["name"],
                        voyage_number=f"{v_idx:02d}26E",
                        pol_locode=spec["pol"],
                        pod_locode=spec["pod"],
                        transshipment_ports=list(spec["ts"]),
                        final_dc_code=dc_code,
                        route_regime=spec["regime"],
                        stage=stage,
                        tracking_fidelity=TrackingFidelity.CONTAINER_LIVE,
                        gate_in_utc=atd - timedelta(days=3),
                        etd_utc=atd - timedelta(hours=6),
                        atd_utc=atd,
                        system_eta_utc=adjusted_sys_eta,
                        system_eta_milestone=ms_scope,
                        carrier_eta_utc=car_eta,
                        pod_timezone=spec["tz"],
                        equipment_type=eq_type,
                        criticality_tier=crit,
                        cargo_value_usd=round(
                            rng.uniform(180_000, 340_000) if crit == "CRITICAL" else rng.uniform(55_000, 145_000),
                            2,
                        ),
                        stockout_date=stockout,
                        free_days_demurrage=free_dem,
                        free_days_detention=free_det,
                        free_day_calendar="CALENDAR" if is_dnd_cliff else ("WORKING" if ctn_counter % 5 == 0 else "CALENDAR"),
                        combined_dnd=combined_dnd,
                        pod_arrival_actual_utc=pod_arr,
                        pod_discharge_actual_utc=pod_disc,
                        ts_connection_margin_hours=14.0 if tag == "tight_ts" else None,
                        inland_dray_days=3.0,
                        notes=f"archetype:{tag} | commodity:{commodity}",
                        events=events,
                    )
                )
                exp_diff_hint = 4.6 if tag == "silent_slip" else spec["car_delta"]
                slip_histories[ref] = _build_slip_history(rng, sys_eta, exp_diff_hint, tag)
                ctn_counter += 1

        return InputDataset(
            containers=containers,
            std_lts=build_default_std_lts(),
            historical=_build_historical_shipments(rng),
            vessels=vessels,
            slip_histories=slip_histories,
            source_name=f"synthetic:seed={self.seed}",
        )


__all__ = [
    "REFERENCE_NOW_UTC",
    "SyntheticInputAdapter",
    "build_default_std_lts",
    "get_synthetic_vessel_telemetry",
]
