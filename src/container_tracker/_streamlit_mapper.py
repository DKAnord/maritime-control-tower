"""Streamlit Column-Mapping Wizard reusing `container_tracker.inputs.column_mapper`."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import tempfile
from pathlib import Path
from typing import Any

import streamlit as st

from container_tracker._pipeline_helpers import _csv_safe
from container_tracker.inputs.column_mapper import (
    CANONICAL_FIELDS,
    REQUIRED_KEYS,
    auto_map_headers,
    export_preset_json,
    import_preset_json,
    preview_and_validate,
    read_tabular_bytes,
)

_MAPPED_DIR = Path(tempfile.gettempdir()) / "container_tracker_mapped"
_PLAIN_NUM_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)?$")


def _safe_mapped_cell(val: Any) -> Any:
    if isinstance(val, str) and _PLAIN_NUM_RE.fullmatch(val.strip()):
        return val
    return _csv_safe(val)


def _write_canonical_csv(
    records: list[dict[str, Any]],
    mapping: dict[str, str],
    sig: str,
) -> tuple[Path, str]:
    """Materialize mapped records into a deterministic UTF-8 CSV for pipeline ingestion."""
    cols = [k for k in mapping if mapping[k]]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols)
    writer.writeheader()
    for rec in records:
        writer.writerow({k: _safe_mapped_cell(rec.get(mapping[k], "")) for k in cols})
    raw = buf.getvalue().encode("utf-8")
    digest = hashlib.sha256(sig.encode("utf-8") + raw).hexdigest()[:16]
    _MAPPED_DIR.mkdir(parents=True, exist_ok=True)
    dest = _MAPPED_DIR / f"mapped_{digest}.csv"
    if not dest.exists() or dest.stat().st_size != len(raw):
        dest.write_bytes(raw)
    return dest, digest


def render_column_mapping_wizard(uploaded_file: Any, *, scope: str = "POD_BERTH") -> tuple[Path | None, str | None]:
    """Render interactive column-mapping wizard for arbitrary CSV/TSV/XLSX/Parquet uploads."""
    raw_bytes = uploaded_file.getvalue()
    file_sig = hashlib.sha256(raw_bytes).hexdigest()[:16]
    headers, records, meta = read_tabular_bytes(raw_bytes, uploaded_file.name)
    if not headers or not records:
        st.error(f"Could not extract header + data rows from `{uploaded_file.name}`.")
        return None, None

    state_key = f"ct_map_{file_sig}"
    if state_key not in st.session_state:
        st.session_state[state_key] = auto_map_headers(headers)

    mapping: dict[str, str] = dict(st.session_state[state_key])
    with st.expander("🧭 Plug-and-Play Column-Mapping Wizard (Preview & Presets)", expanded=True):
        st.caption(
            f"`{uploaded_file.name}` · Encoding: `{meta['encoding']}` · Delimiter: `{meta['delimiter']}` · "
            f"**{len(records)}** row(s) detected."
        )
        p_col1, p_col2, p_col3 = st.columns([2, 1, 1])
        with p_col1:
            preset_upload = st.file_uploader(
                "Load JSON mapping preset", type=["json"], key=f"preset_up_{file_sig}"
            )
            if preset_upload is not None:
                p_bytes = preset_upload.getvalue()
                p_sig = hashlib.sha256(p_bytes).hexdigest()[:16]
                if st.session_state.get(f"preset_applied_{file_sig}") != p_sig:
                    try:
                        loaded = import_preset_json(p_bytes.decode("utf-8"), headers=headers)
                        mapping = dict(loaded["mapping"])
                        st.session_state[state_key] = mapping
                        st.session_state[f"preset_applied_{file_sig}"] = p_sig
                        if loaded["missing_headers"]:
                            st.warning("Preset headers absent in file: " + ", ".join(loaded["missing_headers"]))
                        else:
                            st.success(f"Applied preset `{loaded['name']}`.")
                    except Exception as exc:
                        st.error(f"Invalid preset JSON: {exc}")
        with p_col2:
            preset_name = st.text_input("Preset name", value="erp-custom", key=f"preset_nm_{file_sig}")
        with p_col3:
            st.download_button(
                "💾 Export Preset .json",
                data=export_preset_json(mapping, name=preset_name, scope=scope, delimiter=meta.get("delimiter")),
                file_name=f"{preset_name.strip() or 'erp_preset'}.json",
                mime="application/json",
                width="stretch",
                key=f"preset_dl_{file_sig}",
            )

        options = ["(unmapped)", *headers]
        grid_cols = st.columns(3)
        updated: dict[str, str] = {}
        shown_fields = [f for f in CANONICAL_FIELDS if f.required or f.key in mapping or f.category in {"Core", "Clocks", "Metrics"}]
        for idx, spec in enumerate(shown_fields):
            cur = mapping.get(spec.key, "")
            default_idx = options.index(cur) if cur in options else 0
            label = f"{spec.label} *" if spec.required else spec.label
            chosen = grid_cols[idx % 3].selectbox(
                label,
                options=options,
                index=default_idx,
                key=f"mapsel_{file_sig}_{spec.key}",
                help=spec.description,
            )
            if chosen != "(unmapped)":
                updated[spec.key] = chosen
        if updated != st.session_state[state_key]:
            st.session_state[state_key] = updated
            mapping = updated

        report = preview_and_validate(headers, records, mapping, sample_size=5)
        s = report["stats"]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Matched Rows", s["matched_rows"])
        m2.metric("Skipped Invalid Dates", s["skipped_invalid_dates"])
        m3.metric("ISO 6346 Valid", f"{s['valid_iso6346']} / {s['valid_iso6346'] + s['invalid_iso6346']}")
        m4.metric("EU Decimal Cells", s["eu_decimal_hits"])

        if s["missing_required"]:
            req_labels = [k for k in REQUIRED_KEYS if k in s["missing_required"]]
            st.warning("Map required column(s) to continue: " + ", ".join(f"`{k}`" for k in req_labels))
        st.dataframe(report["preview_rows"], width="stretch", hide_index=True)

    if any(not mapping.get(req) for req in REQUIRED_KEYS):
        return None, None
    return _write_canonical_csv(records, mapping, f"{file_sig}|{scope}")
