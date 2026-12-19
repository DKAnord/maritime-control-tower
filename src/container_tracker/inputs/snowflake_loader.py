"""Optional Snowflake input loader with externalbrowser SSO, RSA key-pair, Snowpark, & Parquet cache."""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from container_tracker.config import AppSettings, get_settings
from container_tracker.inputs.base import InputDataset, normalize_locode
from container_tracker.inputs.local_files import (
    FileInputAdapter,
    _is_nan_or_nat,
    _parse_date,
    load_std_lt_file,
    parse_container_records,
)
from container_tracker.models.domain import LaneStdLT, MilestoneScope, RouteRegime

logger = logging.getLogger(__name__)

_INSTALL_HINT = (
    "Snowflake connector is an optional extra and is not installed. "
    'Install it with: pip install -e ".[snowflake]"'
)
_SF_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")


def validate_snowflake_identifier(identifier: str, label: str = "Snowflake object") -> str:
    """Validate a dotted Snowflake view/table identifier before SQL query execution."""
    cleaned = str(identifier or "").strip()
    if not _SF_IDENTIFIER_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid {label} identifier {identifier!r}: expected dotted Snowflake identifier "
            "(1 to 3 parts matching [A-Za-z_][A-Za-z0-9_$]*)."
        )
    return cleaned


def _build_select_query(identifier: str, *, qualify_latest_std_lt: bool = False) -> str:
    safe_ident = validate_snowflake_identifier(identifier)
    clauses = ["SELECT *", "FROM " + safe_ident]
    if qualify_latest_std_lt:
        clauses.append(
            "QUALIFY ROW_NUMBER() OVER ("
            "PARTITION BY pol_locode, pod_locode, COALESCE(carrier_scac, '*'), route_regime "
            "ORDER BY effective_from DESC) = 1"
        )
    return " ".join(clauses)


def _sf_float(val: Any, default: float) -> float:
    if val is None or isinstance(val, bool) or _is_nan_or_nat(val):
        return default
    if isinstance(val, str) and not val.strip():
        return default
    try:
        parsed = float(val)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _json_safe_value(val: Any) -> Any:
    if val is None or _is_nan_or_nat(val):
        return None
    if isinstance(val, Decimal):
        fval = float(val)
        return fval if math.isfinite(fval) else None
    if isinstance(val, float):
        return val if math.isfinite(val) else None
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, (str, int, bool)):
        return val
    return str(val)


def _load_private_key_der(key_path: Path, passphrase: str | None) -> bytes:
    """Load an encrypted or unencrypted PEM private key into DER bytes for Snowflake."""
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives import serialization

    pwd = passphrase.encode("utf-8") if passphrase else None
    key_obj = serialization.load_pem_private_key(
        key_path.read_bytes(),
        password=pwd,
        backend=default_backend(),
    )
    return key_obj.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def _try_snowpark_session() -> Any | None:
    """Return active Snowpark session when running inside Snowflake Notebooks / SiS."""
    try:
        from snowflake.snowpark.context import get_active_session  # type: ignore[import-not-found]

        return get_active_session()
    except Exception:
        return None


def _write_records_to_parquet(records: list[dict[str, Any]], path: Path) -> None:
    """Persist fetched Snowflake dict rows to a local Parquet cache via DuckDB (no pyarrow)."""
    if not records:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_json_fd, tmp_json_name = tempfile.mkstemp(dir=path.parent, prefix=".sf_cache_", suffix=".ndjson")
    tmp_pq_path = path.with_name(f".{path.name}.tmp")
    tmp_json_path = Path(tmp_json_name)
    conn = duckdb.connect(":memory:")
    try:
        with os.fdopen(tmp_json_fd, "w", encoding="utf-8") as fh:
            for rec in records:
                sanitized = {str(k): _json_safe_value(v) for k, v in rec.items()}
                fh.write(json.dumps(sanitized, allow_nan=False) + "\n")
        conn.execute(
            "COPY (SELECT * FROM read_json_auto(?, format='newline_delimited')) TO ? (FORMAT PARQUET)",
            [str(tmp_json_path), str(tmp_pq_path)],
        )
        os.replace(tmp_pq_path, path)
    finally:
        conn.close()
        with contextlib.suppress(OSError):
            tmp_json_path.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            tmp_pq_path.unlink(missing_ok=True)


def _std_lt_cache_path(cache_parquet: Path) -> Path:
    return cache_parquet.with_name(f"{cache_parquet.stem}.std_lt.parquet")


class SnowflakeInputAdapter:
    """Loads active container fleet & Std-LT baselines from Snowflake with Parquet cache support."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        cache_parquet: str | Path | None = None,
        use_cache_only: bool = False,
        default_milestone: MilestoneScope = MilestoneScope.VESSEL_POD_BERTH,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache_parquet = Path(cache_parquet) if cache_parquet else None
        self.use_cache_only = use_cache_only
        self.default_milestone = default_milestone

    def _connect_params(self) -> dict[str, Any]:
        s = self.settings
        if not s.snowflake_configured():
            raise ValueError(
                "Snowflake is not configured. Set SNOWFLAKE_ACCOUNT and SNOWFLAKE_USER in .env."
            )
        params: dict[str, Any] = {
            "account": s.snowflake_account,
            "user": s.snowflake_user,
        }
        if s.snowflake_role:
            params["role"] = s.snowflake_role
        if s.snowflake_warehouse:
            params["warehouse"] = s.snowflake_warehouse
        if s.snowflake_database:
            params["database"] = s.snowflake_database
        if s.snowflake_schema:
            params["schema"] = s.snowflake_schema

        if s.snowflake_private_key_path is not None:
            if not s.snowflake_private_key_path.exists():
                raise FileNotFoundError(
                    f"Configured SNOWFLAKE_PRIVATE_KEY_PATH not found: {s.snowflake_private_key_path}"
                )
            params["private_key"] = _load_private_key_der(
                s.snowflake_private_key_path,
                s.snowflake_private_key_passphrase,
            )
        else:
            params["authenticator"] = s.snowflake_authenticator or "externalbrowser"
            params["client_store_temporary_credential"] = True
        return params

    def _fetch_via_snowpark(self, session: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        s = self.settings
        view_sql = _build_select_query(validate_snowflake_identifier(s.snowflake_input_view, "snowflake_input_view"))
        std_ident = validate_snowflake_identifier(s.snowflake_std_lt_table, "snowflake_std_lt_table")
        std_sql = _build_select_query(std_ident, qualify_latest_std_lt=True)
        fleet_rows = [r.as_dict() for r in session.sql(view_sql).collect()]
        std_rows: list[dict[str, Any]] = []
        try:
            std_rows = [r.as_dict() for r in session.sql(std_sql).collect()]
        except Exception as exc:
            logger.warning("Could not read %s via Snowpark: %s", std_ident, exc)
        return fleet_rows, std_rows

    def _fetch_via_connector(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        try:
            import snowflake.connector  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(_INSTALL_HINT) from exc

        s = self.settings
        view_sql = _build_select_query(validate_snowflake_identifier(s.snowflake_input_view, "snowflake_input_view"))
        std_ident = validate_snowflake_identifier(s.snowflake_std_lt_table, "snowflake_std_lt_table")
        std_sql = _build_select_query(std_ident, qualify_latest_std_lt=True)

        conn = snowflake.connector.connect(**self._connect_params())
        try:
            cur = conn.cursor(snowflake.connector.DictCursor)
            try:
                cur.execute(view_sql)
                fleet_rows = list(cur.fetchall())
                std_rows: list[dict[str, Any]] = []
                try:
                    cur.execute(std_sql)
                    std_rows = list(cur.fetchall())
                except Exception as exc:
                    logger.warning("Optional table %s unavailable: %s", std_ident, exc)
                return fleet_rows, std_rows
            finally:
                cur.close()
        finally:
            conn.close()

    def _parse_std_lt_rows(self, rows: list[dict[str, Any]], warnings: list[str] | None = None) -> list[LaneStdLT]:
        parsed: list[LaneStdLT] = []
        for idx, raw in enumerate(rows, start=1):
            low = {str(k).lower(): v for k, v in raw.items() if k is not None}
            pol = normalize_locode(str(low.get("pol_locode") or ""))
            pod = normalize_locode(str(low.get("pod_locode") or ""))
            op_days = _sf_float(low.get("std_lt_op_days"), 28.0)
            if op_days <= 0.0:
                msg = f"Snowflake Std-LT row {idx} ({pol}->{pod}): skipped (std_lt_op_days={op_days}; must be > 0)."
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                continue
            buf_days = _sf_float(low.get("std_lt_buf_days"), 4.0)
            dwell_days = _sf_float(low.get("pod_dwell_days"), 3.5)
            dray_days = _sf_float(low.get("inland_dray_days"), 3.0)
            if min(buf_days, dwell_days, dray_days) < 0.0:
                msg = f"Snowflake Std-LT row {idx} ({pol}->{pod}): negative buffer/dwell/dray clamped to 0."
                logger.warning(msg)
                if warnings is not None:
                    warnings.append(msg)
                buf_days, dwell_days, dray_days = max(0.0, buf_days), max(0.0, dwell_days), max(0.0, dray_days)
            try:
                regime = RouteRegime(str(low.get("route_regime") or "DIRECT").strip().upper())
            except ValueError:
                regime = RouteRegime.DIRECT
            parsed.append(
                LaneStdLT(
                    pol_locode=pol,
                    pod_locode=pod,
                    carrier_scac=str(low.get("carrier_scac") or "*").strip().upper()[:4] or "*",
                    route_regime=regime,
                    std_lt_op_days=op_days,
                    std_lt_buf_days=buf_days,
                    pod_dwell_days=dwell_days,
                    inland_dray_days=dray_days,
                    effective_from=_parse_date(low.get("effective_from")),
                    notes=str(low.get("notes") or "").strip(),
                )
            )
        # Sort ascending by effective_from before dedup so newest baseline always wins
        parsed.sort(key=lambda item: (item.effective_from is not None, item.effective_from or date.min))
        deduped: dict[tuple[str, str, str, RouteRegime], LaneStdLT] = {}
        for item in parsed:
            deduped[(item.pol_locode, item.pod_locode, item.carrier_scac, item.route_regime)] = item
        return list(deduped.values())

    def load(self) -> InputDataset:
        """Load fleet from Parquet cache (if requested), Snowpark session, or Snowflake connector."""
        if self.use_cache_only and self.cache_parquet and self.cache_parquet.exists():
            std_cache = _std_lt_cache_path(self.cache_parquet)
            ds = FileInputAdapter(
                self.cache_parquet,
                std_lt_path=std_cache if std_cache.exists() else None,
                default_milestone=self.default_milestone,
            ).load()
            if std_cache.exists() and not ds.std_lts:
                ds.std_lts = load_std_lt_file(std_cache, warnings=ds.warnings)
            ds.source_name = f"snowflake-cache:{self.cache_parquet.name}"
            return ds

        session = _try_snowpark_session()
        if session is not None:
            fleet_rows, std_rows = self._fetch_via_snowpark(session)
            src_name = "snowflake:snowpark"
        else:
            fleet_rows, std_rows = self._fetch_via_connector()
            src_name = f"snowflake:{self.settings.snowflake_input_view}"

        if self.cache_parquet and fleet_rows:
            try:
                _write_records_to_parquet(fleet_rows, self.cache_parquet)
                if std_rows:
                    _write_records_to_parquet(std_rows, _std_lt_cache_path(self.cache_parquet))
            except Exception as exc:
                logger.warning("Failed writing Parquet cache %s: %s", self.cache_parquet, exc)

        headers = list(fleet_rows[0].keys()) if fleet_rows else []
        containers, warnings = parse_container_records(
            headers, fleet_rows, default_milestone=self.default_milestone
        )
        std_lts = self._parse_std_lt_rows(std_rows, warnings=warnings)
        return InputDataset(
            containers=containers,
            std_lts=std_lts,
            source_name=src_name,
            warnings=warnings,
        )


def read_cached_parquet_row_count(path: Path) -> int:
    """Quick helper to inspect cached Parquet row count via DuckDB."""
    conn = duckdb.connect(":memory:")
    try:
        res = conn.execute("SELECT COUNT(*) FROM read_parquet(?)", [str(path)]).fetchone()
        return int(res[0]) if res else 0
    finally:
        conn.close()
