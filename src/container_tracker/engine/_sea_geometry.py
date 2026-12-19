"""Fast maritime geometry, polyline interpolation, and cached intersection helpers."""

from __future__ import annotations

import math
from bisect import bisect_left
from typing import Any

EARTH_RADIUS_NM = 3440.065

_CUM_LEN_CACHE: dict[tuple[Any, ...], tuple[list[float], float, float, float]] = {}
_SPLIT_CACHE: dict[
    tuple[Any, ...],
    tuple[list[tuple[float, float]], list[tuple[float, float]], tuple[float, float], float],
] = {}
_INTERSECT_CACHE: dict[tuple[Any, ...], bool] = {}


def _normalize_lon(lon: float) -> float:
    return ((lon + 180.0) % 360.0) - 180.0


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in nautical miles between two (lat, lon) points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlon = math.radians(((lon2 - lon1 + 180.0) % 360.0) - 180.0)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlon / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial compass bearing in degrees [0, 360) from point 1 to point 2."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(((lon2 - lon1 + 180.0) % 360.0) - 180.0)
    y = math.sin(dlon) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def polyline_length_nm(coords_lonlat: list[tuple[float, float]]) -> float:
    """Compute cumulative nautical-mile length of a [(lon, lat), ...] polyline."""
    if len(coords_lonlat) < 2:
        return 0.0
    return round(
        sum(
            haversine_nm(a[1], a[0], b[1], b[0])
            for a, b in zip(coords_lonlat[:-1], coords_lonlat[1:], strict=True)
        ),
        1,
    )


def _interpolate_lonlat(
    p1: tuple[float, float], p2: tuple[float, float], t: float
) -> tuple[float, float]:
    dlon = ((p2[0] - p1[0] + 180.0) % 360.0) - 180.0
    return (round(_normalize_lon(p1[0] + dlon * t), 5), round(p1[1] + (p2[1] - p1[1]) * t, 5))


def _route_fingerprint(coords: list[tuple[float, float]]) -> tuple[Any, ...]:
    n = len(coords)
    if n == 0:
        return ()
    if n == 1:
        return (1, coords[0])
    return (n, coords[0], coords[1], coords[n // 2], coords[-2], coords[-1])


def _cumulative_stats(coords: list[tuple[float, float]]) -> tuple[list[float], float, float, float]:
    fp = _route_fingerprint(coords)
    cached = _CUM_LEN_CACHE.get(fp)
    if cached is not None:
        return cached
    cum = [0.0]
    total = 0.0
    min_lat = coords[0][1] if coords else 0.0
    max_lat = min_lat
    for a, b in zip(coords[:-1], coords[1:], strict=True):
        total += haversine_nm(a[1], a[0], b[1], b[0])
        cum.append(total)
        if b[1] < min_lat:
            min_lat = b[1]
        elif b[1] > max_lat:
            max_lat = b[1]
    if len(_CUM_LEN_CACHE) >= 2048:
        _CUM_LEN_CACHE.clear()
    stats = (cum, total, min_lat, max_lat)
    _CUM_LEN_CACHE[fp] = stats
    return stats


def point_along_route(coords_lonlat: list[tuple[float, float]], fraction: float) -> tuple[float, float]:
    """Return `(lat, lon)` at `fraction` in [0.0, 1.0] along a sea-lane polyline."""
    if not coords_lonlat:
        return (0.0, 0.0)
    if len(coords_lonlat) == 1 or fraction <= 0.0:
        return (coords_lonlat[0][1], coords_lonlat[0][0])
    if fraction >= 1.0:
        return (coords_lonlat[-1][1], coords_lonlat[-1][0])

    cum, total, _, _ = _cumulative_stats(coords_lonlat)
    if total <= 0.0:
        return (coords_lonlat[0][1], coords_lonlat[0][0])

    target = total * min(1.0, max(0.0, fraction))
    k = bisect_left(cum, target)
    idx = max(0, min(len(coords_lonlat) - 2, k - 1))
    seg_len = cum[idx + 1] - cum[idx]
    if seg_len <= 0.0:
        return (coords_lonlat[idx][1], coords_lonlat[idx][0])
    lon, lat = _interpolate_lonlat(coords_lonlat[idx], coords_lonlat[idx + 1], (target - cum[idx]) / seg_len)
    return (lat, lon)


def split_route_at_progress(
    coords_lonlat: list[tuple[float, float]], progress_pct: float
) -> tuple[list[tuple[float, float]], list[tuple[float, float]], tuple[float, float], float]:
    """Split polyline at `progress_pct` (0..100) -> `(completed, remaining, latlon, heading)`."""
    if not coords_lonlat:
        return ([], [], (0.0, 0.0), 0.0)
    if len(coords_lonlat) == 1:
        pt = coords_lonlat[0]
        return ([pt], [pt], (pt[1], pt[0]), 0.0)

    pct_key = round(min(100.0, max(0.0, progress_pct)), 1)
    skey = (_route_fingerprint(coords_lonlat), pct_key)
    cached = _SPLIT_CACHE.get(skey)
    if cached is not None:
        return cached

    frac = pct_key / 100.0
    cum, total, _, _ = _cumulative_stats(coords_lonlat)
    if total <= 0.0 or frac <= 0.0:
        p0, p1 = coords_lonlat[0], coords_lonlat[1]
        res = ([p0], list(coords_lonlat), (p0[1], p0[0]), round(initial_bearing_deg(p0[1], p0[0], p1[1], p1[0]), 1))
    elif frac >= 1.0:
        pp, pe = coords_lonlat[-2], coords_lonlat[-1]
        res = (list(coords_lonlat), [pe], (pe[1], pe[0]), round(initial_bearing_deg(pp[1], pp[0], pe[1], pe[0]), 1))
    else:
        target = total * frac
        k = bisect_left(cum, target)
        idx = max(0, min(len(coords_lonlat) - 2, k - 1))
        seg_len = cum[idx + 1] - cum[idx]
        t = (target - cum[idx]) / seg_len if seg_len > 0.0 else 0.0
        cur = _interpolate_lonlat(coords_lonlat[idx], coords_lonlat[idx + 1], t)
        nxt = coords_lonlat[idx + 1]
        hdg = initial_bearing_deg(cur[1], cur[0], nxt[1], nxt[0])
        res = ([*coords_lonlat[: idx + 1], cur], [cur, *coords_lonlat[idx + 1 :]], (cur[1], cur[0]), round(hdg, 1))

    if len(_SPLIT_CACHE) >= 2048:
        _SPLIT_CACHE.clear()
    _SPLIT_CACHE[skey] = res
    return res


def snap_distance_to_route_nm(
    latlon: tuple[float, float], coords_lonlat: list[tuple[float, float]]
) -> float:
    """Return distance in nm from `latlon` to the start vertex/edge of `coords_lonlat`."""
    if not coords_lonlat:
        return 0.0
    snap_nm = haversine_nm(latlon[0], latlon[1], coords_lonlat[0][1], coords_lonlat[0][0])
    if len(coords_lonlat) >= 2:
        for t in (0.25, 0.5, 0.75):
            mx, my = _interpolate_lonlat(coords_lonlat[0], coords_lonlat[1], t)
            snap_nm = min(snap_nm, haversine_nm(latlon[0], latlon[1], my, mx))
    return round(snap_nm, 1)


def route_intersects_point(
    coords_lonlat: list[tuple[float, float]], target_lat: float, target_lon: float, radius_km: float
) -> bool:
    """Return True if any vertex or segment midpoint of `coords_lonlat` lies within `radius_km`."""
    if not coords_lonlat:
        return False
    fp = _route_fingerprint(coords_lonlat)
    ckey = (fp, round(target_lat, 3), round(target_lon, 3), round(radius_km, 1))
    cached = _INTERSECT_CACHE.get(ckey)
    if cached is not None:
        return cached

    radius_nm = radius_km / 1.852
    lat_pad = radius_nm / 60.0 + 0.15
    cos_lat = max(0.05, math.cos(math.radians(target_lat)))
    lon_pad = min(180.0, radius_nm / (60.0 * cos_lat) + 0.25)

    _, _, min_lat, max_lat = _cumulative_stats(coords_lonlat)
    hit = False
    if min_lat - lat_pad <= target_lat <= max_lat + lat_pad:
        n = len(coords_lonlat)
        for idx, (lon, lat) in enumerate(coords_lonlat):
            if abs(lat - target_lat) <= lat_pad:
                dlon = abs(((lon - target_lon + 180.0) % 360.0) - 180.0)
                if dlon <= lon_pad and haversine_nm(lat, lon, target_lat, target_lon) <= radius_nm:
                    hit = True
                    break
            if idx + 1 < n:
                nlon, nlat = coords_lonlat[idx + 1]
                mlat = 0.5 * (lat + nlat)
                if abs(mlat - target_lat) <= lat_pad:
                    dlon_seg = ((nlon - lon + 180.0) % 360.0) - 180.0
                    mlon = _normalize_lon(lon + 0.5 * dlon_seg)
                    mdlon = abs(((mlon - target_lon + 180.0) % 360.0) - 180.0)
                    if mdlon <= lon_pad and haversine_nm(mlat, mlon, target_lat, target_lon) <= radius_nm:
                        hit = True
                        break

    if len(_INTERSECT_CACHE) >= 8192:
        _INTERSECT_CACHE.clear()
    _INTERSECT_CACHE[ckey] = hit
    return hit
