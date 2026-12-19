"""Fuzzy ERP/forwarder column-mapping wizard core (shared by HTML & Streamlit)."""

from __future__ import annotations

import csv
import difflib
import io
import json
import math
import re
import tempfile
from pathlib import Path
from typing import Any

import duckdb
import openpyxl

from container_tracker.inputs._column_schema import (
    CANONICAL_FIELD_MAP,
    CANONICAL_FIELDS,
    REQUIRED_KEYS,
    SHORT_GUARD,
    FieldSpec,
)
from container_tracker.inputs.base import (
    normalize_imo,
    normalize_iso6346,
    normalize_locode,
)
from container_tracker.inputs.local_files import (
    _extract_xlsx_sheet,
    _parse_dt,
    _parse_float,
    parse_container_records,
)
from container_tracker.models.domain import ContainerInput, MilestoneScope

_EU_DEC_RE = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})*,\d+$|^[+-]?\d+,\d+$")
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")

__all__ = [
    "CANONICAL_FIELDS",
    "CANONICAL_FIELD_MAP",
    "REQUIRED_KEYS",
    "FieldSpec",
    "auto_map_headers",
    "read_tabular_bytes",
    "preview_and_validate",
    "apply_mapping_to_records",
    "export_preset_json",
    "import_preset_json",
]


def _norm_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(header or "").strip().lower().replace("#", "no"))


def _header_tokens(header: str) -> list[str]:
    return [tok for tok in _TOKEN_SPLIT_RE.split(str(header or "").strip().lower()) if tok]


def _score_header(raw: str, spec: FieldSpec) -> float:
    nh = _norm_header(raw)
    if not nh:
        return 0.0
    if nh == _norm_header(spec.key) or nh in spec.synonyms:
        return 1.0
    tokens = set(_header_tokens(raw))
    if spec.key == "vessel_name" and "shipment" in nh:
        return 0.0
    if spec.key == "system_eta_utc" and any(k in nh for k in ("carrier", "live", "ais", "liner", "revised", "updated")):
        return 0.0
    best = 0.0
    for syn in spec.synonyms:
        if syn in SHORT_GUARD:
            if syn in tokens:
                best = max(best, 0.88)
            continue
        if len(syn) >= 4 and syn in nh:
            best = max(best, min(0.92, 0.78 + 0.14 * (len(syn) / max(len(nh), 1))))
        elif len(syn) >= 5 and len(nh) >= 4:
            seq = difflib.SequenceMatcher(None, nh, syn).ratio()
            if seq >= 0.82:
                best = max(best, seq * 0.9)
    return best


def auto_map_headers(headers: list[str]) -> dict[str, str]:
    """Return optimal 1-to-1 `{canonical_field: raw_header}` mapping via fuzzy synonyms."""
    candidates: list[tuple[float, int, int, str, str]] = []
    for f_idx, spec in enumerate(CANONICAL_FIELDS):
        for h_idx, raw in enumerate(headers):
            score = _score_header(raw, spec)
            if score >= 0.78:
                candidates.append((score, -f_idx, -h_idx, spec.key, raw))
    candidates.sort(reverse=True)
    mapping: dict[str, str] = {}
    used_headers: set[str] = set()
    for _, _, _, key, raw in candidates:
        if key not in mapping and raw not in used_headers:
            mapping[key] = raw
            used_headers.add(raw)
    return mapping


def _sniff_delimiter(text: str) -> str:
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    counts = {d: first.count(d) for d in (";", "\t", "|", ",")}
    best_delim, best_count = max(counts.items(), key=lambda kv: (kv[1], kv[0] == ";"))
    if best_count > 0:
        return best_delim
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def read_tabular_bytes(raw_bytes: bytes, filename: str) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    """Decode CSV/TSV/TXT (UTF-8-BOM -> cp1252), XLSX/XLSM, or Parquet bytes with metadata."""
    suffix = Path(filename).suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        encoding_used = "utf-8-sig"
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("cp1252", errors="replace")
            encoding_used = "cp1252"
        if not text.strip():
            return [], [], {"encoding": encoding_used, "delimiter": ",", "row_count": 0, "format": suffix.lstrip(".")}
        delimiter = "\t" if suffix == ".tsv" and "\t" in text.splitlines()[0] else _sniff_delimiter(text)
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
        headers = [h for h in (reader.fieldnames or []) if h is not None]
        records = [r for r in reader if any(str(v or "").strip() for v in r.values())]
        return headers, records, {"encoding": encoding_used, "delimiter": delimiter, "row_count": len(records), "format": suffix.lstrip(".")}
    if suffix in {".xlsx", ".xlsm"}:
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        try:
            sheets = [wb.active] + [wb[n] for n in wb.sheetnames if wb[n] is not wb.active]
            fallback: tuple[list[str], list[dict[str, Any]]] = ([], [])
            for ws in sheets:
                score, headers, records = _extract_xlsx_sheet(ws)
                if score > 0:
                    return headers, records, {"encoding": "xlsx", "delimiter": "xlsx", "row_count": len(records), "format": "xlsx"}
                if not fallback[0] and headers:
                    fallback = (headers, records)
            return fallback[0], fallback[1], {"encoding": "xlsx", "delimiter": "xlsx", "row_count": len(fallback[1]), "format": "xlsx"}
        finally:
            wb.close()
    if suffix == ".parquet":
        with tempfile.NamedTemporaryFile(suffix=".parquet") as tmp:
            tmp.write(raw_bytes)
            tmp.flush()
            conn = duckdb.connect(":memory:")
            try:
                rel = conn.read_parquet(tmp.name)
                headers = list(rel.columns)
                records = [dict(zip(headers, row, strict=False)) for row in rel.fetchall()]
                return headers, records, {"encoding": "parquet", "delimiter": "parquet", "row_count": len(records), "format": "parquet"}
            finally:
                conn.close()
    raise ValueError(f"Unsupported format {suffix!r}; expected .csv, .tsv, .txt, .xlsx, or .parquet.")


def _count_eu_decimals(records: list[dict[str, Any]], cols: list[str]) -> int:
    return sum(
        1 for rec in records for col in cols
        if isinstance(rec.get(col), str) and _EU_DEC_RE.fullmatch(rec[col].strip().replace(" ", ""))
    )


def preview_and_validate(
    headers: list[str],
    records: list[dict[str, Any]],
    mapping: dict[str, str],
    *,
    sample_size: int = 5,
) -> dict[str, Any]:
    """Return 5-row normalized preview plus validation counters for the wizard UI."""
    eta_col, cid_col = mapping.get("system_eta_utc"), mapping.get("container_id")
    pol_col, pod_col = mapping.get("pol_locode"), mapping.get("pod_locode")
    scac_col, ref_col = mapping.get("carrier_scac"), mapping.get("shipment_ref")
    lt_col, qty_col, val_col = mapping.get("std_lt_days"), mapping.get("quantity"), mapping.get("cargo_value_usd")

    skipped_dates = valid_iso = invalid_iso = 0
    preview_rows: list[dict[str, Any]] = []
    for idx, rec in enumerate(records, start=1):
        eta_dt = _parse_dt(rec.get(eta_col)) if eta_col else None
        if eta_dt is None:
            skipped_dates += 1
        raw_cid = str(rec.get(cid_col) or "").strip() if cid_col else ""
        iso_ok = bool(raw_cid and normalize_iso6346(raw_cid) is not None)
        if raw_cid:
            valid_iso += int(iso_ok)
            invalid_iso += int(not iso_ok)
        if len(preview_rows) < sample_size:
            raw_lt = _parse_float(rec.get(lt_col), math.nan) if lt_col else math.nan
            raw_qty = _parse_float(rec.get(qty_col), math.nan) if qty_col else math.nan
            preview_rows.append({
                "row": idx,
                "shipment_ref": str(rec.get(ref_col) or f"SHP-{idx:04d}").strip() if ref_col else f"SHP-{idx:04d}",
                "container_id": raw_cid or "(vessel-only)",
                "iso_valid": ("OK" if iso_ok else "WARN") if raw_cid else "—",
                "pol_locode": normalize_locode(str(rec.get(pol_col) or "")) if pol_col else "",
                "pod_locode": normalize_locode(str(rec.get(pod_col) or "")) if pod_col else "",
                "carrier_scac": str(rec.get(scac_col) or "MAEU").strip().upper()[:4] if scac_col else "MAEU",
                "system_eta_utc": eta_dt.date().isoformat() if eta_dt else "INVALID",
                "std_lt_days": round(raw_lt, 1) if math.isfinite(raw_lt) else None,
                "quantity": round(raw_qty, 2) if math.isfinite(raw_qty) else None,
            })

    mapped_headers = set(mapping.values())
    numeric_cols = [c for c in dict.fromkeys((lt_col, qty_col, val_col, mapping.get("inland_dray_days"))) if c]
    return {
        "preview_rows": preview_rows,
        "stats": {
            "total_rows": len(records),
            "matched_rows": max(0, len(records) - skipped_dates),
            "skipped_invalid_dates": skipped_dates,
            "valid_iso6346": valid_iso,
            "invalid_iso6346": invalid_iso,
            "eu_decimal_hits": _count_eu_decimals(records, numeric_cols),
            "mapped_fields": len(mapping),
            "unmapped_headers": [h for h in headers if h not in mapped_headers],
            "missing_required": [k for k in REQUIRED_KEYS if not mapping.get(k)],
        },
    }


def apply_mapping_to_records(
    headers: list[str],
    records: list[dict[str, Any]],
    mapping: dict[str, str],
    *,
    default_milestone: MilestoneScope = MilestoneScope.VESSEL_POD_BERTH,
) -> tuple[list[ContainerInput], list[str]]:
    """Remap raw dict records through user-approved `{canonical: raw}` mapping and parse."""
    clean_map = {k: v for k, v in mapping.items() if k in CANONICAL_FIELD_MAP and v in headers}
    remapped = [{k: rec.get(src_col) for k, src_col in clean_map.items()} for rec in records]
    containers, warnings = parse_container_records(list(clean_map), remapped, default_milestone=default_milestone)
    if clean_map.get("vessel_imo"):
        bad_imo = sum(1 for r in records if r.get(clean_map["vessel_imo"]) and not normalize_imo(str(r.get(clean_map["vessel_imo"]))))
        if bad_imo:
            warnings.append(f"{bad_imo} row(s) had unparseable vessel_imo values.")
    return containers, warnings


def export_preset_json(
    mapping: dict[str, str],
    *,
    name: str = "custom-erp-preset",
    scope: str = "POD_BERTH",
    delimiter: str | None = None,
) -> str:
    """Serialize a column-mapping preset to strict RFC-8259 JSON."""
    payload = {
        "schema_version": 1,
        "name": str(name).strip() or "custom-erp-preset",
        "scope": "DC_DELIVERY" if str(scope).upper() == "DC_DELIVERY" else "POD_BERTH",
        "delimiter": delimiter,
        "mapping": {k: str(v) for k, v in sorted(mapping.items()) if k in CANONICAL_FIELD_MAP and v},
    }
    return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)


def import_preset_json(raw_json: str, headers: list[str] | None = None) -> dict[str, Any]:
    """Validate and deserialize a JSON mapping preset, optionally matching against live headers."""
    data = json.loads(raw_json)
    if not isinstance(data, dict) or not isinstance(data.get("mapping"), dict):
        raise ValueError("Preset JSON must be an object containing a 'mapping' dict.")
    mapping: dict[str, str] = {}
    missing_cols: list[str] = []
    header_set = set(headers) if headers is not None else None
    for k, v in data["mapping"].items():
        if k not in CANONICAL_FIELD_MAP or not isinstance(v, str) or not v.strip():
            continue
        if header_set is not None and v not in header_set:
            missing_cols.append(f"{k} -> {v}")
            continue
        mapping[k] = v
    return {
        "name": str(data.get("name") or "imported-preset"),
        "scope": "DC_DELIVERY" if str(data.get("scope") or "").upper() == "DC_DELIVERY" else "POD_BERTH",
        "delimiter": data.get("delimiter"),
        "mapping": mapping,
        "missing_headers": missing_cols,
    }
