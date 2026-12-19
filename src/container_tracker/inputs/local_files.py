"""CSV, Excel (.xlsx), and Parquet fleet & Std-LT loaders with POD vs. DC scope guard."""

from __future__ import annotations

import csv
import io
import logging
import math
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import openpyxl

from container_tracker.inputs.base import (
    InputDataset,
    known_port_locodes,
    map_columns,
    normalize_imo,
    normalize_iso6346,
    normalize_locode,
    validate_imo,
)
from container_tracker.models.dcsa import TrackingFidelity
from container_tracker.models.domain import (
    ContainerInput,
    LaneStdLT,
    LifecycleStage,
    MilestoneScope,
    RouteRegime,
)

_logger = logging.getLogger(__name__)
_EXCEL_EPOCH = datetime(1899, 12, 30, tzinfo=UTC)
_EXCEL_SERIAL_MIN = 25_569.0  # 1970-01-01
_EXCEL_SERIAL_MAX = 73_050.0  # 2099-12-31
_EU_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(\.\d{3})+,\d+$")
_US_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
_EU_DECIMAL_RE = re.compile(r"^[+-]?\d+,\d+$")
_EXCEL_SERIAL_STR_RE = re.compile(r"^\d{5}(\.\d+)?$")
_DT_FORMATS = (
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
    "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y",
    "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y",
    "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y",
    "%m/%d/%Y %H:%M:%S", "%m/%d/%Y",
)


def _is_nan_or_nat(val: Any) -> bool:
    if type(val).__name__ == "NaTType":
        return True
    try:
        return bool(val != val)
    except Exception:
        return False


def _parse_dt(val: Any) -> datetime | None:
    if val is None or val == "" or isinstance(val, bool) or _is_nan_or_nat(val):
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=UTC) if val.tzinfo is None else val.astimezone(UTC)
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day, tzinfo=UTC)
    if isinstance(val, (int, float)):
        fval = float(val)
        return _EXCEL_EPOCH + timedelta(days=fval) if math.isfinite(fval) and _EXCEL_SERIAL_MIN <= fval <= _EXCEL_SERIAL_MAX else None
    text = str(val).strip()
    if not text or text.lower() in {"nat", "nan", "none", "null"}:
        return None
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError:
        for fmt in _DT_FORMATS:
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
    if _EXCEL_SERIAL_STR_RE.fullmatch(text):
        num = float(text)
        if _EXCEL_SERIAL_MIN <= num <= _EXCEL_SERIAL_MAX:
            return _EXCEL_EPOCH + timedelta(days=num)
    return None


def _parse_date(val: Any) -> date | None:
    dt = _parse_dt(val)
    return dt.date() if dt else None


def _parse_float(val: Any, default: float) -> float:
    if val is None or isinstance(val, bool) or _is_nan_or_nat(val):
        return default
    if isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else default
    text = str(val).strip()
    if not text:
        return default
    cleaned = re.sub(r"[\s$€£]", "", text)
    if _EU_THOUSANDS_RE.fullmatch(cleaned):
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif _US_THOUSANDS_RE.fullmatch(cleaned):
        cleaned = cleaned.replace(",", "")
    elif _EU_DECIMAL_RE.fullmatch(cleaned):
        cleaned = cleaned.replace(",", ".")
    else:
        cleaned = cleaned.replace(",", "")
    try:
        fval = float(cleaned)
    except ValueError:
        return default
    return fval if math.isfinite(fval) else default


def _parse_int(val: Any, default: int) -> int:
    parsed = _parse_float(val, float(default))
    return int(round(parsed)) if math.isfinite(parsed) else default


def _detect_scope_from_headers(raw_headers: list[str], default_scope: MilestoneScope) -> tuple[MilestoneScope, str | None]:
    """Guard against silently mixing ERP DC Delivery ETAs with POD Berth ETAs."""
    lowered = [h.strip().lower() for h in raw_headers]
    has_dc = any("dc eta" in h or "dc_eta" in h or "expected delivery" in h for h in lowered)
    has_pod = any("pod eta" in h or "pod_eta" in h or "berth" in h for h in lowered)
    if has_dc and not has_pod and default_scope == MilestoneScope.VESSEL_POD_BERTH:
        return MilestoneScope.DC_DELIVERY, "POD vs DC Scope Guard: detected DC delivery ETA header; set system_eta_milestone=DC_DELIVERY."
    return default_scope, None


def _sniff_csv_delimiter(sample: str) -> str:
    first_line = next((ln for ln in sample.splitlines() if ln.strip()), "")
    if ";" in first_line and "," not in first_line:
        return ";"
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        return ";" if (";" in first_line and "," not in first_line) else ","


def _extract_xlsx_sheet(ws: Any, max_header_scan: int = 15) -> tuple[int, list[str], list[dict[str, Any]]]:
    """Scan first rows of a worksheet to locate mapped headers; return (match_score, headers, records)."""
    rows_iter = ws.iter_rows(values_only=True)
    buffered = [r for _, r in zip(range(max_header_scan), rows_iter, strict=False)]
    if not buffered:
        return 0, [], []
    best_idx, best_score, best_headers, first_nonempty = -1, 0, [], -1
    for idx, row in enumerate(buffered):
        if not any(cell is not None and str(cell).strip() != "" for cell in row):
            continue
        if first_nonempty < 0:
            first_nonempty = idx
        cand = [str(c).strip() if c is not None else "" for c in row]
        score = len(map_columns(cand))
        if score > best_score:
            best_score, best_idx, best_headers = score, idx, cand
    if best_idx < 0:
        if first_nonempty < 0:
            return 0, [], []
        best_idx = first_nonempty
        best_headers = [str(c).strip() if c is not None else "" for c in buffered[best_idx]]
    records = [
        dict(zip(best_headers, row, strict=False))
        for row in [*buffered[best_idx + 1 :], *rows_iter]
        if any(cell is not None and str(cell).strip() != "" for cell in row)
    ]
    return best_score, best_headers, records


def _read_tabular_rows(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        raw_bytes = path.read_bytes()
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("cp1252")
        if not text.strip():
            return [], []
        delimiter = _sniff_csv_delimiter(text[:4096])
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
        return list(reader.fieldnames or []), list(reader)
    if suffix in {".xlsx", ".xlsm"}:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheets = [wb.active] + [wb[n] for n in wb.sheetnames if wb[n] is not wb.active]
            fallback: tuple[list[str], list[dict[str, Any]]] | None = None
            for ws in sheets:
                score, headers, records = _extract_xlsx_sheet(ws)
                if score > 0:
                    return headers, records
                if fallback is None and headers:
                    fallback = (headers, records)
            return fallback or ([], [])
        finally:
            wb.close()
    if suffix == ".parquet":
        conn = duckdb.connect(":memory:")
        try:
            rel = conn.read_parquet(str(path))
            headers = list(rel.columns)
            return headers, [dict(zip(headers, r, strict=False)) for r in rel.fetchall()]
        finally:
            conn.close()
    raise ValueError(f"Unsupported file format {suffix!r}; expected .csv, .xlsx, or .parquet.")


def _clamp_non_neg(val: float, field_name: str, idx: int, ref: str, warnings: list[str]) -> float:
    if val < 0.0:
        warnings.append(f"Row {idx} ({ref}): negative {field_name}={val} clamped to 0.")
        return 0.0
    return val


def _parse_enum(enum_cls: type[Any], raw: Any, default: Any) -> Any:
    text = str(raw or "").strip().upper()
    if not text:
        return default
    try:
        return enum_cls(text)
    except ValueError:
        return default


def parse_container_records(
    headers: list[str],
    records: list[dict[str, Any]],
    default_milestone: MilestoneScope = MilestoneScope.VESSEL_POD_BERTH,
) -> tuple[list[ContainerInput], list[str]]:
    """Normalize raw dict rows into validated ContainerInput objects with warnings."""
    col_map = map_columns(headers)
    inferred_scope, scope_warn = _detect_scope_from_headers(headers, default_milestone)
    warnings: list[str] = [scope_warn] if scope_warn else []
    containers: list[ContainerInput] = []
    known_ports = known_port_locodes()
    seen_keys: set[tuple[str, str]] = set()

    for idx, raw in enumerate(records, start=1):
        norm = {col_map[k]: v for k, v in raw.items() if k in col_map}
        sys_eta = _parse_dt(norm.get("system_eta_utc"))
        if sys_eta is None:
            warnings.append(f"Row {idx}: skipped (missing or unparseable system_eta_utc).")
            continue

        shipment_ref = str(norm.get("shipment_ref") or f"SHP-{idx:04d}").strip()
        imo = normalize_imo(norm.get("vessel_imo"))
        if imo and not validate_imo(imo):
            warnings.append(f"Row {idx} ({shipment_ref}): vessel_imo {imo!r} failed IMO check digit.")

        raw_cid = str(norm.get("container_id") or "").strip().upper() or None
        if raw_cid:
            canonical_cid = normalize_iso6346(raw_cid)
            if canonical_cid is not None:
                cid: str | None = canonical_cid
                fidelity = TrackingFidelity.CONTAINER_LIVE
            else:
                warnings.append(
                    f"Row {idx} ({shipment_ref}): container_id {raw_cid!r} failed ISO 6346 check; downgrading tracking_fidelity."
                )
                cid = raw_cid
                fidelity = TrackingFidelity.VESSEL_PROXY if imo else TrackingFidelity.SCHEDULE_ONLY
        else:
            cid, fidelity = None, TrackingFidelity.VESSEL_PROXY

        dup_key = (shipment_ref, cid or "")
        if dup_key in seen_keys:
            warnings.append(f"Row {idx} ({shipment_ref}): duplicate (shipment_ref, container_id) {dup_key!r}.")
        else:
            seen_keys.add(dup_key)

        raw_pol, raw_pod = str(norm.get("pol_locode") or "CNSHA"), str(norm.get("pod_locode") or "NLRTM")
        pol, pod = normalize_locode(raw_pol), normalize_locode(raw_pod)
        for label, loc, orig in (("pol_locode", pol, raw_pol), ("pod_locode", pod, raw_pod)):
            if loc and loc not in known_ports:
                warnings.append(f"Row {idx} ({shipment_ref}): unknown {label} {loc!r} (from {orig!r}).")

        raw_ts = str(norm.get("transshipment_ports") or "").strip()
        ts_ports = [normalize_locode(p) for p in raw_ts.split(",") if p.strip()] if raw_ts else []
        for ts_loc in ts_ports:
            if ts_loc and ts_loc not in known_ports:
                warnings.append(f"Row {idx} ({shipment_ref}): unknown transshipment port {ts_loc!r}.")

        raw_ms = str(norm.get("system_eta_milestone") or "").strip().upper()
        milestone = _parse_enum(
            MilestoneScope,
            raw_ms,
            MilestoneScope.DC_DELIVERY if "DC" in raw_ms else inferred_scope,
        )
        regime = _parse_enum(RouteRegime, norm.get("route_regime"), RouteRegime.DIRECT)
        stage = _parse_enum(LifecycleStage, norm.get("stage"), LifecycleStage.S3_IN_TRANSIT)
        cal_mode = "WORKING" if str(norm.get("free_day_calendar") or "").strip().upper() == "WORKING" else "CALENDAR"

        cargo_val = _clamp_non_neg(_parse_float(norm.get("cargo_value_usd"), 85_000.0), "cargo_value_usd", idx, shipment_ref, warnings)
        free_dem = int(_clamp_non_neg(_parse_int(norm.get("free_days_demurrage"), 5), "free_days_demurrage", idx, shipment_ref, warnings))
        free_det = int(_clamp_non_neg(_parse_int(norm.get("free_days_detention"), 7), "free_days_detention", idx, shipment_ref, warnings))
        dray_days = _clamp_non_neg(_parse_float(norm.get("inland_dray_days"), 3.0), "inland_dray_days", idx, shipment_ref, warnings)

        containers.append(
            ContainerInput(
                shipment_ref=shipment_ref, container_id=cid,
                carrier_scac=str(norm.get("carrier_scac") or "MAEU").strip().upper()[:4],
                vessel_imo=imo,
                vessel_name=str(norm.get("vessel_name") or "").strip() or None,
                voyage_number=str(norm.get("voyage_number") or "").strip() or None,
                pol_locode=pol, pod_locode=pod, transshipment_ports=ts_ports,
                final_dc_code=str(norm.get("final_dc_code") or "").strip() or None,
                route_regime=regime, stage=stage, tracking_fidelity=fidelity,
                po_ship_date_utc=_parse_dt(norm.get("po_ship_date_utc")),
                gate_in_utc=_parse_dt(norm.get("gate_in_utc")),
                etd_utc=_parse_dt(norm.get("etd_utc")), atd_utc=_parse_dt(norm.get("atd_utc")),
                system_eta_utc=sys_eta, system_eta_milestone=milestone,
                carrier_eta_utc=_parse_dt(norm.get("carrier_eta_utc")),
                pod_timezone=str(norm.get("pod_timezone") or "UTC").strip(),
                equipment_type=str(norm.get("equipment_type") or "40HC").strip().upper(),
                criticality_tier=str(norm.get("criticality_tier") or "STANDARD").strip().upper(),
                cargo_value_usd=cargo_val, stockout_date=_parse_date(norm.get("stockout_date")),
                free_days_demurrage=free_dem, free_days_detention=free_det, free_day_calendar=cal_mode,
                pod_arrival_actual_utc=_parse_dt(norm.get("pod_arrival_actual_utc")),
                pod_discharge_actual_utc=_parse_dt(norm.get("pod_discharge_actual_utc")),
                inland_dray_days=dray_days,
            )
        )
    return containers, warnings


def _first_present(low: dict[str, Any], *keys: str) -> Any:
    return next((low[k] for k in keys if low.get(k) is not None and str(low[k]).strip() != ""), None)


def load_std_lt_file(path: Path, warnings: list[str] | None = None) -> list[LaneStdLT]:
    """Load LaneStdLT records from CSV, Excel, or Parquet, skipping invalid rows."""
    _, records = _read_tabular_rows(path)
    out: list[LaneStdLT] = []
    for idx, raw in enumerate(records, start=1):
        low = {k.strip().lower(): v for k, v in raw.items() if k is not None}
        pol = normalize_locode(str(low.get("pol_locode") or low.get("pol") or ""))
        pod = normalize_locode(str(low.get("pod_locode") or low.get("pod") or ""))
        op_days = _parse_float(_first_present(low, "std_lt_op_days", "op_days"), 28.0)
        if op_days <= 0.0:
            msg = f"Std-LT row {idx} ({pol}->{pod}): skipped (std_lt_op_days={op_days}; must be > 0)."
            _logger.warning(msg)
            if warnings is not None:
                warnings.append(msg)
            continue
        row_warns: list[str] = []
        buf_days = _clamp_non_neg(_parse_float(_first_present(low, "std_lt_buf_days", "buf_days"), 4.0), "std_lt_buf_days", idx, f"{pol}->{pod}", row_warns)
        dwell_days = _clamp_non_neg(_parse_float(low.get("pod_dwell_days"), 3.5), "pod_dwell_days", idx, f"{pol}->{pod}", row_warns)
        dray_days = _clamp_non_neg(_parse_float(low.get("inland_dray_days"), 3.0), "inland_dray_days", idx, f"{pol}->{pod}", row_warns)
        for msg in row_warns:
            _logger.warning(msg)
            if warnings is not None:
                warnings.append(msg)
        out.append(
            LaneStdLT(
                pol_locode=pol,
                pod_locode=pod,
                carrier_scac=str(low.get("carrier_scac") or low.get("scac") or "MAEU").strip().upper()[:4],
                route_regime=_parse_enum(RouteRegime, low.get("route_regime"), RouteRegime.DIRECT),
                std_lt_op_days=op_days, std_lt_buf_days=buf_days,
                pod_dwell_days=dwell_days, inland_dray_days=dray_days,
                effective_from=_parse_date(low.get("effective_from")),
                notes=str(low.get("notes") or "").strip(),
            )
        )
    return out


class FileInputAdapter:
    """Loads fleet container inputs from local CSV, Excel (.xlsx), or Parquet files."""

    def __init__(
        self, input_path: str | Path, std_lt_path: str | Path | None = None,
        default_milestone: MilestoneScope = MilestoneScope.VESSEL_POD_BERTH,
    ) -> None:
        self.input_path = Path(input_path)
        self.std_lt_path = Path(std_lt_path) if std_lt_path else None
        self.default_milestone = default_milestone

    def load(self) -> InputDataset:
        """Read input file(s) and return a normalized InputDataset."""
        headers, records = _read_tabular_rows(self.input_path)
        containers, warnings = parse_container_records(headers, records, default_milestone=self.default_milestone)
        std_lts = load_std_lt_file(self.std_lt_path, warnings=warnings) if self.std_lt_path else []
        return InputDataset(
            containers=containers, std_lts=std_lts, source_name=f"file:{self.input_path.name}", warnings=warnings
        )
