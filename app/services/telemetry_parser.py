"""Telemetry parsers for DJI Air 3S / RC 2 logs (.txt, .srt, .csv) and aerial photo EXIF/XMP."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from PIL import ExifTags, Image

from app.config import settings
from app.services.flight_classifier import classify_flight_type, haversine_m, total_track_distance_m


@dataclass
class TrackPoint:
    timestamp: str
    elapsed_s: float
    lat: float
    lon: float
    altitude_m: float
    abs_altitude_m: float | None = None
    speed_ms: float = 0.0
    v_speed_ms: float = 0.0
    battery_pct: int | None = None
    satellites: int | None = None
    voltage_v: float | None = None


@dataclass
class ParsedFlight:
    source_format: str
    source_filename: str
    file_hash: str
    aircraft_model: str = "DJI Air 3S"
    aircraft_name: str = "DJI Air 3S"
    aircraft_sn: str | None = None
    rc_model: str = "DJI RC 2"
    rc_sn: str | None = None
    battery_sn: str | None = None
    app_version: str | None = None

    start_time: datetime | None = None
    end_time: datetime | None = None
    duration_seconds: float = 0.0

    max_altitude_m: float = 0.0
    avg_altitude_m: float = 0.0
    takeoff_altitude_m: float | None = None
    total_distance_m: float = 0.0
    max_distance_from_home_m: float = 0.0
    max_speed_ms: float = 0.0
    avg_speed_ms: float = 0.0
    max_vertical_speed_ms: float = 0.0

    battery_start_pct: int | None = None
    battery_end_pct: int | None = None
    battery_min_voltage_v: float | None = None

    satellites_min: int | None = None
    satellites_avg: float | None = None
    satellites_max: int | None = None

    takeoff_lat: float | None = None
    takeoff_lon: float | None = None
    landing_lat: float | None = None
    landing_lon: float | None = None

    flight_type: str = "lineal"
    classification_metrics: dict[str, Any] = field(default_factory=dict)
    track_points: list[TrackPoint] = field(default_factory=list)
    app_warnings: list[str] = field(default_factory=list)
    parse_notes: list[str] = field(default_factory=list)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _downsample_track(points: list[TrackPoint], max_points: int = 360) -> list[TrackPoint]:
    if len(points) <= max_points:
        return points
    step = len(points) / max_points
    sampled = [points[int(i * step)] for i in range(max_points - 1)]
    sampled.append(points[-1])
    return sampled


def _finalize_from_track(flight: ParsedFlight) -> ParsedFlight:
    """Compute aggregate telemetry metrics from track_points when available."""
    pts = flight.track_points
    if not pts:
        return flight

    valid_gps = [p for p in pts if abs(p.lat) > 0.0001 or abs(p.lon) > 0.0001]
    if valid_gps:
        if flight.takeoff_lat is None:
            flight.takeoff_lat = valid_gps[0].lat
            flight.takeoff_lon = valid_gps[0].lon
        flight.landing_lat = valid_gps[-1].lat
        flight.landing_lon = valid_gps[-1].lon

        coords = [(p.lat, p.lon) for p in valid_gps]
        computed_dist = total_track_distance_m(coords)
        if flight.total_distance_m <= 0.1:
            flight.total_distance_m = computed_dist

        home_lat, home_lon = flight.takeoff_lat, flight.takeoff_lon
        if home_lat is not None and home_lon is not None:
            flight.max_distance_from_home_m = max(
                haversine_m(home_lat, home_lon, p.lat, p.lon) for p in valid_gps
            )

        flight.flight_type, flight.classification_metrics = classify_flight_type(coords)

    alts = [p.altitude_m for p in pts if p.altitude_m is not None]
    if alts:
        flight.max_altitude_m = max(flight.max_altitude_m, max(alts))
        flight.avg_altitude_m = sum(alts) / len(alts)

    speeds = [p.speed_ms for p in pts if p.speed_ms is not None and p.speed_ms >= 0]
    if speeds:
        flight.max_speed_ms = max(flight.max_speed_ms, max(speeds))
        flight.avg_speed_ms = sum(speeds) / len(speeds)

    v_speeds = [abs(p.v_speed_ms) for p in pts if p.v_speed_ms is not None]
    if v_speeds:
        flight.max_vertical_speed_ms = max(flight.max_vertical_speed_ms, max(v_speeds))

    bats = [p.battery_pct for p in pts if p.battery_pct is not None and 0 < p.battery_pct <= 100]
    if bats:
        if flight.battery_start_pct is None:
            flight.battery_start_pct = bats[0]
        if flight.battery_end_pct is None:
            flight.battery_end_pct = bats[-1]

    volts = [p.voltage_v for p in pts if p.voltage_v is not None and p.voltage_v > 0]
    if volts:
        flight.battery_min_voltage_v = min(volts)

    sats = [p.satellites for p in pts if p.satellites is not None and p.satellites >= 0]
    if sats:
        flight.satellites_min = min(sats)
        flight.satellites_avg = round(sum(sats) / len(sats), 1)
        flight.satellites_max = max(sats)

    if flight.duration_seconds <= 0 and len(pts) >= 2:
        flight.duration_seconds = max(0.0, pts[-1].elapsed_s - pts[0].elapsed_s)

    if flight.start_time and not flight.end_time and flight.duration_seconds > 0:
        flight.end_time = flight.start_time + timedelta(seconds=flight.duration_seconds)

    flight.track_points = _downsample_track(pts)
    return flight


def parse_dji_txt_log(
    data: bytes,
    filename: str,
    api_key: str | None = None,
) -> ParsedFlight:
    """Parse native DJI Fly FlightRecord_*.txt binary log (versions 1..14, including Air 3S)."""
    try:
        import pydjirecord
    except ImportError as exc:
        raise RuntimeError(
            "El paquete 'pydjirecord' no está instalado. Ejecutá: pip install pydjirecord"
        ) from exc

    file_hash = sha256_bytes(data)
    log = pydjirecord.DJILog.from_bytes(data)
    details = log.details

    product_name = str(getattr(details, "product_type", "") or "DJI Air 3S")
    if "." in product_name:
        product_name = product_name.split(".")[-1].replace("_", " ").title()
    aircraft_name = getattr(details, "aircraft_name", None) or product_name or "DJI Air 3S"

    start_dt = getattr(details, "start_time", None)
    if isinstance(start_dt, datetime) and start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    elif isinstance(start_dt, (int, float)) and start_dt > 0:
        ts = start_dt / 1000.0 if start_dt > 1e11 else start_dt
        start_dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    else:
        start_dt = None

    total_time_s = float(getattr(details, "total_time", 0.0) or 0.0)
    end_dt = start_dt + timedelta(seconds=total_time_s) if (start_dt and total_time_s > 0) else None

    flight = ParsedFlight(
        source_format=f"dji_txt_v{log.version}",
        source_filename=filename,
        file_hash=file_hash,
        aircraft_model=product_name,
        aircraft_name=aircraft_name,
        aircraft_sn=getattr(details, "aircraft_sn", None) or None,
        rc_model="DJI RC 2",
        rc_sn=getattr(details, "rc_sn", None) or None,
        battery_sn=getattr(details, "battery_sn", None) or None,
        app_version=getattr(details, "app_version", None) or None,
        start_time=start_dt,
        end_time=end_dt,
        duration_seconds=total_time_s,
        max_altitude_m=float(getattr(details, "max_height", 0.0) or 0.0),
        takeoff_altitude_m=float(getattr(details, "take_off_altitude", 0.0) or 0.0),
        total_distance_m=float(getattr(details, "total_distance", 0.0) or 0.0),
        max_speed_ms=float(getattr(details, "max_horizontal_speed", 0.0) or 0.0),
        max_vertical_speed_ms=float(getattr(details, "max_vertical_speed", 0.0) or 0.0),
        takeoff_lat=float(details.latitude) if getattr(details, "latitude", 0) else None,
        takeoff_lon=float(details.longitude) if getattr(details, "longitude", 0) else None,
    )

    # Attempt frame-level decoding (required for battery %, satellites, full GPS track, warnings).
    effective_key = (api_key or settings.dji_api_key or "").strip()
    keychains = None

    if log.version >= 13:
        cache_file = settings.keychains_dir / f"{file_hash}.json"
        if cache_file.exists():
            try:
                keychains = json.loads(cache_file.read_text(encoding="utf-8"))
            except Exception:
                keychains = None

        if keychains is None and effective_key:
            try:
                keychains = log.fetch_keychains(effective_key)
                # Cache serialized keychains for future offline re-reads
                try:
                    cache_file.write_text(json.dumps(keychains, default=str), encoding="utf-8")
                except Exception:
                    pass
            except Exception as exc:
                flight.parse_notes.append(
                    f"No se pudo obtener el keychain de DJI API para log v{log.version}: {exc}. "
                    "Se cargaron los metadatos del encabezado sin cifrar."
                )
        elif keychains is None:
            flight.parse_notes.append(
                f"Log DJI versión {log.version} (cifrado AES-256). Configurá DJI_API_KEY en .env "
                "para descifrar telemetría cuadro a cuadro (batería, satélites y trayectoria completa). "
                "Por ahora se importó el resumen del encabezado."
            )

    if log.version < 13 or keychains is not None:
        try:
            frames = log.frames(keychains=keychains) if log.version >= 13 else log.frames()
            warnings_seen: set[str] = set()
            for fr in frames:
                osd = fr.osd
                bat = fr.battery
                custom = fr.custom
                app_msg = fr.app

                lat = float(getattr(osd, "latitude", 0.0) or 0.0)
                lon = float(getattr(osd, "longitude", 0.0) or 0.0)
                height = float(getattr(osd, "height", 0.0) or 0.0)
                alt_abs = float(getattr(osd, "altitude", 0.0) or 0.0)
                fly_time = float(getattr(osd, "fly_time", 0.0) or 0.0)
                h_speed = float(getattr(osd, "h_speed", 0.0) or 0.0)
                z_speed = float(getattr(osd, "z_speed", 0.0) or 0.0)
                sats = getattr(osd, "gps_num", None)
                charge = getattr(bat, "charge_level", None)
                volt = getattr(bat, "voltage", None)

                dt = getattr(custom, "date_time", None)
                if isinstance(dt, datetime):
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    ts_iso = dt.isoformat()
                    if flight.start_time is None:
                        flight.start_time = dt
                    flight.end_time = dt
                elif flight.start_time is not None:
                    ts_iso = (flight.start_time + timedelta(seconds=fly_time)).isoformat()
                else:
                    ts_iso = ""

                flight.track_points.append(
                    TrackPoint(
                        timestamp=ts_iso,
                        elapsed_s=round(fly_time, 2),
                        lat=lat,
                        lon=lon,
                        altitude_m=round(height, 2),
                        abs_altitude_m=round(alt_abs, 2) if alt_abs else None,
                        speed_ms=round(abs(h_speed), 2),
                        v_speed_ms=round(z_speed, 2),
                        battery_pct=int(charge) if charge is not None else None,
                        satellites=int(sats) if sats is not None else None,
                        voltage_v=round(float(volt), 2) if volt else None,
                    )
                )

                for msg_field in ("warn", "tip"):
                    msg = (getattr(app_msg, msg_field, None) or "").strip()
                    if msg and msg not in warnings_seen:
                        warnings_seen.add(msg)
                        flight.app_warnings.append(msg)
        except Exception as exc:
            flight.parse_notes.append(f"Error al decodificar frames del log DJI: {exc}")

    return _finalize_from_track(flight)


_SRT_TIME_RE = re.compile(r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
_SRT_LAT_RE = re.compile(r"\[latitude\s*:\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)
_SRT_LON_RE = re.compile(r"\[longitude\s*:\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)
_SRT_REL_ALT_RE = re.compile(r"\[rel_alt\s*:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
_SRT_ABS_ALT_RE = re.compile(r"abs_alt\s*:\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)
_SRT_ALT_SIMPLE_RE = re.compile(r"\[altitude\s*:\s*([+-]?\d+(?:\.\d+)?)\]", re.IGNORECASE)


def parse_dji_srt(data: bytes, filename: str) -> ParsedFlight:
    """Parse DJI Air 3S video .SRT subtitle telemetry file."""
    text = data.decode("utf-8", errors="ignore")
    blocks = re.split(r"\r?\n\r?\n+", text.strip())

    flight = ParsedFlight(
        source_format="dji_srt",
        source_filename=filename,
        file_hash=sha256_bytes(data),
        aircraft_model="DJI Air 3S",
        aircraft_name="DJI Air 3S",
        rc_model="DJI RC 2",
    )

    prev_pt: tuple[datetime, float, float, float] | None = None
    first_dt: datetime | None = None

    for block in blocks:
        lat_m = _SRT_LAT_RE.search(block)
        lon_m = _SRT_LON_RE.search(block)
        if not (lat_m and lon_m):
            continue

        lat = float(lat_m.group(1))
        lon = float(lon_m.group(1))
        rel_m = _SRT_REL_ALT_RE.search(block) or _SRT_ALT_SIMPLE_RE.search(block)
        abs_m = _SRT_ABS_ALT_RE.search(block)
        rel_alt = float(rel_m.group(1)) if rel_m else 0.0
        abs_alt = float(abs_m.group(1)) if abs_m else None

        dt_m = _SRT_TIME_RE.search(block)
        dt = None
        if dt_m:
            raw_ts = dt_m.group(1).strip()
            for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
                try:
                    dt = datetime.strptime(raw_ts, fmt).replace(tzinfo=timezone.utc)
                    break
                except ValueError:
                    continue

        if dt and first_dt is None:
            first_dt = dt
            flight.start_time = dt
        if dt:
            flight.end_time = dt

        elapsed_s = (dt - first_dt).total_seconds() if (dt and first_dt) else float(len(flight.track_points))

        speed_ms = 0.0
        v_speed_ms = 0.0
        if prev_pt and dt:
            dt_s = (dt - prev_pt[0]).total_seconds()
            if dt_s > 0.05:
                d_m = haversine_m(prev_pt[1], prev_pt[2], lat, lon)
                speed_ms = min(d_m / dt_s, 35.0)
                v_speed_ms = (rel_alt - prev_pt[3]) / dt_s
        if dt:
            prev_pt = (dt, lat, lon, rel_alt)

        flight.track_points.append(
            TrackPoint(
                timestamp=dt.isoformat() if dt else "",
                elapsed_s=round(elapsed_s, 2),
                lat=lat,
                lon=lon,
                altitude_m=round(rel_alt, 2),
                abs_altitude_m=round(abs_alt, 2) if abs_alt is not None else None,
                speed_ms=round(speed_ms, 2),
                v_speed_ms=round(v_speed_ms, 2),
            )
        )

    if not flight.track_points:
        raise ValueError("El archivo .SRT no contiene telemetría GPS válida de DJI.")

    flight.parse_notes.append(
        "Telemetría extraída desde archivo .SRT de video del DJI Air 3S "
        "(los archivos .SRT no incluyen % de batería ni cantidad de satélites; "
        "podés completarlos o importar el log FlightRecord_*.txt del RC 2)."
    )
    return _finalize_from_track(flight)


def _pick_col(row: dict[str, str], candidates: tuple[str, ...]) -> str | None:
    lower_map = {k.strip().lower(): v for k, v in row.items() if k}
    for cand in candidates:
        if cand in lower_map and lower_map[cand] not in (None, ""):
            return lower_map[cand].strip()
    return None


def _to_float(val: str | None) -> float | None:
    if val is None:
        return None
    try:
        f = float(val.replace(",", "."))
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def parse_dji_csv(data: bytes, filename: str) -> ParsedFlight:
    """Parse DJI CSV telemetry (AirData UAV, PhantomHelp, pydjirecord --csv, or custom)."""
    text = data.decode("utf-8-sig", errors="ignore")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("El archivo CSV está vacío o no tiene encabezados.")

    flight = ParsedFlight(
        source_format="dji_csv",
        source_filename=filename,
        file_hash=sha256_bytes(data),
        aircraft_model="DJI Air 3S",
        aircraft_name="DJI Air 3S",
        rc_model="DJI RC 2",
    )

    first_dt: datetime | None = None
    for idx, row in enumerate(reader):
        lat = _to_float(_pick_col(row, ("osd.latitude", "latitude", "lat", "gps_lat")))
        lon = _to_float(_pick_col(row, ("osd.longitude", "longitude", "lon", "lng", "gps_lon")))
        if lat is None or lon is None:
            continue

        alt = _to_float(
            _pick_col(
                row,
                (
                    "osd.height [m]",
                    "osd.height",
                    "height_above_takeoff(m)",
                    "altitude_m",
                    "altitude",
                    "height",
                    "rel_alt",
                ),
            )
        )
        if alt is None:
            alt_ft = _to_float(_pick_col(row, ("height_above_takeoff(feet)", "osd.height [ft]")))
            alt = alt_ft * 0.3048 if alt_ft is not None else 0.0

        abs_alt = _to_float(_pick_col(row, ("osd.altitude [m]", "osd.altitude", "abs_alt")))

        speed = _to_float(
            _pick_col(row, ("osd.hspeed [m/s]", "osd.hspeed", "speed(m/s)", "speed_ms", "speed"))
        )
        if speed is None:
            speed_mph = _to_float(_pick_col(row, ("speed(mph)", "osd.hspeed [mph]")))
            speed = speed_mph * 0.44704 if speed_mph is not None else 0.0

        v_speed = _to_float(_pick_col(row, ("osd.zspeed [m/s]", "osd.zspeed", "v_speed_ms"))) or 0.0

        bat = _to_float(
            _pick_col(
                row,
                (
                    "battery.chargelevel",
                    "battery_percent",
                    "battery_pct",
                    "battery",
                    "battery.charge_level",
                ),
            )
        )
        volt = _to_float(_pick_col(row, ("battery.voltage [v]", "battery.voltage", "voltage_v", "voltage")))
        sats = _to_float(_pick_col(row, ("osd.gpsnum", "satellites", "gps_num", "osd.gps_num")))

        elapsed = _to_float(
            _pick_col(row, ("osd.flytime [s]", "osd.flytime", "time(millisecond)", "elapsed_s"))
        )
        if elapsed is not None and elapsed > 100_000:
            elapsed = elapsed / 1000.0

        raw_ts = _pick_col(row, ("custom.datetime", "datetime(utc)", "timestamp", "datetime", "time"))
        dt = None
        if raw_ts:
            cleaned = raw_ts.replace("Z", "+00:00")
            try:
                dt = datetime.fromisoformat(cleaned)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except ValueError:
                for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
                    try:
                        dt = datetime.strptime(raw_ts, fmt).replace(tzinfo=timezone.utc)
                        break
                    except ValueError:
                        continue

        if dt and first_dt is None:
            first_dt = dt
            flight.start_time = dt
        if dt:
            flight.end_time = dt

        if elapsed is None:
            elapsed = (dt - first_dt).total_seconds() if (dt and first_dt) else float(idx)

        flight.track_points.append(
            TrackPoint(
                timestamp=dt.isoformat() if dt else "",
                elapsed_s=round(elapsed, 2),
                lat=lat,
                lon=lon,
                altitude_m=round(alt, 2),
                abs_altitude_m=round(abs_alt, 2) if abs_alt is not None else None,
                speed_ms=round(abs(speed), 2),
                v_speed_ms=round(v_speed, 2),
                battery_pct=int(round(bat)) if bat is not None else None,
                satellites=int(round(sats)) if sats is not None else None,
                voltage_v=round(volt, 2) if volt is not None else None,
            )
        )

    if not flight.track_points:
        raise ValueError("No se encontraron filas con coordenadas GPS válidas en el CSV.")

    return _finalize_from_track(flight)


def parse_flight_file(
    data: bytes,
    filename: str,
    api_key: str | None = None,
) -> ParsedFlight:
    """Dispatch telemetry parsing by extension (.txt, .srt, .csv)."""
    ext = Path(filename).suffix.lower()
    if ext == ".txt":
        return parse_dji_txt_log(data, filename, api_key=api_key)
    if ext == ".srt":
        return parse_dji_srt(data, filename)
    if ext == ".csv":
        return parse_dji_csv(data, filename)
    raise ValueError(
        f"Formato no soportado '{ext}'. Usá logs DJI .txt (RC 2), subtítulos .srt (Air 3S) o .csv."
    )


def _dms_to_deg(dms: Any, ref: str) -> float | None:
    try:
        d = float(dms[0])
        m = float(dms[1])
        s = float(dms[2])
        deg = d + (m / 60.0) + (s / 3600.0)
        if ref in ("S", "W"):
            deg = -deg
        return round(deg, 7)
    except Exception:
        return None


def extract_image_metadata(data: bytes) -> dict[str, Any]:
    """Extract GPS, altitude, camera model, timestamp, and DJI XMP tags from aerial images."""
    meta: dict[str, Any] = {
        "lat": None,
        "lon": None,
        "altitude_m": None,
        "abs_altitude_m": None,
        "gimbal_pitch_deg": None,
        "flight_yaw_deg": None,
        "captured_at": None,
        "camera_model": None,
        "width": None,
        "height": None,
    }

    try:
        with Image.open(io.BytesIO(data)) as img:
            meta["width"], meta["height"] = img.size
            exif = img.getexif()
            if exif:
                tag_map = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
                model = tag_map.get("Model")
                if model:
                    meta["camera_model"] = str(model).strip()

                dt_raw = tag_map.get("DateTimeOriginal") or tag_map.get("DateTime")
                if dt_raw:
                    try:
                        dt = datetime.strptime(str(dt_raw).strip(), "%Y:%m:%d %H:%M:%S")
                        meta["captured_at"] = dt.replace(tzinfo=timezone.utc).isoformat()
                    except ValueError:
                        pass

                # GPS IFD (0x8825)
                try:
                    gps_ifd = exif.get_ifd(0x8825)
                except Exception:
                    gps_ifd = {}

                if gps_ifd:
                    gps_tags = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
                    if "GPSLatitude" in gps_tags and "GPSLatitudeRef" in gps_tags:
                        meta["lat"] = _dms_to_deg(
                            gps_tags["GPSLatitude"], str(gps_tags["GPSLatitudeRef"])
                        )
                    if "GPSLongitude" in gps_tags and "GPSLongitudeRef" in gps_tags:
                        meta["lon"] = _dms_to_deg(
                            gps_tags["GPSLongitude"], str(gps_tags["GPSLongitudeRef"])
                        )
                    if "GPSAltitude" in gps_tags:
                        try:
                            alt_val = float(gps_tags["GPSAltitude"])
                            if gps_tags.get("GPSAltitudeRef") in (1, b"\x01"):
                                alt_val = -alt_val
                            meta["abs_altitude_m"] = round(alt_val, 2)
                        except Exception:
                            pass
    except Exception:
        pass

    # Parse embedded DJI XMP block (present in Air 3S JPEG files)
    xmp_start = data.find(b"<x:xmpmeta")
    xmp_end = data.find(b"</x:xmpmeta>")
    if xmp_start != -1 and xmp_end != -1:
        xmp_text = data[xmp_start : xmp_end + 12].decode("utf-8", errors="ignore")
        xmp_patterns = {
            "altitude_m": r'drone-dji:RelativeAltitude="([+-]?\d+(?:\.\d+)?)"',
            "abs_altitude_m": r'drone-dji:AbsoluteAltitude="([+-]?\d+(?:\.\d+)?)"',
            "gimbal_pitch_deg": r'drone-dji:GimbalPitchDegree="([+-]?\d+(?:\.\d+)?)"',
            "flight_yaw_deg": r'drone-dji:FlightYawDegree="([+-]?\d+(?:\.\d+)?)"',
            "lat": r'drone-dji:GpsLatitude="([+-]?\d+(?:\.\d+)?)"',
            "lon": r'drone-dji:GpsLongitude="([+-]?\d+(?:\.\d+)?)"',
        }
        for key, pattern in xmp_patterns.items():
            m = re.search(pattern, xmp_text)
            if m:
                try:
                    val = float(m.group(1))
                    if meta[key] is None or key == "altitude_m":
                        meta[key] = round(val, 7 if key in ("lat", "lon") else 2)
                except ValueError:
                    pass

    return meta
