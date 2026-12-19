"""Shared input contracts, ISO 6346 & IMO validators, UN/LOCODE normalizer, and column mapper."""

from __future__ import annotations

import functools
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from container_tracker.models.domain import (
    ContainerInput,
    EtaSlipPoint,
    HistoricalShipment,
    LaneStdLT,
    VesselInput,
)

# ISO 6346 letter-to-value lookup (powers of 11 skipped: 11, 22, 33)
_ISO6346_ALPHA: dict[str, int] = {}
_val = 10
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    if _val % 11 == 0:
        _val += 1
    _ISO6346_ALPHA[_ch] = _val
    _val += 1


def compute_iso6346_check_digit(prefix10: str) -> int:
    """Compute the ISO 6346 Mod-11 check digit for a 10-char container prefix (4 letters + 6 digits)."""
    clean = re.sub(r"[^A-Z0-9]", "", prefix10.upper())
    if len(clean) != 10 or not clean[:4].isalpha() or not clean[4:].isdigit():
        raise ValueError(f"Expected 4 letters + 6 digits for ISO 6346 prefix, got {prefix10!r}")
    total = 0
    for idx, ch in enumerate(clean):
        num = _ISO6346_ALPHA[ch] if ch.isalpha() else int(ch)
        total += num * (1 << idx)
    return (total % 11) % 10


def validate_iso6346(container_id: str | None) -> bool:
    """Validate an 11-character ISO 6346 ocean container number via Mod-11 check digit."""
    if not container_id:
        return False
    clean = re.sub(r"[^A-Z0-9]", "", container_id.upper())
    if len(clean) != 11 or not clean[:4].isalpha() or not clean[4:].isdigit():
        return False
    return compute_iso6346_check_digit(clean[:10]) == int(clean[10])


def normalize_iso6346(container_id: str | None) -> str | None:
    """Return canonical stripped 11-char ISO 6346 container ID when valid, else None."""
    if not container_id:
        return None
    clean = re.sub(r"[^A-Z0-9]", "", str(container_id).upper())
    return clean if validate_iso6346(clean) else None


def compute_imo_check_digit(digits6: str) -> int:
    """Compute the 7th IMO vessel check digit from the first 6 digits."""
    clean = re.sub(r"[^0-9]", "", digits6)
    if len(clean) != 6:
        raise ValueError(f"Expected 6 digits for IMO prefix, got {digits6!r}")
    weighted = sum(int(d) * (7 - i) for i, d in enumerate(clean))
    return weighted % 10


def validate_imo(imo: str | None) -> bool:
    """Validate a 7-digit IMO ship identification number (optional leading 'IMO' stripped)."""
    if not imo:
        return False
    clean = re.sub(r"[^0-9]", "", imo)
    if len(clean) != 7:
        return False
    return compute_imo_check_digit(clean[:6]) == int(clean[6])


def normalize_imo(imo: str | None) -> str | None:
    """Return canonical 7-digit IMO string or None when blank."""
    if not imo:
        return None
    clean = re.sub(r"[^0-9]", "", str(imo))
    return clean if clean else None


_LOCODE_ALIASES: dict[str, str] = {
    "SHANGHAI": "CNSHA",
    "SHA": "CNSHA",
    "NINGBO": "CNNGB",
    "NGB": "CNNGB",
    "YANTIAN": "CNYTN",
    "YTN": "CNYTN",
    "SHENZHEN": "CNSZX",
    "QINGDAO": "CNTAO",
    "XIAMEN": "CNXMN",
    "XMN": "CNXMN",
    "HONG KONG": "HKHKG",
    "HONGKONG": "HKHKG",
    "SINGAPORE": "SGSIN",
    "SIN": "SGSIN",
    "PORT KLANG": "MYPKG",
    "TANJUNG PELEPAS": "MYTPP",
    "PTP": "MYTPP",
    "TPP": "MYTPP",
    "HO CHI MINH": "VNSGN",
    "HOCHIMINH": "VNSGN",
    "CAT LAI": "VNSGN",
    "CATLAI": "VNSGN",
    "SAIGON": "VNSGN",
    "SGN": "VNSGN",
    "HAIPHONG": "VNHPH",
    "HAI PHONG": "VNHPH",
    "HPH": "VNHPH",
    "SIHANOUKVILLE": "KHKOS",
    "KOS": "KHKOS",
    "BUSAN": "KRPUS",
    "PUSAN": "KRPUS",
    "TOKYO": "JPTYO",
    "YOKOHAMA": "JPYOK",
    "KAOHSIUNG": "TWKHH",
    "KARACHI": "PKKHI",
    "KHI": "PKKHI",
    "PORT QASIM": "PKBQM",
    "QASIM": "PKBQM",
    "BQM": "PKBQM",
    "CHITTAGONG": "BDCGP",
    "CHATTOGRAM": "BDCGP",
    "CGP": "BDCGP",
    "MONGLA": "BDMGL",
    "MGL": "BDMGL",
    "COLOMBO": "LKCMB",
    "CMB": "LKCMB",
    "NHAVA SHEVA": "INNSA",
    "JNPT": "INNSA",
    "MUMBAI": "INNSA",
    "NSA": "INNSA",
    "MUNDRA": "INMUN",
    "MUN": "INMUN",
    "CHENNAI": "INMAA",
    "MADRAS": "INMAA",
    "MAA": "INMAA",
    "TUTICORIN": "INTUT",
    "THOOTHUKUDI": "INTUT",
    "TUT": "INTUT",
    "JEBEL ALI": "AEJEA",
    "SALALAH": "OMSLL",
    "SUEZ": "EGSUZ",
    "IZMIR": "TRIZM",
    "ALIAGA": "TRIZM",
    "IZM": "TRIZM",
    "ISTANBUL": "TRAMB",
    "AMBARLI": "TRAMB",
    "AMB": "TRAMB",
    "TANGER MED": "MAPTM",
    "TANGIER": "MAPTM",
    "ALGECIRAS": "ESALG",
    "ROTTERDAM": "NLRTM",
    "RTM": "NLRTM",
    "ANTWERP": "BEANR",
    "ANR": "BEANR",
    "HAMBURG": "DEHAM",
    "HAM": "DEHAM",
    "BREMERHAVEN": "DEBRV",
    "BRV": "DEBRV",
    "AARHUS": "DKAAR",
    "ÅRHUS": "DKAAR",
    "ARHUS": "DKAAR",
    "AAR": "DKAAR",
    "COPENHAGEN": "DKCPH",
    "KØBENHAVN": "DKCPH",
    "KOBENHAVN": "DKCPH",
    "KOEBENHAVN": "DKCPH",
    "CPH": "DKCPH",
    "FREDERICIA": "DKFRC",
    "PORT OF FREDERICIA": "DKFRC",
    "ADP FREDERICIA": "DKFRC",
    "DKFRC": "DKFRC",
    "DKFRE": "DKFRC",
    "DK FRE": "DKFRC",
    "FRE": "DKFRC",
    "FRC": "DKFRC",
    "GOTHENBURG": "SEGOT",
    "GOTEBORG": "SEGOT",
    "GÖTEBORG": "SEGOT",
    "GOT": "SEGOT",
    "FELIXSTOWE": "GBFXT",
    "LE HAVRE": "FRLEH",
    "LOS ANGELES": "USLAX",
    "LA": "USLAX",
    "LAX": "USLAX",
    "LONG BEACH": "USLGB",
    "LGB": "USLGB",
    "SAVANNAH": "USSAV",
    "SAV": "USSAV",
    "NEW YORK": "USNYC",
    "NEWARK": "USNYC",
    "NY/NJ": "USNYC",
    "NYC": "USNYC",
    "HOUSTON": "USHOU",
    "SEATTLE": "USSEA",
    "VANCOUVER": "CAVAN",
    "BALBOA": "PABLB",
    "MANZANILLO PANAMA": "PAMIT",
    "CAPE TOWN": "ZACPT",
    "DURBAN": "ZADUR",
    "SYDNEY": "AUSYD",
    "SANTOS": "BRSSZ",
}

PORT_ALIASES: dict[str, str] = _LOCODE_ALIASES

logger = logging.getLogger(__name__)
_ASSETS_PORTS_PATH = Path(__file__).resolve().parents[3] / "assets" / "ports_unlocode_core.json"


@functools.lru_cache(maxsize=1)
def known_port_locodes() -> frozenset[str]:
    """Return the canonical UN/LOCODE set from `assets/ports_unlocode_core.json`."""
    codes: set[str] = set(_LOCODE_ALIASES.values())
    if _ASSETS_PORTS_PATH.exists():
        try:
            catalog = json.loads(_ASSETS_PORTS_PATH.read_text(encoding="utf-8"))
            for port in catalog.get("ports", []):
                loc = str(port.get("locode") or "").strip().upper()
                if loc:
                    codes.add(loc)
        except Exception as exc:
            logger.warning("Could not load port catalog %s: %s", _ASSETS_PORTS_PATH, exc)
    return frozenset(codes)


def normalize_locode(raw: str | None) -> str:
    """Normalize port names or short codes into canonical 5-char UN/LOCODEs."""
    if not raw:
        return ""
    cleaned = re.sub(r"[\s\-_]+", " ", str(raw).strip().upper())
    compact = cleaned.replace(" ", "")
    if cleaned in _LOCODE_ALIASES:
        return _LOCODE_ALIASES[cleaned]
    if compact in _LOCODE_ALIASES:
        return _LOCODE_ALIASES[compact]
    if len(compact) == 5 and compact.isalpha():
        return compact
    return compact[:5]


_COLUMN_SYNONYMS: dict[str, set[str]] = {
    "shipment_ref": {
        "shipmentref", "shipmentid", "shipmentno", "blnumber", "blno",
        "billoflading", "bookingref", "bookingno", "poref", "orderref",
    },
    "container_id": {
        "containerid", "containerno", "containernumber", "cntrno",
        "cntrid", "equipmentno", "equipmentid", "equipmentreference", "unitno",
    },
    "carrier_scac": {"carrierscac", "scac", "carrier", "carriercode", "liner", "shippingline"},
    "vessel_imo": {"vesselimo", "imo", "imonumber", "imono", "shipimo"},
    "vessel_name": {"vesselname", "vessel", "shipname", "mothervessel"},
    "voyage_number": {"voyagenumber", "voyage", "voyageno", "voy"},
    "pol_locode": {"pollocode", "pol", "originport", "loadport", "portofloading", "origin"},
    "pod_locode": {"podlocode", "pod", "destport", "destinationport", "portofdischarge", "dest"},
    "transshipment_ports": {"transshipmentports", "tsports", "transshipment", "viaports"},
    "final_dc_code": {"finaldccode", "dccode", "dc", "warehouse", "finaldest"},
    "route_regime": {"routeregime", "regime", "routing", "canalregime"},
    "stage": {"stage", "lifecyclestage", "status"},
    "atd_utc": {"atdutc", "atd", "actualdeparture", "sailedat", "departureactual"},
    "etd_utc": {"etdutc", "etd", "estimateddeparture", "planneddeparture"},
    "gate_in_utc": {"gateinutc", "gatein", "gateindate"},
    "po_ship_date_utc": {"poshipdateutc", "poshipdate", "shipdate"},
    "system_eta_utc": {
        "systemetautc", "systemeta", "erpeta", "plannedeta", "tmseta",
        "eta", "dceta", "podeta", "expecteddelivery",
    },
    "system_eta_milestone": {"systemetamilestone", "etamilestone", "etascope", "milestone"},
    "carrier_eta_utc": {"carrieretautc", "carriereta", "liveeta", "linereta"},
    "pod_timezone": {"podtimezone", "timezone", "podtz"},
    "equipment_type": {"equipmenttype", "containertype", "eqtype", "size", "isotype"},
    "criticality_tier": {"criticalitytier", "criticality", "prioritytier", "tier"},
    "cargo_value_usd": {"cargovalueusd", "cargovalue", "valueusd", "shipmentvalue"},
    "stockout_date": {"stockoutdate", "needbydate", "requireddate", "runoutdate"},
    "free_days_demurrage": {"freedaysdemurrage", "demurragefreedays", "freedays"},
    "free_days_detention": {"freedaysdetention", "detentionfreedays"},
    "free_day_calendar": {"freedaycalendar", "calendar", "daytype"},
    "inland_dray_days": {"inlanddraydays", "draydays", "inlanddays"},
    "pod_arrival_actual_utc": {"podarrivalactualutc", "ata", "atapods", "actualarrival"},
    "pod_discharge_actual_utc": {"poddischargeactualutc", "dischargedat", "poddischarge"},
}


def _norm_key(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", header.strip().lower())


def map_columns(headers: list[str]) -> dict[str, str]:
    """Map raw CSV/Excel column headers to canonical ContainerInput field names."""
    mapping: dict[str, str] = {}
    for raw in headers:
        key = _norm_key(raw)
        if key in _COLUMN_SYNONYMS:
            mapping[raw] = key
            continue
        for canonical, aliases in _COLUMN_SYNONYMS.items():
            if key == _norm_key(canonical) or key in aliases:
                mapping[raw] = canonical
                break
    return mapping


@dataclass
class InputDataset:
    """Unified container fleet, Std-LT baselines, and historical data returned by input loaders."""

    containers: list[ContainerInput] = field(default_factory=list)
    std_lts: list[LaneStdLT] = field(default_factory=list)
    historical: list[HistoricalShipment] = field(default_factory=list)
    vessels: list[VesselInput] = field(default_factory=list)
    slip_histories: dict[str, list[EtaSlipPoint]] = field(default_factory=dict)
    source_name: str = "unknown"
    warnings: list[str] = field(default_factory=list)


class FleetInputAdapter(Protocol):
    """Protocol implemented by Synthetic, File, and Snowflake input loaders."""

    def load(self) -> InputDataset:
        """Load fleet containers, lane Std-LT baselines, and optional history."""
        ...
