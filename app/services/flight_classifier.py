"""Geometric flight trajectory analysis and classification (lineal vs orbital)."""

from __future__ import annotations

import math
from typing import Iterable, Sequence

EARTH_RADIUS_M = 6_371_000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in meters between two WGS84 points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return initial bearing in degrees [0, 360) from point 1 to point 2."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def _angle_diff_deg(a: float, b: float) -> float:
    """Signed shortest angular difference b - a in [-180, 180]."""
    diff = (b - a + 180.0) % 360.0 - 180.0
    return diff


def classify_flight_type(coords: Sequence[tuple[float, float]]) -> tuple[str, dict]:
    """Classify a GPS track into 'orbital', 'lineal', 'grilla', or 'estacionario'.

    Returns (flight_type, metrics_dict).
    """
    valid = [(lat, lon) for lat, lon in coords if abs(lat) > 0.0001 or abs(lon) > 0.0001]
    if len(valid) < 4:
        return "estacionario", {"reason": "pocos_puntos_gps"}

    # Downsample to points spaced by at least ~2 m to suppress GPS jitter.
    filtered: list[tuple[float, float]] = [valid[0]]
    total_path_m = 0.0
    for pt in valid[1:]:
        d = haversine_m(filtered[-1][0], filtered[-1][1], pt[0], pt[1])
        if d >= 2.0:
            total_path_m += d
            filtered.append(pt)

    if len(filtered) < 4 or total_path_m < 15.0:
        return "estacionario", {"total_path_m": round(total_path_m, 1)}

    # Centroid and radial statistics
    c_lat = sum(p[0] for p in filtered) / len(filtered)
    c_lon = sum(p[1] for p in filtered) / len(filtered)
    radii = [haversine_m(c_lat, c_lon, p[0], p[1]) for p in filtered]
    mean_r = sum(radii) / len(radii)
    std_r = math.sqrt(sum((r - mean_r) ** 2 for r in radii) / len(radii))
    cv_r = std_r / mean_r if mean_r > 1e-3 else 1.0

    # Cumulative angular sweep around centroid
    angles = [bearing_deg(c_lat, c_lon, p[0], p[1]) for p in filtered]
    net_sweep = sum(_angle_diff_deg(angles[i], angles[i + 1]) for i in range(len(angles) - 1))
    abs_net_sweep = abs(net_sweep)

    # Straightness / linearity: max pairwise span vs total path length
    start_end_m = haversine_m(filtered[0][0], filtered[0][1], filtered[-1][0], filtered[-1][1])
    # Max distance from start point (handles out-and-back linear corridors)
    max_from_start = max(
        haversine_m(filtered[0][0], filtered[0][1], p[0], p[1]) for p in filtered
    )
    corridor_ratio = max_from_start / total_path_m if total_path_m > 0 else 0.0

    # Segment heading changes
    headings = [
        bearing_deg(filtered[i][0], filtered[i][1], filtered[i + 1][0], filtered[i + 1][1])
        for i in range(len(filtered) - 1)
    ]
    turn_total = sum(
        abs(_angle_diff_deg(headings[i], headings[i + 1])) for i in range(len(headings) - 1)
    )
    sharp_turns = sum(
        1 for i in range(len(headings) - 1) if abs(_angle_diff_deg(headings[i], headings[i + 1])) > 75.0
    )

    metrics = {
        "total_path_m": round(total_path_m, 1),
        "mean_radius_m": round(mean_r, 1),
        "radius_cv": round(cv_r, 3),
        "net_angular_sweep_deg": round(abs_net_sweep, 1),
        "corridor_ratio": round(corridor_ratio, 3),
        "start_end_m": round(start_end_m, 1),
        "sharp_turns": sharp_turns,
        "turn_total_deg": round(turn_total, 1),
    }

    # Orbital: consistent radius around centroid + significant angular sweep (>= 200 deg)
    if abs_net_sweep >= 200.0 and cv_r <= 0.35 and mean_r >= 5.0:
        return "orbital", metrics

    # Grid / mapping: multiple sharp ~90/180 deg turns and high total turning
    if sharp_turns >= 4 and turn_total >= 540.0 and corridor_ratio < 0.45:
        return "grilla", metrics

    # Default linear corridor (one-way or out-and-back)
    return "lineal", metrics


def total_track_distance_m(coords: Iterable[tuple[float, float]]) -> float:
    """Compute cumulative 2D ground distance in meters along a GPS sequence."""
    pts = [(lat, lon) for lat, lon in coords if abs(lat) > 0.0001 or abs(lon) > 0.0001]
    if len(pts) < 2:
        return 0.0
    dist = 0.0
    for i in range(len(pts) - 1):
        step = haversine_m(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
        if step < 500.0:  # filter impossible single-frame GPS jumps
            dist += step
    return dist
