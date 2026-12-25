"""Maritime sea-lane routing, distance, interpolation, and Suez/Cape diversion geometry.

Wraps Apache-2.0 `searoute` with in-memory + atomic lane-only disk caching, fast
bounding-box/cached intersection queries, and a multi-corridor ocean fallback.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from container_tracker.engine._sea_geometry import (
    EARTH_RADIUS_NM,
    _interpolate_lonlat,
    _normalize_lon,
    haversine_nm,
    initial_bearing_deg,
    point_along_route,
    polyline_length_nm,
    route_intersects_point,
    snap_distance_to_route_nm,
    split_route_at_progress,
)

if TYPE_CHECKING:
    from container_tracker.models.domain import (
        ChokepointSignal,
        ContainerInput,
        MultiClockETA,
        RouteRegime,
        VesselPosition,
    )

try:
    import searoute as _searoute_lib  # type: ignore[import-untyped]
except Exception:  # pragma: no cover
    _searoute_lib = None

logger = logging.getLogger(__name__)
ASSETS_PATH = Path(__file__).resolve().parents[3] / "assets" / "ports_unlocode_core.json"


def _default_disk_cache_path() -> Path:
    try:
        return Path.home() / ".container_tracker" / "cache" / "sea_route_cache.json"
    except Exception:
        return Path(tempfile.gettempdir()) / "container_tracker_sea_route_cache.json"


_MEM_ROUTE_CACHE: dict[str, tuple[list[tuple[float, float]], float]] = {}
_LANE_DISK_KEYS: set[str] = set()
_DISK_CACHE_PATH = _default_disk_cache_path()
_DISK_CACHE_LOADED = False

# Maritime waypoints (lon, lat) for safe ocean-only fallback if searoute fails.
_WP = {
    "taiwan_s": (119.5, 23.0), "south_china": (111.5, 13.5), "singapore": (103.9, 1.1),
    "malacca_w": (97.5, 5.8), "sri_lanka": (80.0, 5.4), "arabian_sea": (62.0, 14.5),
    "aden": (45.2, 12.2), "red_sea_mid": (38.5, 20.5), "suez_s": (32.6, 29.8),
    "suez_n": (32.3, 31.4), "med_east": (24.5, 34.5), "med_west": (5.0, 37.5),
    "gibraltar": (-5.7, 35.9), "finisterre": (-9.8, 43.2), "english_ch": (-4.5, 49.4),
    "dover": (1.5, 51.0), "skagen": (10.6, 57.8), "madagascar_s": (46.0, -26.5),
    "cape_s": (18.4, -35.2), "namibia_w": (10.5, -22.0), "west_africa": (-17.8, 14.5),
    "canaries": (-16.5, 28.0), "pacific_w": (150.0, 36.0), "pacific_mid": (179.0, 41.0),
    "pacific_e": (-150.0, 38.5), "panama_pac": (-79.8, 8.5), "panama_atl": (-79.9, 9.6),
    "caribbean": (-75.0, 19.5), "atlantic_mid": (-40.0, 42.0), "us_east_off": (-71.5, 38.5),
}


@lru_cache(maxsize=1)
def _load_core_assets() -> dict[str, Any]:
    if not ASSETS_PATH.exists():
        return {"ports": [], "chokepoints": []}
    return json.loads(ASSETS_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_port_catalog() -> dict[str, dict[str, Any]]:
    """Return UN/LOCODE-keyed dictionary of core global ports."""
    return {p["locode"].upper(): p for p in _load_core_assets().get("ports", [])}


@lru_cache(maxsize=1)
def load_chokepoint_catalog() -> list[dict[str, Any]]:
    """Return list of strategic maritime chokepoints."""
    return list(_load_core_assets().get("chokepoints", []))


def port_latlon(locode: str) -> tuple[float, float]:
    """Resolve UN/LOCODE to `(lat, lon)` with Shanghai fallback."""
    entry = load_port_catalog().get(locode.strip().upper())
    return (float(entry["lat"]), float(entry["lon"])) if entry else (31.2304, 121.8250)


def normalize_regime(regime: Any) -> str:
    """Normalize RouteRegime enum or string into uppercase regime token."""
    raw = regime.value if hasattr(regime, "value") else str(regime or "DIRECT")
    token = raw.strip().upper()
    for name in ("CAPE", "SUEZ", "PANAMA"):
        if name in token:
            return name
    return "DIRECT"


def _restrictions_for_regime(regime: str) -> list[str]:
    if regime == "CAPE":
        # Blocking only Suez turns the Red Sea into a cul-de-sac so Asia->EU
        # routes around Cape of Good Hope while vessels/ports inside the Red Sea
        # can exit southbound via Bab el-Mandeb instead of returning an empty path.
        return ["suez", "northwest", "northeast"]
    return ["northwest", "northeast"]


def _cache_key(pol: tuple[float, float], pod: tuple[float, float], regime: str) -> str:
    return f"{pol[0]:.3f},{pol[1]:.3f}|{pod[0]:.3f},{pod[1]:.3f}|{regime}"


def _ensure_disk_cache_loaded() -> None:
    global _DISK_CACHE_LOADED
    if _DISK_CACHE_LOADED:
        return
    _DISK_CACHE_LOADED = True
    try:
        if _DISK_CACHE_PATH.exists():
            raw = json.loads(_DISK_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, val in raw.items():
                    coords = [(float(c[0]), float(c[1])) for c in val["coords"]]
                    _MEM_ROUTE_CACHE[k] = (coords, float(val["nm"]))
                    _LANE_DISK_KEYS.add(k)
    except json.JSONDecodeError as exc:
        logger.warning("Corrupt sea-route disk cache at %s (%s); removing.", _DISK_CACHE_PATH, exc)
        try:
            _DISK_CACHE_PATH.unlink(missing_ok=True)
        except OSError as rm_exc:
            logger.debug("Could not remove corrupt sea-route cache: %s", rm_exc)
    except Exception as exc:
        logger.debug("Skipping sea-route disk cache load from %s: %s", _DISK_CACHE_PATH, exc)


def _persist_disk_cache() -> None:
    global _DISK_CACHE_PATH
    lane_keys = [k for k in _LANE_DISK_KEYS if k in _MEM_ROUTE_CACHE][:500]
    if not lane_keys:
        return
    payload = {
        k: {"coords": [[round(x, 4), round(y, 4)] for x, y in _MEM_ROUTE_CACHE[k][0]], "nm": round(_MEM_ROUTE_CACHE[k][1], 1)}
        for k in lane_keys
    }
    encoded = json.dumps(payload, allow_nan=False)
    target = _DISK_CACHE_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        target = Path(tempfile.gettempdir()) / "container_tracker_sea_route_cache.json"
        _DISK_CACHE_PATH = target
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, prefix=".sea_route_", suffix=".tmp", delete=False
        ) as handle:
            tmp_path = handle.name
            handle.write(encoded)
        os.replace(tmp_path, target)
    except Exception as exc:
        logger.debug("Could not persist sea-route cache to %s: %s", target, exc)
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError as rm_exc:
                logger.debug("Could not clean up temp route cache %s: %s", tmp_path, rm_exc)


def _fallback_maritime_route(
    pol_latlon: tuple[float, float], pod_latlon: tuple[float, float], regime: str
) -> tuple[list[tuple[float, float]], float]:
    """Build an ocean-safe corridor polyline when `searoute` is unavailable or fails."""
    lat1, lon1 = pol_latlon
    lat2, lon2 = pod_latlon
    start, end = (round(lon1, 4), round(lat1, 4)), (round(lon2, 4), round(lat2, 4))
    mids: list[tuple[float, float]] = []

    from_asia = lon1 > 65.0
    from_red_sea_me = 32.0 <= lon1 <= 65.0 and 10.0 <= lat1 <= 30.5
    to_europe = -12.0 <= lon2 <= 30.0 and lat2 >= 30.0
    from_med = 0.0 <= lon1 <= 36.0 and 30.0 <= lat1 <= 46.0
    to_north_europe = -12.0 <= lon2 <= 30.0 and lat2 > 46.0
    to_us_west = lon2 < -110.0 and lat2 > 20.0
    to_us_east = -98.0 <= lon2 <= -65.0 and lat2 > 20.0
    from_europe = -12.0 <= lon1 <= 30.0 and lat1 >= 30.0

    if from_asia and to_europe:
        if lon1 > 106.0:
            mids.extend([_WP["taiwan_s"], _WP["south_china"], _WP["singapore"], _WP["malacca_w"]])
        elif lon1 > 98.0:
            mids.extend([_WP["singapore"], _WP["malacca_w"]])
        if lon1 > 78.0:
            mids.append(_WP["sri_lanka"])
        if regime == "CAPE":
            mids.extend([_WP["madagascar_s"], _WP["cape_s"], _WP["namibia_w"], _WP["west_africa"], _WP["canaries"], _WP["finisterre"]])
        else:
            mids.extend([_WP["arabian_sea"], _WP["aden"], _WP["red_sea_mid"], _WP["suez_s"], _WP["suez_n"], _WP["med_east"], _WP["med_west"], _WP["gibraltar"], _WP["finisterre"]])
        if lat2 > 48.0:
            mids.extend([_WP["english_ch"], _WP["dover"]])
        if lon2 > 9.0 and lat2 > 54.5:
            mids.append(_WP["skagen"])
    elif from_red_sea_me and to_europe:
        if regime == "CAPE":
            if lat1 > 21.0 and lon1 < 44.0:
                mids.append(_WP["red_sea_mid"])
            if lon1 < 46.0:
                mids.append(_WP["aden"])
            mids.extend([_WP["madagascar_s"], _WP["cape_s"], _WP["namibia_w"], _WP["west_africa"], _WP["canaries"], _WP["finisterre"]])
        else:
            if lon1 > 46.0:
                mids.extend([_WP["arabian_sea"], _WP["aden"]])
            if lat1 < 20.5:
                mids.append(_WP["red_sea_mid"])
            mids.extend([_WP["suez_s"], _WP["suez_n"], _WP["med_east"], _WP["med_west"], _WP["gibraltar"], _WP["finisterre"]])
        if lat2 > 48.0:
            mids.extend([_WP["english_ch"], _WP["dover"]])
        if lon2 > 9.0 and lat2 > 54.5:
            mids.append(_WP["skagen"])
    elif from_med and to_north_europe:
        if lon1 > 18.0:
            mids.append(_WP["med_east"])
        if lon1 > 6.0:
            mids.append(_WP["med_west"])
        mids.extend([_WP["gibraltar"], _WP["finisterre"], _WP["english_ch"], _WP["dover"]])
        if lon2 > 9.0 and lat2 > 54.5:
            mids.append(_WP["skagen"])
    elif from_asia and to_us_west:
        mids.extend([_WP["pacific_w"], _WP["pacific_mid"], _WP["pacific_e"]])
    elif from_asia and to_us_east:
        if regime == "CAPE":
            mids.extend([_WP["south_china"], _WP["singapore"], _WP["sri_lanka"], _WP["madagascar_s"], _WP["cape_s"], _WP["us_east_off"]])
        else:
            mids.extend([_WP["pacific_w"], _WP["pacific_mid"], _WP["panama_pac"], _WP["panama_atl"], _WP["caribbean"]])
    elif from_europe and to_us_east:
        mids.extend([_WP["english_ch"], _WP["atlantic_mid"], _WP["us_east_off"]])
    elif regime == "PANAMA":
        mids.extend([_WP["panama_pac"], _WP["panama_atl"]])

    coords = [start, *mids, end]
    return coords, polyline_length_nm(coords)


def _compute_via_searoute(
    pol_latlon: tuple[float, float], pod_latlon: tuple[float, float], regime: str
) -> tuple[list[tuple[float, float]], float] | None:
    if _searoute_lib is None:
        return None
    try:
        feature = _searoute_lib.searoute(
            [float(pol_latlon[1]), float(pol_latlon[0])],
            [float(pod_latlon[1]), float(pod_latlon[0])],
            units="naut",
            restrictions=_restrictions_for_regime(regime),
        )
        raw_coords = feature["geometry"]["coordinates"]
        if not raw_coords or len(raw_coords) < 2:
            return None
        coords = [(_normalize_lon(float(pt[0])), float(pt[1])) for pt in raw_coords]
        length = float(feature.get("properties", {}).get("length") or polyline_length_nm(coords))
        return coords, round(length, 1)
    except Exception:
        return None


def compute_sea_route(
    pol_latlon: tuple[float, float],
    pod_latlon: tuple[float, float],
    regime: Any = "DIRECT",
    *,
    persist: bool = True,
) -> tuple[list[tuple[float, float]], float]:
    """Compute realistic ocean route `(coords_lonlat, total_nm)` that never crosses land."""
    norm_regime = normalize_regime(regime)
    _ensure_disk_cache_loaded()
    key = _cache_key(pol_latlon, pod_latlon, norm_regime)
    if key in _MEM_ROUTE_CACHE:
        if persist and key not in _LANE_DISK_KEYS:
            _LANE_DISK_KEYS.add(key)
        return _MEM_ROUTE_CACHE[key]

    result = _compute_via_searoute(pol_latlon, pod_latlon, norm_regime)
    if result is None:
        result = _fallback_maritime_route(pol_latlon, pod_latlon, norm_regime)
    _MEM_ROUTE_CACHE[key] = result
    if persist:
        _LANE_DISK_KEYS.add(key)
        _persist_disk_cache()
    return result


def remaining_distance_and_snap_nm(
    current_latlon: tuple[float, float], pod_latlon: tuple[float, float], regime: Any = "DIRECT"
) -> tuple[float, float]:
    """Return `(remaining_nm, snap_distance_nm)` without polluting lane disk cache."""
    direct_nm = haversine_nm(current_latlon[0], current_latlon[1], pod_latlon[0], pod_latlon[1])
    if direct_nm < 25.0:
        return (round(direct_nm, 1), 0.0)
    rem_coords, total_nm = compute_sea_route(current_latlon, pod_latlon, regime=regime, persist=False)
    return (round(total_nm, 1), snap_distance_to_route_nm(current_latlon, rem_coords))


def remaining_distance_nm(
    current_latlon: tuple[float, float], pod_latlon: tuple[float, float], regime: Any = "DIRECT"
) -> float:
    """Compute remaining ocean distance in nautical miles to POD under `regime`."""
    return remaining_distance_and_snap_nm(current_latlon, pod_latlon, regime=regime)[0]


def compute_ghost_diversion(
    pol_latlon: tuple[float, float], pod_latlon: tuple[float, float], active_regime: Any
) -> tuple[list[tuple[float, float]], float] | None:
    """Return the ghosted Suez sea lane when `active_regime == 'CAPE'` for visual contrast."""
    if normalize_regime(active_regime) != "CAPE":
        return None
    suez_coords, suez_nm = compute_sea_route(pol_latlon, pod_latlon, regime="SUEZ")
    _, cape_nm = compute_sea_route(pol_latlon, pod_latlon, regime="CAPE")
    return (suez_coords, suez_nm) if cape_nm - suez_nm >= 500.0 else None


def build_route_geometry(
    container: ContainerInput,
    eta: MultiClockETA,
    *,
    vessel: VesselPosition | None = None,
    chokepoints: list[ChokepointSignal] | None = None,
) -> dict[str, Any]:
    """Return sea-lane polylines, Suez ghost diversion arc, and intersected chokepoints."""
    pol_ll, pod_ll = port_latlon(container.pol_locode), port_latlon(container.pod_locode)
    regime: RouteRegime = vessel.route_regime if vessel is not None else container.route_regime
    route_coords, total_nm = compute_sea_route(pol_ll, pod_ll, regime=regime)
    completed, remaining, _, _ = split_route_at_progress(route_coords, eta.progress_pct)

    ghost_coords: list[list[float]] = []
    extra_nm, extra_days = 0.0, 0.0
    ghost = compute_ghost_diversion(pol_ll, pod_ll, regime)
    if ghost is not None:
        suez_coords, suez_nm = ghost
        ghost_coords = [[c[0], c[1]] for c in suez_coords]
        extra_nm = round(max(0.0, total_nm - suez_nm), 1)
        extra_days = round(extra_nm / (24.0 * 16.5), 1)

    crossed = [cp.id for cp in (chokepoints or []) if route_intersects_point(route_coords, cp.lat, cp.lon, cp.radius_km)]
    return {
        "route_coords": [[c[0], c[1]] for c in route_coords],
        "ghost_route_coords": ghost_coords,
        "completed_coords": [[c[0], c[1]] for c in completed],
        "remaining_coords": [[c[0], c[1]] for c in remaining],
        "chokepoints_crossed": crossed,
        "diversion_extra_nm": extra_nm,
        "diversion_extra_days": extra_days,
    }


__all__ = [
    "EARTH_RADIUS_NM",
    "_interpolate_lonlat",
    "build_route_geometry",
    "compute_ghost_diversion",
    "compute_sea_route",
    "haversine_nm",
    "initial_bearing_deg",
    "load_chokepoint_catalog",
    "load_port_catalog",
    "normalize_regime",
    "point_along_route",
    "polyline_length_nm",
    "port_latlon",
    "remaining_distance_and_snap_nm",
    "remaining_distance_nm",
    "route_intersects_point",
    "split_route_at_progress",
]
