"""Geomagnetic Planetary Kp Index (0-9) service using NOAA SWPC & GFZ Potsdam APIs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

NOAA_KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"
GFZ_KP_URL = "https://kp.gfz.de/app/json/"


@dataclass
class KpReading:
    kp_index: float
    level: str
    advisory: str
    severity: str  # "ok", "caution", "warning", "critical"
    source: str
    observed_at: str | None = None


def classify_kp(kp: float) -> tuple[str, str, str]:
    """Return (label, flight_advisory, severity) for Kp in [0, 9]."""
    kp_clamped = max(0.0, min(9.0, float(kp)))
    if kp_clamped < 4.0:
        return (
            "Tranquilo (G0)",
            "Condiciones geomagnéticas óptimas para vuelo GNSS con DJI Air 3S.",
            "ok",
        )
    if kp_clamped < 5.0:
        return (
            "Inestable (Kp 4)",
            "Actividad geomagnética moderada. Monitorear cantidad de satélites y brújula.",
            "caution",
        )
    if kp_clamped < 6.0:
        return (
            "Tormenta menor (G1)",
            "Riesgo de deriva GNSS/brújula. Extremar precaución y mantener línea de vista (VLOS).",
            "warning",
        )
    if kp_clamped < 7.0:
        return (
            "Tormenta moderada (G2)",
            "Interferencia GNSS probable. Se recomienda posponer vuelos de precisión.",
            "warning",
        )
    if kp_clamped < 8.0:
        return (
            "Tormenta fuerte (G3)",
            "Alta probabilidad de pérdida de bloqueo GPS. No recomendado volar.",
            "critical",
        )
    return (
        f"Tormenta severa/extrema (G{'4' if kp_clamped < 9 else '5'})",
        "Condiciones críticas geomagnéticas. Suspender operaciones con drone.",
        "critical",
    )


def _fetch_noaa_kp(target_dt: datetime) -> KpReading | None:
    """Fetch latest/recent 3-hour Kp readings from NOAA SWPC public JSON feed."""
    try:
        with httpx.Client(timeout=6.0) as client:
            resp = client.get(NOAA_KP_URL)
            resp.raise_for_status()
            rows = resp.json()
    except Exception:
        return None

    if not isinstance(rows, list) or len(rows) < 2:
        return None

    best_diff = float("inf")
    best_kp: float | None = None
    best_ts: str | None = None

    for row in rows[1:]:
        if not isinstance(row, list) or len(row) < 2:
            continue
        raw_time, raw_kp = str(row[0]), str(row[1])
        try:
            kp_val = float(raw_kp)
            dt = datetime.strptime(raw_time.split(".")[0], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            continue

        diff = abs((dt - target_dt).total_seconds())
        if diff < best_diff:
            best_diff = diff
            best_kp = kp_val
            best_ts = dt.isoformat()

    # NOAA feed covers ~7 days; accept match within 6 hours of flight
    if best_kp is not None and best_diff <= 6 * 3600:
        level, advisory, severity = classify_kp(best_kp)
        return KpReading(
            kp_index=round(best_kp, 2),
            level=level,
            advisory=advisory,
            severity=severity,
            source="NOAA SWPC",
            observed_at=best_ts,
        )
    return None


def _fetch_gfz_historical_kp(target_dt: datetime) -> KpReading | None:
    """Fetch historical 3-hour Kp index from GFZ Potsdam for older flights."""
    start = (target_dt - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (target_dt + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with httpx.Client(timeout=6.0) as client:
            resp = client.get(
                GFZ_KP_URL,
                params={"start": start, "end": end, "index": "Kp"},
            )
            resp.raise_for_status()
            payload = resp.json()
    except Exception:
        return None

    kps = payload.get("Kp") or []
    times = payload.get("datetime") or []
    if not kps:
        return None

    kp_val = float(kps[0])
    obs_ts = str(times[0]) if times else target_dt.isoformat()
    level, advisory, severity = classify_kp(kp_val)
    return KpReading(
        kp_index=round(kp_val, 2),
        level=level,
        advisory=advisory,
        severity=severity,
        source="GFZ Potsdam",
        observed_at=obs_ts,
    )


def get_kp_for_timestamp(target_dt: datetime | None = None) -> KpReading:
    """Resolve planetary Kp index (0-9) for a given UTC datetime, with online APIs and safe fallback."""
    dt = target_dt or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    # Try NOAA first (fast, covers current + recent ~7 days)
    reading = _fetch_noaa_kp(dt)
    if reading:
        return reading

    # Try GFZ Potsdam for historical flight dates
    reading = _fetch_gfz_historical_kp(dt)
    if reading:
        return reading

    # Offline / unreachable fallback
    return KpReading(
        kp_index=2.0,
        level="Estimado (sin conexión)",
        advisory="No se pudo consultar NOAA/GFZ en este momento; podés editar el valor KP (0-9) manualmente.",
        severity="ok",
        source="Fallback local",
        observed_at=dt.isoformat(),
    )


def kp_to_dict(r: KpReading) -> dict[str, Any]:
    return {
        "kp_index": r.kp_index,
        "level": r.level,
        "advisory": r.advisory,
        "severity": r.severity,
        "source": r.source,
        "observed_at": r.observed_at,
    }
