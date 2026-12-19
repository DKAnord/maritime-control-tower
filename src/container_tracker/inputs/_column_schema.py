"""Canonical schema metadata and fuzzy header synonyms for ERP/forwarder files."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FieldSpec:
    """Canonical field metadata for fuzzy auto-detection and wizard UIs."""

    key: str
    label: str
    required: bool
    category: str
    synonyms: tuple[str, ...]
    description: str


CANONICAL_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec(
        "container_id", "Container ID", False, "Core",
        (
            "containerid", "container", "containerno", "containernumber", "containerhash",
            "cntr", "cntrnr", "cntrno", "cntrid", "unit", "unitno", "unitid",
            "box", "boxno", "equipmentno", "equipmentid", "equipmentreference", "eqid", "isocontainer",
        ),
        "ISO 6346 container number (11 chars, Mod-11 checked).",
    ),
    FieldSpec(
        "shipment_ref", "Shipment / PO Ref", False, "Core",
        (
            "shipmentref", "shipmentid", "shipmentno", "shipment", "ref", "reference",
            "po", "pono", "ponumber", "poref", "order", "orderno", "orderref",
            "bl", "blno", "blnumber", "billoflading", "booking", "bookingref", "bookingno",
        ),
        "PO, B/L, booking, or ERP shipment reference (composite grain key).",
    ),
    FieldSpec(
        "pol_locode", "POL (Load Port)", True, "Core",
        (
            "pollocode", "pol", "loadport", "loadingport", "portofloading",
            "origin", "originport", "fromport", "departureport", "polcode", "origincountryport",
        ),
        "Origin port name or 5-char UN/LOCODE.",
    ),
    FieldSpec(
        "pod_locode", "POD (Discharge Port)", True, "Core",
        (
            "podlocode", "pod", "dest", "destination", "destport", "destinationport",
            "discharge", "dischargeport", "portofdischarge", "toport", "arrivalport", "podcode",
        ),
        "Destination port name or 5-char UN/LOCODE (e.g. DK FRE -> DKFRC).",
    ),
    FieldSpec(
        "system_eta_utc", "System / Planned ETA", True, "Clocks",
        (
            "systemetautc", "systemeta", "erpeta", "plannedeta", "plannedarrival",
            "promisedeta", "targeteta", "tmseta", "eta", "etautc", "dceta", "podeta",
            "expecteddelivery", "scheduledarrival", "estimatedarrival", "etadest",
        ),
        "ERP baseline arrival date (required for 5-Clock pace comparison).",
    ),
    FieldSpec(
        "carrier_eta_utc", "Carrier / Live ETA", False, "Clocks",
        (
            "carrieretautc", "carriereta", "updatedeta", "liveeta", "linereta",
            "revisedeta", "currenteta", "aiseta", "carrierrevisedeta", "forecasteta",
        ),
        "Updated liner / carrier ETA quote.",
    ),
    FieldSpec(
        "carrier_scac", "Carrier / SCAC", False, "Core",
        (
            "carrierscac", "scac", "carrier", "carriercode", "line", "liner",
            "shippingline", "ssl", "forwarder", "steamshipline",
        ),
        "4-char SCAC carrier code (e.g. MAEU, MSCU, HLCU).",
    ),
    FieldSpec(
        "etd_utc", "ETD (Planned Dep)", False, "Clocks",
        ("etdutc", "etd", "departure", "planneddeparture", "estimateddeparture", "estdep", "sailingdate"),
        "Estimated / planned vessel departure date.",
    ),
    FieldSpec(
        "atd_utc", "ATD (Actual Dep)", False, "Clocks",
        ("atdutc", "atd", "actualdeparture", "sailedat", "sailed", "actualdep", "departureactual"),
        "Actual vessel departure timestamp.",
    ),
    FieldSpec(
        "pod_arrival_actual_utc", "ATA (Actual Arrival)", False, "Clocks",
        ("podarrivalactualutc", "ata", "atapod", "atapods", "actualarrival", "vesselarrival"),
        "Actual vessel arrival at POD.",
    ),
    FieldSpec(
        "pod_discharge_actual_utc", "Discharged Actual", False, "Clocks",
        ("poddischargeactualutc", "dischargedat", "poddischarge", "discharged", "actualdischarge"),
        "Container discharge timestamp at POD.",
    ),
    FieldSpec(
        "po_ship_date_utc", "PO Ship Date", False, "Clocks",
        ("poshipdateutc", "poshipdate", "shipdate", "orderdate", "cargoreadydate"),
        "Purchase order ship / cargo-ready date.",
    ),
    FieldSpec(
        "gate_in_utc", "Gate-In Date", False, "Clocks",
        ("gateinutc", "gatein", "gateindate", "cygatein"),
        "Origin terminal gate-in date.",
    ),
    FieldSpec(
        "std_lt_days", "Std LT (Days)", False, "Metrics",
        ("stdltdays", "stdlt", "leadtime", "standardleadtime", "transitdays", "planneddays", "ltdays", "transittime"),
        "Standard lead-time / transit days (used for Std-LT clock).",
    ),
    FieldSpec(
        "quantity", "Quantity / TEU / Colli", False, "Metrics",
        ("quantity", "teu", "teus", "qty", "colli", "units", "pieces", "pcs", "cartons", "packages", "volume"),
        "Cargo quantity, TEU count, or colli (supports EU decimal comma).",
    ),
    FieldSpec(
        "vessel_name", "Vessel Name", False, "Vessel",
        ("vesselname", "vessel", "mothervessel", "shipname", "ship", "vesselid"),
        "Ocean vessel name.",
    ),
    FieldSpec(
        "vessel_imo", "Vessel IMO", False, "Vessel",
        ("vesselimo", "imo", "imonumber", "imono", "shipimo"),
        "7-digit IMO ship number.",
    ),
    FieldSpec(
        "voyage_number", "Voyage #", False, "Vessel",
        ("voyagenumber", "voyage", "voyageno", "voy"),
        "Carrier voyage number.",
    ),
    FieldSpec(
        "equipment_type", "Equipment Size/Type", False, "Details",
        ("equipmenttype", "containertype", "eqtype", "size", "isotype", "cntrsize", "equip"),
        "Container type (e.g. 40HC, 40DC, 20DC, 40RF).",
    ),
    FieldSpec(
        "transshipment_ports", "Transshipment Ports", False, "Details",
        ("transshipmentports", "tsports", "transshipment", "viaports", "hubs"),
        "Comma-separated hub UN/LOCODEs.",
    ),
    FieldSpec(
        "route_regime", "Route Regime", False, "Details",
        ("routeregime", "regime", "routing", "canalregime", "corridor"),
        "SUEZ, CAPE, PANAMA, or DIRECT.",
    ),
    FieldSpec(
        "stage", "Lifecycle Stage", False, "Details",
        ("stage", "lifecyclestage", "status", "shipmentstatus"),
        "Lifecycle stage S0_BOOKED .. S8_DELIVERED.",
    ),
    FieldSpec(
        "system_eta_milestone", "ETA Milestone Scope", False, "Details",
        ("systemetamilestone", "etamilestone", "etascope", "milestone"),
        "VESSEL_POD_BERTH or DC_DELIVERY.",
    ),
    FieldSpec(
        "final_dc_code", "Final DC Code", False, "Details",
        ("finaldccode", "dccode", "dc", "warehouse", "finaldest"),
        "Final warehouse / DC code.",
    ),
    FieldSpec(
        "cargo_value_usd", "Cargo Value (USD)", False, "Metrics",
        ("cargovalueusd", "cargovalue", "valueusd", "shipmentvalue", "value", "fobvalue"),
        "Declared cargo value (EU/US decimal supported).",
    ),
    FieldSpec(
        "stockout_date", "Stockout / Need-By", False, "Details",
        ("stockoutdate", "needbydate", "requireddate", "runoutdate", "mustarriveby"),
        "DC stockout / required delivery date.",
    ),
    FieldSpec(
        "free_days_demurrage", "Free Days (Dem)", False, "Details",
        ("freedaysdemurrage", "demurragefreedays", "freedays", "freetime"),
        "Demurrage free days at POD.",
    ),
    FieldSpec(
        "free_days_detention", "Free Days (Det)", False, "Details",
        ("freedaysdetention", "detentionfreedays", "detentiondays"),
        "Detention free days after gate-out.",
    ),
    FieldSpec(
        "free_day_calendar", "Free-Day Calendar", False, "Details",
        ("freedaycalendar", "calendar", "daytype"),
        "CALENDAR or WORKING.",
    ),
    FieldSpec(
        "inland_dray_days", "Inland Dray (Days)", False, "Details",
        ("inlanddraydays", "draydays", "inlanddays", "drayage"),
        "POD discharge to DC inland days.",
    ),
    FieldSpec(
        "criticality_tier", "Criticality Tier", False, "Details",
        ("criticalitytier", "criticality", "prioritytier", "tier", "priority"),
        "STANDARD, HIGH, or CRITICAL.",
    ),
    FieldSpec(
        "pod_timezone", "POD Timezone", False, "Details",
        ("podtimezone", "timezone", "podtz"),
        "IANA timezone (e.g. Europe/Copenhagen).",
    ),
)

CANONICAL_FIELD_MAP: dict[str, FieldSpec] = {f.key: f for f in CANONICAL_FIELDS}
REQUIRED_KEYS: tuple[str, ...] = tuple(f.key for f in CANONICAL_FIELDS if f.required)
SHORT_GUARD = frozenset({
    "pol", "pod", "eta", "ata", "etd", "atd", "ref", "po", "bl", "dc", "qty", "teu", "box", "imo", "voy", "ssl",
})
