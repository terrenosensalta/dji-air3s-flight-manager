"""FastAPI backend for DJI Air 3S & RC 2 Flight Manager."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.config import BASE_DIR, settings
from app.database import get_db, init_db
from app.models import AerialImage, Finding, Flight, NotificationLog
from app.schemas import (
    DeviceSyncRequest,
    FindingCreate,
    FindingUpdate,
    FlightManualCreate,
    FlightUpdate,
)
from app.services.device_sync import (
    detect_connected_devices,
    device_to_dict,
    sync_from_folder,
    sync_rc2_via_libmtp,
)
from app.services.kp_service import classify_kp, get_kp_for_timestamp, kp_to_dict
from app.services.notifier import dispatch_finding_notifications
from app.services.report_generator import (
    generate_flight_csv,
    generate_flight_geojson,
    generate_flight_pdf,
)
from app.services.telemetry_parser import (
    ParsedFlight,
    extract_image_metadata,
    parse_flight_file,
)

init_db()

app = FastAPI(
    title="DJI Air 3S & RC 2 Flight Manager",
    description="Recopilación de telemetría, índice KP, novedades con imágenes aéreas e informes de vuelo.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = BASE_DIR / "app" / "static"
TEMPLATES_DIR = BASE_DIR / "app" / "templates"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)


def _serialize_image(img: AerialImage) -> dict[str, Any]:
    return {
        "id": img.id,
        "flight_id": img.flight_id,
        "finding_id": img.finding_id,
        "filename": img.filename,
        "stored_path": img.stored_path,
        "url": f"/media/{Path(img.stored_path).name}",
        "caption": img.caption,
        "lat": img.lat,
        "lon": img.lon,
        "altitude_m": img.altitude_m,
        "abs_altitude_m": img.abs_altitude_m,
        "gimbal_pitch_deg": img.gimbal_pitch_deg,
        "camera_model": img.camera_model,
        "captured_at": img.captured_at,
        "uploaded_at": img.uploaded_at.isoformat() if img.uploaded_at else None,
    }


def _serialize_finding(f: Finding) -> dict[str, Any]:
    return {
        "id": f.id,
        "flight_id": f.flight_id,
        "title": f.title,
        "category": f.category,
        "severity": f.severity,
        "status": f.status,
        "description": f.description,
        "is_auto_detected": f.is_auto_detected,
        "lat": f.lat,
        "lon": f.lon,
        "altitude_m": f.altitude_m,
        "detected_at": f.detected_at.isoformat() if f.detected_at else None,
        "notified": f.notified,
        "images": [_serialize_image(i) for i in (f.images or [])],
        "notifications": [
            {
                "id": n.id,
                "channel": n.channel,
                "status": n.status,
                "detail": n.detail,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in (f.notifications or [])
        ],
    }


def _serialize_flight(flight: Flight, include_track: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": flight.id,
        "title": flight.title,
        "pilot_name": flight.pilot_name,
        "location_name": flight.location_name,
        "notes": flight.notes,
        "source_format": flight.source_format,
        "source_filename": flight.source_filename,
        "aircraft_model": flight.aircraft_model,
        "aircraft_name": flight.aircraft_name,
        "aircraft_sn": flight.aircraft_sn,
        "rc_model": flight.rc_model,
        "rc_sn": flight.rc_sn,
        "battery_sn": flight.battery_sn,
        "app_version": flight.app_version,
        "start_time": flight.start_time.isoformat() if flight.start_time else None,
        "end_time": flight.end_time.isoformat() if flight.end_time else None,
        "duration_seconds": round(flight.duration_seconds or 0.0, 1),
        "max_altitude_m": round(flight.max_altitude_m or 0.0, 2),
        "avg_altitude_m": round(flight.avg_altitude_m or 0.0, 2),
        "takeoff_altitude_m": flight.takeoff_altitude_m,
        "total_distance_m": round(flight.total_distance_m or 0.0, 1),
        "max_distance_from_home_m": round(flight.max_distance_from_home_m or 0.0, 1),
        "max_speed_ms": round(flight.max_speed_ms or 0.0, 2),
        "avg_speed_ms": round(flight.avg_speed_ms or 0.0, 2),
        "max_vertical_speed_ms": round(flight.max_vertical_speed_ms or 0.0, 2),
        "battery_start_pct": flight.battery_start_pct,
        "battery_end_pct": flight.battery_end_pct,
        "battery_min_voltage_v": flight.battery_min_voltage_v,
        "satellites_min": flight.satellites_min,
        "satellites_avg": flight.satellites_avg,
        "satellites_max": flight.satellites_max,
        "kp_index": flight.kp_index,
        "kp_level": flight.kp_level,
        "kp_source": flight.kp_source,
        "flight_type": flight.flight_type,
        "takeoff_lat": flight.takeoff_lat,
        "takeoff_lon": flight.takeoff_lon,
        "landing_lat": flight.landing_lat,
        "landing_lon": flight.landing_lon,
        "parse_notes": json.loads(flight.parse_notes_json or "[]"),
        "created_at": flight.created_at.isoformat() if flight.created_at else None,
        "findings_count": len(flight.findings or []),
        "images_count": len(flight.images or []),
    }
    if include_track:
        data["track"] = json.loads(flight.track_json or "[]")
        data["findings"] = [_serialize_finding(f) for f in (flight.findings or [])]
        data["images"] = [_serialize_image(i) for i in (flight.images or [])]
    return data


def _load_flight_or_404(db: Session, flight_id: int) -> Flight:
    stmt = (
        select(Flight)
        .where(Flight.id == flight_id)
        .options(
            selectinload(Flight.findings).selectinload(Finding.images),
            selectinload(Flight.findings).selectinload(Finding.notifications),
            selectinload(Flight.images),
        )
    )
    flight = db.execute(stmt).scalar_one_or_none()
    if not flight:
        raise HTTPException(status_code=404, detail=f"Vuelo #{flight_id} no encontrado.")
    return flight


def _create_auto_findings(db: Session, flight: Flight, parsed: ParsedFlight) -> list[Finding]:
    """Detect technical telemetry anomalies automatically and register findings."""
    auto_items: list[dict[str, Any]] = []

    if (
        flight.battery_end_pct is not None
        and flight.battery_end_pct <= settings.alert_min_battery_end
    ):
        auto_items.append(
            {
                "title": f"Batería final baja ({flight.battery_end_pct}%)",
                "category": "Técnica",
                "severity": "alta" if flight.battery_end_pct <= 12 else "media",
                "description": (
                    f"El vuelo finalizó con {flight.battery_end_pct}% de batería "
                    f"(umbral configurado: {settings.alert_min_battery_end}%)."
                ),
                "lat": flight.landing_lat or flight.takeoff_lat,
                "lon": flight.landing_lon or flight.takeoff_lon,
            }
        )

    if (
        flight.satellites_min is not None
        and flight.satellites_min < settings.alert_min_satellites
    ):
        auto_items.append(
            {
                "title": f"Recepción GNSS baja (mín. {flight.satellites_min} satélites)",
                "category": "GNSS / Seguridad",
                "severity": "alta" if flight.satellites_min < 7 else "media",
                "description": (
                    f"Se registró un mínimo de {flight.satellites_min} satélites "
                    f"(promedio {flight.satellites_avg}). Umbral mínimo: {settings.alert_min_satellites}."
                ),
                "lat": flight.takeoff_lat,
                "lon": flight.takeoff_lon,
            }
        )

    if flight.kp_index is not None and flight.kp_index >= settings.alert_max_kp_index:
        auto_items.append(
            {
                "title": f"Índice geomagnético KP elevado ({flight.kp_index})",
                "category": "Clima Espacial",
                "severity": "critica" if flight.kp_index >= 7.0 else "alta",
                "description": (
                    f"Actividad geomagnética elevada durante el vuelo: KP {flight.kp_index} "
                    f"({flight.kp_level}). Riesgo de interferencia GNSS/brújula."
                ),
                "lat": flight.takeoff_lat,
                "lon": flight.takeoff_lon,
            }
        )

    if flight.max_altitude_m and flight.max_altitude_m > settings.alert_max_altitude_m:
        auto_items.append(
            {
                "title": f"Altura máxima superior a {settings.alert_max_altitude_m:.0f} m ({flight.max_altitude_m:.1f} m)",
                "category": "Regulatoria",
                "severity": "media",
                "description": (
                    f"La aeronave alcanzó {flight.max_altitude_m:.1f} m AGL, superando el "
                    f"límite de referencia configurado ({settings.alert_max_altitude_m:.0f} m)."
                ),
                "lat": flight.takeoff_lat,
                "lon": flight.takeoff_lon,
            }
        )

    for warn in parsed.app_warnings[:5]:
        auto_items.append(
            {
                "title": f"Aviso DJI Fly: {warn[:140]}",
                "category": "Telemetría DJI",
                "severity": "media",
                "description": f"Advertencia registrada por el control DJI RC 2: {warn}",
                "lat": flight.takeoff_lat,
                "lon": flight.takeoff_lon,
            }
        )

    created: list[Finding] = []
    for item in auto_items:
        finding = Finding(
            flight_id=flight.id,
            title=item["title"],
            category=item["category"],
            severity=item["severity"],
            description=item["description"],
            is_auto_detected=True,
            lat=item.get("lat"),
            lon=item.get("lon"),
            notified=True,
        )
        db.add(finding)
        db.flush()
        db.add(
            NotificationLog(
                finding_id=finding.id,
                channel="in_app",
                status="sent",
                detail="Alerta automática detectada al procesar la telemetría del vuelo.",
            )
        )
        created.append(finding)

    return created


def _persist_parsed_flight(
    db: Session,
    parsed: ParsedFlight,
    title: str | None = None,
    pilot_name: str | None = None,
    location_name: str | None = None,
    notes: str | None = None,
    kp_override: float | None = None,
) -> Flight:
    if kp_override is not None:
        kp_level, _, _ = classify_kp(kp_override)
        kp_val, kp_src = round(kp_override, 2), "Manual"
    else:
        kp_reading = get_kp_for_timestamp(parsed.start_time)
        kp_val = kp_reading.kp_index
        kp_level = kp_reading.level
        kp_src = kp_reading.source

    default_title = title or (
        f"Vuelo {parsed.start_time.strftime('%Y-%m-%d %H:%M')}"
        if parsed.start_time
        else Path(parsed.source_filename).stem
    )

    flight = Flight(
        title=default_title,
        pilot_name=pilot_name,
        location_name=location_name,
        notes=notes,
        source_format=parsed.source_format,
        source_filename=parsed.source_filename,
        file_hash=parsed.file_hash,
        aircraft_model=parsed.aircraft_model,
        aircraft_name=parsed.aircraft_name,
        aircraft_sn=parsed.aircraft_sn,
        rc_model=parsed.rc_model,
        rc_sn=parsed.rc_sn,
        battery_sn=parsed.battery_sn,
        app_version=parsed.app_version,
        start_time=parsed.start_time,
        end_time=parsed.end_time,
        duration_seconds=parsed.duration_seconds,
        max_altitude_m=parsed.max_altitude_m,
        avg_altitude_m=parsed.avg_altitude_m,
        takeoff_altitude_m=parsed.takeoff_altitude_m,
        total_distance_m=parsed.total_distance_m,
        max_distance_from_home_m=parsed.max_distance_from_home_m,
        max_speed_ms=parsed.max_speed_ms,
        avg_speed_ms=parsed.avg_speed_ms,
        max_vertical_speed_ms=parsed.max_vertical_speed_ms,
        battery_start_pct=parsed.battery_start_pct,
        battery_end_pct=parsed.battery_end_pct,
        battery_min_voltage_v=parsed.battery_min_voltage_v,
        satellites_min=parsed.satellites_min,
        satellites_avg=parsed.satellites_avg,
        satellites_max=parsed.satellites_max,
        kp_index=kp_val,
        kp_level=kp_level,
        kp_source=kp_src,
        flight_type=parsed.flight_type,
        takeoff_lat=parsed.takeoff_lat,
        takeoff_lon=parsed.takeoff_lon,
        landing_lat=parsed.landing_lat,
        landing_lon=parsed.landing_lon,
        track_json=json.dumps([asdict(p) for p in parsed.track_points]),
        parse_notes_json=json.dumps(parsed.parse_notes),
    )
    db.add(flight)
    db.flush()
    _create_auto_findings(db, flight, parsed)
    db.commit()
    return _load_flight_or_404(db, flight.id)


def _save_aerial_image(
    db: Session,
    flight_id: int,
    filename: str,
    raw_bytes: bytes,
    caption: str | None = None,
    finding_id: int | None = None,
) -> AerialImage:
    ext = Path(filename).suffix.lower() or ".jpg"
    unique_name = f"flight{flight_id}_{uuid.uuid4().hex[:10]}{ext}"
    dest = settings.media_dir / unique_name
    dest.write_bytes(raw_bytes)

    meta = extract_image_metadata(raw_bytes)
    img = AerialImage(
        flight_id=flight_id,
        finding_id=finding_id,
        filename=filename,
        stored_path=str(dest),
        caption=caption,
        lat=meta["lat"],
        lon=meta["lon"],
        altitude_m=meta["altitude_m"],
        abs_altitude_m=meta["abs_altitude_m"],
        gimbal_pitch_deg=meta["gimbal_pitch_deg"],
        camera_model=meta["camera_model"] or "DJI Air 3S",
        captured_at=meta["captured_at"],
    )
    db.add(img)
    db.flush()
    return img


# ---------------------------------------------------------------------------
# Frontend & Media Routes
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def serve_index() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>DJI Air 3S & RC 2 Flight Manager</h1>", status_code=200)
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/media/{filename}")
def serve_media(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    path = settings.media_dir / safe_name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Imagen no encontrada.")
    return FileResponse(path)


# ---------------------------------------------------------------------------
# System, KP Index, and USB/MTP Device Sync
# ---------------------------------------------------------------------------


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "aircraft_default": "DJI Air 3S",
        "controller_default": "DJI RC 2",
        "dji_api_key_configured": bool(settings.dji_api_key),
        "channels": {
            "in_app": True,
            "webhook": bool(settings.webhook_url),
            "telegram": bool(settings.telegram_bot_token and settings.telegram_chat_id),
            "email_smtp": bool(settings.smtp_host and settings.smtp_to),
        },
    }


@app.get("/api/kp/current")
def get_current_kp() -> dict[str, Any]:
    return kp_to_dict(get_kp_for_timestamp(datetime.now(timezone.utc)))


@app.get("/api/devices")
def list_devices() -> dict[str, Any]:
    devices = detect_connected_devices()
    return {
        "devices": [device_to_dict(d) for d in devices],
        "rc2_expected_path": "Internal shared storage/Android/data/dji.go.v5/files/FlightRecord",
        "air3s_expected_path": "DCIM/DJI_001/",
    }


@app.post("/api/devices/sync")
def sync_device(payload: DeviceSyncRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    if payload.mode == "mtp":
        sync_res = sync_rc2_via_libmtp(settings.logs_dir)
    else:
        if not payload.source_path:
            raise HTTPException(
                status_code=400,
                detail="Indicá source_path para sincronizar desde una carpeta o unidad montada.",
            )
        sync_res = sync_from_folder(payload.source_path, settings.logs_dir, settings.media_dir)

    imported_flights: list[dict[str, Any]] = []
    parse_errors: list[str] = list(sync_res.errors)

    for log_path in sync_res.copied_logs:
        try:
            raw = log_path.read_bytes()
            parsed = parse_flight_file(raw, log_path.name, api_key=payload.dji_api_key)
            existing = db.execute(
                select(Flight).where(Flight.file_hash == parsed.file_hash)
            ).scalar_one_or_none()
            if existing:
                continue
            flight = _persist_parsed_flight(
                db,
                parsed,
                pilot_name=payload.pilot_name,
                location_name=payload.location_name,
            )
            imported_flights.append(_serialize_flight(flight, include_track=False))
        except Exception as exc:
            parse_errors.append(f"{log_path.name}: {exc}")

    return {
        "ok": True,
        "device": sync_res.device_label,
        "copied_logs": len(sync_res.copied_logs),
        "copied_images": len(sync_res.copied_images),
        "skipped_existing": sync_res.skipped_existing,
        "imported_flights": imported_flights,
        "errors": parse_errors,
    }


# ---------------------------------------------------------------------------
# Flights CRUD & Telemetry Import
# ---------------------------------------------------------------------------


@app.get("/api/flights")
def list_flights(
    flight_type: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = (
        select(Flight)
        .options(selectinload(Flight.findings), selectinload(Flight.images))
        .order_by(desc(Flight.start_time), desc(Flight.id))
    )
    if flight_type:
        stmt = stmt.where(Flight.flight_type == flight_type)
    flights = db.execute(stmt).scalars().all()
    items = [_serialize_flight(f, include_track=False) for f in flights]

    total_time_s = sum(f.duration_seconds or 0.0 for f in flights)
    total_dist_m = sum(f.total_distance_m or 0.0 for f in flights)
    total_findings = sum(len(f.findings or []) for f in flights)
    max_alt = max((f.max_altitude_m or 0.0 for f in flights), default=0.0)

    return {
        "flights": items,
        "summary": {
            "total_flights": len(flights),
            "total_duration_seconds": round(total_time_s, 1),
            "total_distance_m": round(total_dist_m, 1),
            "max_altitude_m": round(max_alt, 1),
            "total_findings": total_findings,
        },
    }


@app.post("/api/flights/import")
async def import_flight(
    log_file: UploadFile = File(...),
    title: str | None = Form(default=None),
    pilot_name: str | None = Form(default=None),
    location_name: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    kp_index: float | None = Form(default=None),
    dji_api_key: str | None = Form(default=None),
    images: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    raw = await log_file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="El archivo de telemetría está vacío.")

    try:
        parsed = parse_flight_file(raw, log_file.filename or "flight.txt", api_key=dji_api_key)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo procesar el log: {exc}") from exc

    # Save raw log copy for archival
    (settings.logs_dir / f"{parsed.file_hash[:10]}_{Path(log_file.filename or 'flight.txt').name}").write_bytes(raw)

    flight = _persist_parsed_flight(
        db,
        parsed,
        title=title,
        pilot_name=pilot_name,
        location_name=location_name,
        notes=notes,
        kp_override=kp_index,
    )

    for up_img in images:
        img_bytes = await up_img.read()
        if img_bytes:
            _save_aerial_image(db, flight.id, up_img.filename or "aerial.jpg", img_bytes)
    if images:
        db.commit()
        flight = _load_flight_or_404(db, flight.id)

    return {"ok": True, "flight": _serialize_flight(flight)}


@app.post("/api/flights/manual")
def create_manual_flight(payload: FlightManualCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    if payload.kp_index is not None:
        kp_val = payload.kp_index
        kp_level, _, _ = classify_kp(kp_val)
        kp_src = "Manual"
    else:
        kp_r = get_kp_for_timestamp(payload.start_time)
        kp_val, kp_level, kp_src = kp_r.kp_index, kp_r.level, kp_r.source

    flight = Flight(
        title=payload.title,
        pilot_name=payload.pilot_name,
        location_name=payload.location_name,
        notes=payload.notes,
        source_format="manual",
        aircraft_model=payload.aircraft_model,
        aircraft_name=payload.aircraft_model,
        rc_model=payload.rc_model,
        start_time=payload.start_time or datetime.now(timezone.utc),
        end_time=payload.end_time,
        duration_seconds=payload.duration_seconds,
        max_altitude_m=payload.max_altitude_m,
        total_distance_m=payload.total_distance_m,
        max_speed_ms=payload.max_speed_ms,
        battery_start_pct=payload.battery_start_pct,
        battery_end_pct=payload.battery_end_pct,
        satellites_avg=payload.satellites_avg,
        kp_index=kp_val,
        kp_level=kp_level,
        kp_source=kp_src,
        flight_type=payload.flight_type,
        takeoff_lat=payload.takeoff_lat,
        takeoff_lon=payload.takeoff_lon,
    )
    db.add(flight)
    db.commit()
    flight = _load_flight_or_404(db, flight.id)
    return {"ok": True, "flight": _serialize_flight(flight)}


@app.get("/api/flights/{flight_id}")
def get_flight(flight_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    flight = _load_flight_or_404(db, flight_id)
    return {"flight": _serialize_flight(flight)}


@app.patch("/api/flights/{flight_id}")
def update_flight(
    flight_id: int,
    payload: FlightUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    flight = _load_flight_or_404(db, flight_id)
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(flight, k, v)
    if "kp_index" in updates and updates["kp_index"] is not None:
        flight.kp_level = classify_kp(updates["kp_index"])[0]
        flight.kp_source = "Manual"
    db.commit()
    flight = _load_flight_or_404(db, flight_id)
    return {"ok": True, "flight": _serialize_flight(flight)}


@app.delete("/api/flights/{flight_id}")
def delete_flight(flight_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    flight = _load_flight_or_404(db, flight_id)
    db.delete(flight)
    db.commit()
    return {"ok": True, "deleted_id": flight_id}


# ---------------------------------------------------------------------------
# Aerial Images & Findings (Novedades) + Notifications
# ---------------------------------------------------------------------------


@app.post("/api/flights/{flight_id}/images")
async def upload_flight_images(
    flight_id: int,
    files: list[UploadFile] = File(...),
    caption: str | None = Form(default=None),
    finding_id: int | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _load_flight_or_404(db, flight_id)
    saved: list[dict[str, Any]] = []
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        img = _save_aerial_image(
            db,
            flight_id=flight_id,
            filename=f.filename or "aerial.jpg",
            raw_bytes=raw,
            caption=caption,
            finding_id=finding_id,
        )
        saved.append(_serialize_image(img))
    db.commit()
    return {"ok": True, "images": saved}


@app.post("/api/flights/{flight_id}/findings")
async def create_finding(
    flight_id: int,
    title: str = Form(...),
    category: str = Form(default="Inspección"),
    severity: str = Form(default="media"),
    description: str | None = Form(default=None),
    lat: float | None = Form(default=None),
    lon: float | None = Form(default=None),
    altitude_m: float | None = Form(default=None),
    notify: bool = Form(default=True),
    image_ids: str = Form(default=""),
    images: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    flight = _load_flight_or_404(db, flight_id)

    finding = Finding(
        flight_id=flight.id,
        title=title.strip(),
        category=category.strip() or "Inspección",
        severity=severity if severity in ("baja", "media", "alta", "critica") else "media",
        description=description,
        is_auto_detected=False,
        lat=lat,
        lon=lon,
        altitude_m=altitude_m,
        notified=False,
    )
    db.add(finding)
    db.flush()

    attached_paths: list[Path] = []

    # Link existing aerial images if specified
    if image_ids.strip():
        for raw_id in image_ids.split(","):
            raw_id = raw_id.strip()
            if raw_id.isdigit():
                img_obj = db.get(AerialImage, int(raw_id))
                if img_obj and img_obj.flight_id == flight.id:
                    img_obj.finding_id = finding.id
                    attached_paths.append(Path(img_obj.stored_path))
                    if finding.lat is None and img_obj.lat is not None:
                        finding.lat = img_obj.lat
                        finding.lon = img_obj.lon

    # Save newly uploaded aerial images
    for up_img in images:
        raw = await up_img.read()
        if not raw:
            continue
        img_obj = _save_aerial_image(
            db,
            flight_id=flight.id,
            filename=up_img.filename or "novedad.jpg",
            raw_bytes=raw,
            caption=title,
            finding_id=finding.id,
        )
        attached_paths.append(Path(img_obj.stored_path))
        if finding.lat is None and img_obj.lat is not None:
            finding.lat = img_obj.lat
            finding.lon = img_obj.lon
            finding.altitude_m = finding.altitude_m or img_obj.altitude_m

    # Fallback coordinates to flight takeoff if still empty
    if finding.lat is None and flight.takeoff_lat is not None:
        finding.lat = flight.takeoff_lat
        finding.lon = flight.takeoff_lon

    db.commit()
    flight = _load_flight_or_404(db, flight.id)
    finding_obj = next(f for f in flight.findings if f.id == finding.id)

    dispatch_results = []
    if notify:
        dispatch_results = dispatch_finding_notifications(
            _serialize_flight(flight, include_track=False),
            _serialize_finding(finding_obj),
            image_paths=attached_paths,
        )
        finding_obj.notified = True
        for res in dispatch_results:
            db.add(
                NotificationLog(
                    finding_id=finding_obj.id,
                    channel=res.channel,
                    status=res.status,
                    detail=res.detail,
                )
            )
        db.commit()
        flight = _load_flight_or_404(db, flight.id)
        finding_obj = next(f for f in flight.findings if f.id == finding.id)

    return {
        "ok": True,
        "finding": _serialize_finding(finding_obj),
        "notifications_sent": [asdict(r) for r in dispatch_results],
    }


@app.patch("/api/findings/{finding_id}")
def update_finding(
    finding_id: int,
    payload: FindingUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    finding = db.get(Finding, finding_id)
    if not finding:
        raise HTTPException(status_code=404, detail="Novedad no encontrada.")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(finding, k, v)
    db.commit()
    db.refresh(finding)
    return {"ok": True, "finding": _serialize_finding(finding)}


@app.post("/api/findings/{finding_id}/notify")
def resend_finding_notification(finding_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    finding = db.get(Finding, finding_id)
    if not finding:
        raise HTTPException(status_code=404, detail="Novedad no encontrada.")
    flight = _load_flight_or_404(db, finding.flight_id)
    finding_obj = next(f for f in flight.findings if f.id == finding_id)
    img_paths = [Path(img.stored_path) for img in (finding_obj.images or [])]

    results = dispatch_finding_notifications(
        _serialize_flight(flight, include_track=False),
        _serialize_finding(finding_obj),
        image_paths=img_paths,
    )
    finding_obj.notified = True
    for r in results:
        db.add(
            NotificationLog(
                finding_id=finding_obj.id,
                channel=r.channel,
                status=r.status,
                detail=r.detail,
            )
        )
    db.commit()
    return {"ok": True, "results": [asdict(r) for r in results]}


@app.delete("/api/findings/{finding_id}")
def delete_finding(finding_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    finding = db.get(Finding, finding_id)
    if not finding:
        raise HTTPException(status_code=404, detail="Novedad no encontrada.")
    db.delete(finding)
    db.commit()
    return {"ok": True, "deleted_id": finding_id}


@app.get("/api/notifications")
def list_notifications(limit: int = 40, db: Session = Depends(get_db)) -> dict[str, Any]:
    stmt = (
        select(NotificationLog)
        .options(selectinload(NotificationLog.finding).selectinload(Finding.flight))
        .order_by(desc(NotificationLog.created_at))
        .limit(limit)
    )
    logs = db.execute(stmt).scalars().all()
    items = []
    for n in logs:
        items.append(
            {
                "id": n.id,
                "channel": n.channel,
                "status": n.status,
                "detail": n.detail,
                "created_at": n.created_at.isoformat() if n.created_at else None,
                "finding_id": n.finding_id,
                "finding_title": n.finding.title if n.finding else None,
                "finding_severity": n.finding.severity if n.finding else None,
                "flight_id": n.finding.flight_id if n.finding else None,
                "flight_title": n.finding.flight.title if (n.finding and n.finding.flight) else None,
            }
        )
    return {"notifications": items}


# ---------------------------------------------------------------------------
# Reports & Exports (PDF, HTML, GeoJSON, CSV)
# ---------------------------------------------------------------------------


@app.get("/api/flights/{flight_id}/report.pdf")
def download_pdf_report(flight_id: int, db: Session = Depends(get_db)) -> FileResponse:
    flight = _load_flight_or_404(db, flight_id)
    serialized = _serialize_flight(flight)
    pdf_path = settings.reports_dir / f"informe_vuelo_{flight_id}.pdf"
    generate_flight_pdf(serialized, pdf_path)
    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=f"informe_vuelo_{flight_id}_air3s.pdf",
    )


@app.get("/api/flights/{flight_id}/report.html", response_class=HTMLResponse)
def view_html_report(flight_id: int, db: Session = Depends(get_db)) -> HTMLResponse:
    flight = _load_flight_or_404(db, flight_id)
    serialized = _serialize_flight(flight)
    template = jinja_env.get_template("report.html")
    html = template.render(flight=serialized, generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    return HTMLResponse(html)


@app.get("/api/flights/{flight_id}/export.geojson")
def export_geojson(flight_id: int, db: Session = Depends(get_db)) -> JSONResponse:
    flight = _load_flight_or_404(db, flight_id)
    geojson = generate_flight_geojson(_serialize_flight(flight))
    return JSONResponse(
        content=geojson,
        headers={"Content-Disposition": f'attachment; filename="vuelo_{flight_id}_air3s.geojson"'},
    )


@app.get("/api/flights/{flight_id}/export.csv")
def export_csv(flight_id: int, db: Session = Depends(get_db)) -> PlainTextResponse:
    flight = _load_flight_or_404(db, flight_id)
    csv_text = generate_flight_csv(_serialize_flight(flight))
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="vuelo_{flight_id}_air3s.csv"'},
    )


# ---------------------------------------------------------------------------
# Multi-Operator Flight Monitoring Center
# ---------------------------------------------------------------------------

OPERATOR_PALETTE = [
    "#0284c7",  # Sky blue
    "#059669",  # Emerald
    "#d97706",  # Amber
    "#dc2626",  # Red
    "#0891b2",  # Cyan
    "#4f46e5",  # Indigo
    "#be123c",  # Rose
    "#65a30d",  # Lime
]

SEVERITY_RANK = {"critica": 0, "alta": 1, "media": 2, "baja": 3}


@app.get("/monitoreo", response_class=HTMLResponse)
@app.get("/monitoring", response_class=HTMLResponse)
def serve_monitoring() -> HTMLResponse:
    page_path = STATIC_DIR / "monitoring.html"
    if not page_path.exists():
        raise HTTPException(status_code=404, detail="Panel de monitoreo no encontrado.")
    return HTMLResponse(page_path.read_text(encoding="utf-8"))


@app.get("/api/monitoring/overview")
def monitoring_overview(
    pilot_name: str | None = Query(default=None),
    flight_type: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    status: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Consolidated multi-operator telemetry, map tracks, operator KPIs, and active findings."""
    all_flights = (
        db.execute(
            select(Flight)
            .options(
                selectinload(Flight.findings).selectinload(Finding.images),
                selectinload(Flight.images),
            )
            .order_by(desc(Flight.start_time), desc(Flight.id))
        )
        .scalars()
        .all()
    )

    # Consistent color assignment across all known operators
    all_operator_names = sorted(
        {(f.pilot_name or "Sin asignar").strip() or "Sin asignar" for f in all_flights}
    )
    op_colors = {
        name: OPERATOR_PALETTE[idx % len(OPERATOR_PALETTE)]
        for idx, name in enumerate(all_operator_names)
    }

    # Apply flight-level filters
    filtered_flights: list[Flight] = []
    for f in all_flights:
        op_name = (f.pilot_name or "Sin asignar").strip() or "Sin asignar"
        if pilot_name and op_name != pilot_name:
            continue
        if flight_type and f.flight_type != flight_type:
            continue
        filtered_flights.append(f)

    # Aggregate operator stats
    op_buckets: dict[str, dict[str, Any]] = {}
    map_flights: list[dict[str, Any]] = []
    findings_feed: list[dict[str, Any]] = []
    type_counts = {"lineal": 0, "orbital": 0, "grilla": 0, "estacionario": 0}
    sev_counts = {"critica": 0, "alta": 0, "media": 0, "baja": 0}
    day_buckets: dict[str, dict[str, int]] = {}

    bat_ends: list[int] = []
    sat_avgs: list[float] = []
    total_images = 0

    for f in filtered_flights:
        op_name = (f.pilot_name or "Sin asignar").strip() or "Sin asignar"
        color = op_colors.get(op_name, "#0284c7")

        if f.flight_type in type_counts:
            type_counts[f.flight_type] += 1
        if f.battery_end_pct is not None:
            bat_ends.append(f.battery_end_pct)
        if f.satellites_avg is not None:
            sat_avgs.append(f.satellites_avg)
        total_images += len(f.images or [])

        day_key = (
            f.start_time.strftime("%Y-%m-%d")
            if f.start_time
            else (f.created_at.strftime("%Y-%m-%d") if f.created_at else "N/D")
        )
        if day_key not in day_buckets:
            day_buckets[day_key] = {"flights": 0, "findings": 0}
        day_buckets[day_key]["flights"] += 1

        if op_name not in op_buckets:
            op_buckets[op_name] = {
                "pilot_name": op_name,
                "color": color,
                "flights_count": 0,
                "total_duration_seconds": 0.0,
                "total_distance_m": 0.0,
                "max_altitude_m": 0.0,
                "battery_deltas": [],
                "battery_ends": [],
                "satellites": [],
                "findings_total": 0,
                "findings_open": 0,
                "findings_critical": 0,
                "images_count": 0,
                "last_flight_id": f.id,
                "last_flight_title": f.title,
                "last_flight_time": f.start_time.isoformat() if f.start_time else None,
                "last_location": f.location_name,
                "aircraft_models": set(),
            }

        b = op_buckets[op_name]
        b["flights_count"] += 1
        b["total_duration_seconds"] += f.duration_seconds or 0.0
        b["total_distance_m"] += f.total_distance_m or 0.0
        b["max_altitude_m"] = max(b["max_altitude_m"], f.max_altitude_m or 0.0)
        b["images_count"] += len(f.images or [])
        b["aircraft_models"].add(f.aircraft_model or "DJI Air 3S")
        if f.battery_start_pct is not None and f.battery_end_pct is not None:
            b["battery_deltas"].append(max(0, f.battery_start_pct - f.battery_end_pct))
        if f.battery_end_pct is not None:
            b["battery_ends"].append(f.battery_end_pct)
        if f.satellites_avg is not None:
            b["satellites"].append(f.satellites_avg)

        # Downsampled track for consolidated map
        raw_track = json.loads(f.track_json or "[]")
        valid_coords = [
            [p["lat"], p["lon"]] for p in raw_track if p.get("lat") and p.get("lon")
        ]
        if len(valid_coords) > 100:
            step = len(valid_coords) / 100
            valid_coords = [valid_coords[int(i * step)] for i in range(99)] + [valid_coords[-1]]

        map_flights.append(
            {
                "id": f.id,
                "title": f.title,
                "pilot_name": op_name,
                "color": color,
                "aircraft_model": f.aircraft_model,
                "flight_type": f.flight_type,
                "location_name": f.location_name,
                "start_time": f.start_time.isoformat() if f.start_time else None,
                "duration_seconds": round(f.duration_seconds or 0.0, 1),
                "total_distance_m": round(f.total_distance_m or 0.0, 1),
                "max_altitude_m": round(f.max_altitude_m or 0.0, 1),
                "battery_start_pct": f.battery_start_pct,
                "battery_end_pct": f.battery_end_pct,
                "kp_index": f.kp_index,
                "satellites_avg": f.satellites_avg,
                "takeoff_lat": f.takeoff_lat,
                "takeoff_lon": f.takeoff_lon,
                "coords": valid_coords,
                "findings_count": len(f.findings or []),
            }
        )

        # Findings aggregation
        for fd in f.findings or []:
            b["findings_total"] += 1
            if fd.status != "resuelta":
                b["findings_open"] += 1
            if fd.severity in ("critica", "alta") and fd.status != "resuelta":
                b["findings_critical"] += 1
            if fd.severity in sev_counts:
                sev_counts[fd.severity] += 1
            day_buckets[day_key]["findings"] += 1

            if severity and fd.severity != severity:
                continue
            if status and fd.status != status:
                continue

            findings_feed.append(
                {
                    "id": fd.id,
                    "flight_id": f.id,
                    "flight_title": f.title,
                    "pilot_name": op_name,
                    "operator_color": color,
                    "location_name": f.location_name,
                    "title": fd.title,
                    "category": fd.category,
                    "severity": fd.severity,
                    "status": fd.status,
                    "description": fd.description,
                    "is_auto_detected": fd.is_auto_detected,
                    "lat": fd.lat,
                    "lon": fd.lon,
                    "detected_at": fd.detected_at.isoformat() if fd.detected_at else None,
                    "images": [_serialize_image(img) for img in (fd.images or [])],
                }
            )

    # Finalize operators list
    operators_list: list[dict[str, Any]] = []
    for b in op_buckets.values():
        avg_delta = (
            round(sum(b["battery_deltas"]) / len(b["battery_deltas"]), 1)
            if b["battery_deltas"]
            else None
        )
        avg_bat_end = (
            round(sum(b["battery_ends"]) / len(b["battery_ends"]), 1)
            if b["battery_ends"]
            else None
        )
        avg_sats = (
            round(sum(b["satellites"]) / len(b["satellites"]), 1)
            if b["satellites"]
            else None
        )
        operators_list.append(
            {
                "pilot_name": b["pilot_name"],
                "color": b["color"],
                "flights_count": b["flights_count"],
                "total_duration_seconds": round(b["total_duration_seconds"], 1),
                "total_distance_m": round(b["total_distance_m"], 1),
                "max_altitude_m": round(b["max_altitude_m"], 1),
                "avg_battery_consumed_pct": avg_delta,
                "avg_battery_end_pct": avg_bat_end,
                "avg_satellites": avg_sats,
                "findings_total": b["findings_total"],
                "findings_open": b["findings_open"],
                "findings_critical": b["findings_critical"],
                "images_count": b["images_count"],
                "last_flight_id": b["last_flight_id"],
                "last_flight_title": b["last_flight_title"],
                "last_flight_time": b["last_flight_time"],
                "last_location": b["last_location"],
                "aircraft_models": sorted(b["aircraft_models"]),
            }
        )

    operators_list.sort(key=lambda x: (-x["flights_count"], x["pilot_name"]))
    findings_feed.sort(
        key=lambda x: (
            0 if x["status"] != "resuelta" else 1,
            SEVERITY_RANK.get(x["severity"], 9),
            x["detected_at"] or "",
        )
    )

    sorted_days = sorted(day_buckets.keys())[-14:]

    total_duration = sum(f.duration_seconds or 0.0 for f in filtered_flights)
    total_distance = sum(f.total_distance_m or 0.0 for f in filtered_flights)
    max_alt = max((f.max_altitude_m or 0.0 for f in filtered_flights), default=0.0)
    total_findings_all = sum(len(f.findings or []) for f in filtered_flights)
    open_findings_all = sum(
        1 for f in filtered_flights for fd in (f.findings or []) if fd.status != "resuelta"
    )
    critical_findings_all = sum(
        1
        for f in filtered_flights
        for fd in (f.findings or [])
        if fd.status != "resuelta" and fd.severity in ("critica", "alta")
    )

    return {
        "kpis": {
            "active_operators": len(operators_list),
            "total_flights": len(filtered_flights),
            "total_duration_seconds": round(total_duration, 1),
            "total_distance_m": round(total_distance, 1),
            "max_altitude_m": round(max_alt, 1),
            "avg_battery_end_pct": round(sum(bat_ends) / len(bat_ends), 1) if bat_ends else None,
            "avg_satellites": round(sum(sat_avgs) / len(sat_avgs), 1) if sat_avgs else None,
            "total_findings": total_findings_all,
            "open_findings": open_findings_all,
            "critical_findings": critical_findings_all,
            "total_images": total_images,
        },
        "available_operators": all_operator_names,
        "operators": operators_list,
        "map_flights": map_flights,
        "active_findings": findings_feed,
        "charts": {
            "by_operator": {
                "labels": [o["pilot_name"] for o in operators_list],
                "flights": [o["flights_count"] for o in operators_list],
                "minutes": [round(o["total_duration_seconds"] / 60.0, 1) for o in operators_list],
                "distance_km": [round(o["total_distance_m"] / 1000.0, 2) for o in operators_list],
                "findings": [o["findings_total"] for o in operators_list],
                "colors": [o["color"] for o in operators_list],
            },
            "by_flight_type": type_counts,
            "by_severity": sev_counts,
            "by_day": {
                "labels": sorted_days,
                "flights": [day_buckets[d]["flights"] for d in sorted_days],
                "findings": [day_buckets[d]["findings"] for d in sorted_days],
            },
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

