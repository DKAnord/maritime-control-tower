"""Base protocols, enterprise-safe HTTP client, circuit breaker, and TTL cache."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import ssl
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import httpx

if TYPE_CHECKING:
    from container_tracker.models.dcsa import AdapterHealth, DCSAEvent
    from container_tracker.models.domain import (
        ChokepointSignal,
        PortCongestion,
        VesselPosition,
        WeatherAlert,
    )

DEFAULT_USER_AGENT = "ContainerControlTower/0.1 (+https://localhost; commercial-safe-https)"
_URL_QUERY_RE = re.compile(r"(https?://[^\s?'\"`]+)\?[^\s'\"`]+")


def redact_error(exc: Exception) -> str:
    """Format an exception safely with all URL query parameters redacted (no API secret leakage)."""
    if isinstance(exc, httpx.HTTPStatusError):
        clean_url = exc.request.url.copy_with(query=None)
        return f"HTTPStatusError HTTP {exc.response.status_code} ({exc.request.method} {clean_url})"
    if isinstance(exc, httpx.RequestError):
        try:
            req = exc.request
        except RuntimeError:
            req = None
        if req is not None:
            clean_url = req.url.copy_with(query=None)
            return f"{type(exc).__name__} ({req.method} {clean_url})"
    scrubbed = _URL_QUERY_RE.sub(r"\1?<redacted>", str(exc))
    return f"{type(exc).__name__}: {scrubbed}" if scrubbed else type(exc).__name__


def build_corporate_ssl_context() -> ssl.SSLContext:
    """Return an OS-trusted SSLContext via truststore when available.

    Never disables TLS verification (`verify=False` is strictly forbidden).
    """
    try:
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        return ssl.create_default_context()


def build_corporate_http_client(
    timeout_seconds: float = 6.0,
    headers: dict[str, str] | None = None,
) -> httpx.Client:
    """Create an httpx.Client configured for enterprise proxies and OS TLS certs."""
    merged_headers: dict[str, str] = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json",
    }
    if headers:
        merged_headers.update(headers)

    return httpx.Client(
        verify=build_corporate_ssl_context(),
        trust_env=True,
        timeout=httpx.Timeout(timeout_seconds),
        follow_redirects=True,
        headers=merged_headers,
    )


@dataclass
class CircuitBreaker:
    """Simple state-machine circuit breaker for external HTTPS feeds."""

    name: str
    failure_threshold: int = 3
    reset_timeout_seconds: float = 300.0
    failure_count: int = 0
    opened_at: float | None = None
    last_error: str | None = None

    def is_open(self) -> bool:
        """Return True if the circuit is currently open and blocking requests."""
        if self.opened_at is None:
            return False
        if (time.monotonic() - self.opened_at) >= self.reset_timeout_seconds:
            self.opened_at = None
            self.failure_count = 0
            return False
        return True

    def allow_request(self) -> bool:
        """Return True when a live call is permitted."""
        return not self.is_open()

    def record_success(self) -> None:
        """Reset failure counters after a successful call."""
        self.failure_count = 0
        self.opened_at = None
        self.last_error = None

    def record_failure(self, error: str) -> None:
        """Record a call failure and open the circuit at threshold."""
        self.failure_count += 1
        self.last_error = error
        if self.failure_count >= self.failure_threshold:
            self.opened_at = time.monotonic()

    def status_summary(self) -> str:
        """Return a concise status string for telemetry health reports."""
        if self.is_open():
            return f"open ({self.failure_count} failures: {self.last_error or 'unknown'})"
        if self.failure_count > 0:
            return f"degraded ({self.failure_count}/{self.failure_threshold} failures)"
        return "closed"


@dataclass
class FileTTLCache:
    """In-memory + optional disk-backed JSON TTL cache for public feeds."""

    cache_dir: Path | None = None
    _memory: dict[str, tuple[float, Any]] = field(default_factory=dict)

    def _disk_path(self, key: str) -> Path | None:
        if self.cache_dir is None:
            return None
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"{digest}.json"

    def get(self, key: str, ttl_seconds: float) -> Any | None:
        """Return cached payload if present and within TTL, else None."""
        now = time.time()
        entry = self._memory.get(key)
        if entry is not None:
            stored_at, payload = entry
            if (now - stored_at) <= ttl_seconds:
                return payload
            self._memory.pop(key, None)

        disk_path = self._disk_path(key)
        if disk_path is not None and disk_path.exists():
            try:
                raw = json.loads(disk_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("Corrupt cache entry: expected JSON object")
                stored_at = float(raw.get("stored_at", 0.0))
                if (now - stored_at) <= ttl_seconds:
                    payload = raw.get("payload")
                    self._memory[key] = (stored_at, payload)
                    return payload
            except (json.JSONDecodeError, ValueError, TypeError):
                with contextlib.suppress(OSError):
                    disk_path.unlink(missing_ok=True)
                return None
            except OSError:
                return None
        return None

    def set(self, key: str, payload: Any) -> None:
        """Persist a JSON-serializable payload in memory and atomically on disk."""
        now = time.time()
        blob = {"stored_at": now, "key": key, "payload": payload}
        # Serialize BEFORE mutating _memory so non-serializable payloads never poison cache.
        serialized = json.dumps(blob, allow_nan=False)
        self._memory[key] = (now, payload)
        disk_path = self._disk_path(key)
        if disk_path is not None:
            tmp_path: Path | None = None
            try:
                disk_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_fd, tmp_name = tempfile.mkstemp(
                    dir=disk_path.parent,
                    prefix=f".{disk_path.stem}.",
                    suffix=".tmp",
                )
                tmp_path = Path(tmp_name)
                with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                    fh.write(serialized)
                os.replace(tmp_path, disk_path)
            except OSError:
                if tmp_path is not None:
                    with contextlib.suppress(OSError):
                        tmp_path.unlink(missing_ok=True)

    def clear(self, key: str | None = None) -> None:
        """Clear a single key or the entire in-memory and disk cache."""
        if key is None:
            self._memory.clear()
            if self.cache_dir is not None and self.cache_dir.exists():
                for disk_file in self.cache_dir.glob("*.json"):
                    with contextlib.suppress(OSError):
                        disk_file.unlink(missing_ok=True)
            return
        self._memory.pop(key, None)
        disk_path = self._disk_path(key)
        if disk_path is not None and disk_path.exists():
            with contextlib.suppress(OSError):
                disk_path.unlink()


@runtime_checkable
class VesselTelemetryProvider(Protocol):
    """Protocol for vessel AIS / telemetry providers."""

    name: str

    def fetch_positions(
        self,
        imos: list[str] | None = None,
    ) -> tuple[list[VesselPosition], AdapterHealth]:
        """Fetch current vessel positions and provider health metadata."""
        ...


@runtime_checkable
class CarrierEventProvider(Protocol):
    """Protocol for container milestone / carrier tracking providers."""

    name: str

    def fetch_events(
        self,
        container_ids: list[str],
    ) -> tuple[list[DCSAEvent], AdapterHealth]:
        """Fetch DCSA-normalized container events and provider health."""
        ...


@runtime_checkable
class RiskFeedProvider(Protocol):
    """Protocol for maritime chokepoint, port congestion, and weather feeds."""

    name: str

    def fetch_risk_signals(
        self,
    ) -> tuple[
        list[ChokepointSignal],
        list[PortCongestion],
        list[WeatherAlert],
        AdapterHealth,
    ]:
        """Fetch live or cached maritime risk signals and provider health."""
        ...
