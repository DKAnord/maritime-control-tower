"""Local DuckDB persistence for daily ETA snapshots and live feed caching."""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from container_tracker.models.domain import ControlTowerPayload, EtaSlipPoint

logger = logging.getLogger(__name__)

_CONNECT_MAX_RETRIES = 5
_CONNECT_BASE_DELAY_SEC = 0.08
_CONNECT_MAX_DELAY_SEC = 0.40

def _eta_snapshots_ddl(table_name: str, *, if_not_exists: bool = True) -> str:
    clause = "IF NOT EXISTS " if if_not_exists else ""
    return (
        f"CREATE TABLE {clause}{table_name} ("
        "snapshot_date VARCHAR NOT NULL, captured_at_utc VARCHAR NOT NULL, "
        "shipment_ref VARCHAR NOT NULL, container_id VARCHAR NOT NULL DEFAULT '', "
        "system_eta VARCHAR NOT NULL, carrier_eta VARCHAR, ais_eta VARCHAR, "
        "expected_p50 VARCHAR NOT NULL, diff_vs_sys_days DOUBLE NOT NULL, "
        "pace_status VARCHAR NOT NULL, risk_score DOUBLE NOT NULL, "
        "dnd_exposure_usd DOUBLE NOT NULL, "
        "PRIMARY KEY (snapshot_date, shipment_ref, container_id));"
    )


def connect_duckdb_with_retry(
    db_path: str,
    *,
    read_only: bool = False,
    max_retries: int = _CONNECT_MAX_RETRIES,
    base_delay: float = _CONNECT_BASE_DELAY_SEC,
    max_delay: float = _CONNECT_MAX_DELAY_SEC,
) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection with bounded exponential backoff for transient file locks."""
    effective_ro = read_only if db_path != ":memory:" else False
    for attempt in range(max_retries + 1):
        try:
            return duckdb.connect(db_path, read_only=effective_ro)
        except (duckdb.IOException, duckdb.ConnectionException) as exc:
            if attempt >= max_retries:
                raise
            delay = min(max_delay, base_delay * (2**attempt))
            logger.warning(
                "DuckDB lock on %s (attempt %d/%d): %s; retrying in %.2fs",
                db_path,
                attempt + 1,
                max_retries,
                exc,
                delay,
            )
            time.sleep(delay)
    raise RuntimeError("Unreachable DuckDB connect retry termination")  # pragma: no cover


class SnapshotDB:
    """Lightweight embedded DuckDB store for ETA slip history and HTTP feed cache."""

    def __init__(
        self,
        db_path: str | Path = "data/local/control_tower.duckdb",
        read_only: bool = False,
        *,
        max_retries: int = _CONNECT_MAX_RETRIES,
    ) -> None:
        self.db_path = str(db_path)
        self.read_only = read_only
        if not self.read_only and self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = connect_duckdb_with_retry(
            self.db_path,
            read_only=self.read_only,
            max_retries=max_retries,
        )
        if not self.read_only:
            try:
                self._init_schema()
            except Exception:
                self._conn.close()
                raise

    def _migrate_eta_snapshots_if_needed(self) -> None:
        """Upgrade legacy 2-column PK (snapshot_date, shipment_ref) to include container_id."""
        rows = self._conn.execute(
            """
            SELECT constraint_column_names
            FROM duckdb_constraints()
            WHERE table_name = 'eta_snapshots' AND constraint_type = 'PRIMARY KEY'
            """
        ).fetchall()
        if not rows:
            return
        pk_cols = [str(c).lower() for c in rows[0][0]]
        if pk_cols == ["snapshot_date", "shipment_ref", "container_id"]:
            return

        logger.info("Migrating eta_snapshots PK from %s to (snapshot_date, shipment_ref, container_id)", pk_cols)
        self._conn.execute("BEGIN TRANSACTION")
        try:
            self._conn.execute(_eta_snapshots_ddl("eta_snapshots_v2", if_not_exists=False))
            self._conn.execute(
                """
                INSERT OR REPLACE INTO eta_snapshots_v2
                SELECT snapshot_date, captured_at_utc, shipment_ref, COALESCE(container_id, ''),
                       system_eta, carrier_eta, ais_eta, expected_p50, diff_vs_sys_days,
                       pace_status, risk_score, dnd_exposure_usd
                FROM eta_snapshots;
                DROP TABLE eta_snapshots;
                ALTER TABLE eta_snapshots_v2 RENAME TO eta_snapshots;
                """
            )
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def _init_schema(self) -> None:
        self._conn.execute(_eta_snapshots_ddl("eta_snapshots", if_not_exists=True))
        self._migrate_eta_snapshots_if_needed()
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS feed_cache (
                cache_key VARCHAR PRIMARY KEY, payload_json VARCHAR NOT NULL,
                stored_at_utc VARCHAR NOT NULL, expires_at_utc VARCHAR NOT NULL
            );
            """
        )

    def save_payload_snapshots(self, payload: ControlTowerPayload) -> int:
        """Upsert today's reconciled ETA snapshot for every container in payload."""
        now_utc = payload.generated_at_utc.astimezone(UTC)
        snap_date = now_utc.date().isoformat()
        captured = now_utc.isoformat()
        rows: list[tuple[Any, ...]] = []
        for item in payload.containers:
            eta = item.eta
            rows.append(
                (
                    snap_date,
                    captured,
                    item.input.shipment_ref,
                    item.input.container_id or "",
                    eta.system_eta_pod_utc.date().isoformat(),
                    eta.carrier_eta_pod_utc.date().isoformat() if eta.carrier_eta_pod_utc else None,
                    eta.ais_eta_pod_utc.date().isoformat() if eta.ais_eta_pod_utc else None,
                    eta.expected_p50_pod_utc.date().isoformat(),
                    float(eta.diff_exp_vs_sys_days),
                    str(eta.pace_status.value),
                    float(item.risk.total_score),
                    float(item.risk.dnd.total_exposure_usd),
                )
            )
        if rows:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO eta_snapshots VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                rows,
            )
        return len(rows)

    def get_slip_history(
        self,
        shipment_ref: str,
        days: int = 14,
        container_id: str | None = None,
    ) -> list[EtaSlipPoint]:
        """Return ordered daily ETA slip points for a shipment (optionally scoped by container_id)."""
        if container_id is not None:
            rows = self._conn.execute(
                """
                SELECT snapshot_date, system_eta, carrier_eta, ais_eta, expected_p50, diff_vs_sys_days
                FROM eta_snapshots
                WHERE shipment_ref = ? AND container_id = ?
                ORDER BY snapshot_date DESC
                LIMIT ?
                """,
                [shipment_ref, container_id, days],
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT snapshot_date, system_eta, carrier_eta, ais_eta, expected_p50, diff_vs_sys_days
                FROM eta_snapshots
                WHERE shipment_ref = ?
                ORDER BY snapshot_date DESC
                LIMIT ?
                """,
                [shipment_ref, days],
            ).fetchall()
        return [
            EtaSlipPoint(
                date=r[0],
                system_eta=r[1],
                carrier_eta=r[2],
                ais_eta=r[3],
                expected_p50=r[4],
                diff_vs_sys_days=float(r[5]),
            )
            for r in reversed(rows)
        ]

    def put_cache(self, key: str, payload: Any, ttl_hours: float = 6.0) -> None:
        """Store a JSON-serializable feed payload with TTL expiration."""
        now = datetime.now(UTC)
        expires = now + timedelta(hours=ttl_hours)
        self._conn.execute(
            "INSERT OR REPLACE INTO feed_cache VALUES (?, ?, ?, ?)",
            [key, json.dumps(payload, default=str, allow_nan=False), now.isoformat(), expires.isoformat()],
        )

    def get_cache(self, key: str, allow_stale: bool = False) -> tuple[Any | None, datetime | None]:
        """Fetch cached JSON payload and stored timestamp if present and unexpired."""
        row = self._conn.execute(
            "SELECT payload_json, stored_at_utc, expires_at_utc FROM feed_cache WHERE cache_key = ?",
            [key],
        ).fetchone()
        if not row:
            return None, None
        payload_json, stored_str, expires_str = row
        stored_at = datetime.fromisoformat(stored_str)
        expires_at = datetime.fromisoformat(expires_str)
        if not allow_stale and datetime.now(UTC) > expires_at:
            return None, stored_at
        return json.loads(payload_json), stored_at

    def close(self) -> None:
        """Close the DuckDB connection cleanly."""
        self._conn.close()

    def __enter__(self) -> SnapshotDB:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
