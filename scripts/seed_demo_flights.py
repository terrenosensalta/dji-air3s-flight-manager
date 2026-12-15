"""Generate realistic sample DJI Air 3S flight logs (lineal & orbital) and aerial images."""

from __future__ import annotations

import csv
import io
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import SessionLocal, init_db  # noqa: E402
from app.main import _persist_parsed_flight, _save_aerial_image  # noqa: E402
from app.models import Finding, NotificationLog  # noqa: E402
from app.services.telemetry_parser import parse_dji_csv  # noqa: E402


def _make_sample_csv(flight_kind: str, base_lat: float, base_lon: float) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "CUSTOM.dateTime",
            "OSD.flyTime [s]",
            "OSD.latitude",
            "OSD.longitude",
            "OSD.height [m]",
            "OSD.altitude [m]",
            "OSD.hSpeed [m/s]",
            "OSD.zSpeed [m/s]",
            "BATTERY.chargeLevel",
            "BATTERY.voltage [V]",
            "OSD.gpsNum",
        ]
    )
    start = datetime.now(timezone.utc) - timedelta(hours=2 if flight_kind == "lineal" else 1)
    steps = 120
    for i in range(steps):
        t = i * 5.0  # 10 min flight
        dt = start + timedelta(seconds=t)
        frac = i / (steps - 1)
        if flight_kind == "orbital":
            angle = frac * 2.0 * math.pi * 1.4  # ~500 deg orbit
            radius_deg = 0.0012
            lat = base_lat + radius_deg * math.sin(angle)
            lon = base_lon + radius_deg * math.cos(angle)
            alt = 65.0 + 10.0 * math.sin(frac * math.pi)
            speed = 7.8
        else:
            lat = base_lat + frac * 0.0065
            lon = base_lon + frac * 0.0022
            alt = 85.0 * math.sin(frac * math.pi) + 12.0
            speed = 11.4 if 0.1 < frac < 0.9 else 3.2

        bat = max(18, int(round(98 - frac * (76 if flight_kind == "lineal" else 62))))
        volt = round(16.8 - frac * 2.3, 2)
        sats = 21 + (i % 4)
        writer.writerow(
            [
                dt.isoformat(),
                round(t, 1),
                round(lat, 7),
                round(lon, 7),
                round(alt, 2),
                round(1180.0 + alt, 2),
                round(speed, 2),
                0.4,
                bat,
                volt,
                sats,
            ]
        )
    return buf.getvalue().encode("utf-8")


def _make_sample_aerial_jpeg(label: str, lat: float, lon: float, rel_alt: float) -> bytes:
    """Create a synthetic aerial inspection JPEG with embedded DJI XMP metadata."""
    img = Image.new("RGB", (960, 540), color=(34, 62, 74))
    draw = ImageDraw.Draw(img)
    # Draw subtle terrain grid & highlight marker
    for x in range(0, 960, 60):
        draw.line([(x, 0), (x, 540)], fill=(45, 78, 92), width=1)
    for y in range(0, 540, 60):
        draw.line([(0, y), (960, y)], fill=(45, 78, 92), width=1)
    draw.rectangle([380, 190, 580, 340], outline=(239, 68, 68), width=4)
    draw.text((28, 24), f"DJI AIR 3S — {label}", fill=(241, 245, 249))
    draw.text((28, 50), f"GPS: {lat:.6f}, {lon:.6f}  |  ALT REL: {rel_alt:.1f} m", fill=(186, 230, 253))

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=88)
    jpeg_bytes = out.getvalue()

    xmp = (
        f'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        f'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        f'<rdf:Description drone-dji:GpsLatitude="{lat:.7f}" '
        f'drone-dji:GpsLongitude="{lon:.7f}" '
        f'drone-dji:RelativeAltitude="{rel_alt:.2f}" '
        f'drone-dji:AbsoluteAltitude="{1180.0 + rel_alt:.2f}" '
        f'drone-dji:GimbalPitchDegree="-60.0" />'
        f"</rdf:RDF></x:xmpmeta>"
    ).encode("utf-8")

    # Inject XMP APP1 segment after SOI marker (FF D8)
    app1_payload = b"http://ns.adobe.com/xap/1.0/\x00" + xmp
    app1_len = len(app1_payload) + 2
    app1_segment = b"\xff\xe1" + app1_len.to_bytes(2, "big") + app1_payload
    return jpeg_bytes[:2] + app1_segment + jpeg_bytes[2:]


def seed() -> None:
    init_db()
    db = SessionLocal()
    try:
        # 1. Operator 1 — Lineal flight (Corridor inspection)
        csv_lineal = _make_sample_csv("lineal", -24.7821, -65.4232)
        parsed_lin = parse_dji_csv(csv_lineal, "FlightRecord_Air3S_Lineal_Demo.csv")
        flight_lin = _persist_parsed_flight(
            db,
            parsed_lin,
            title="Relevamiento Lineal — Corredor Norte",
            pilot_name="Martín Gómez",
            location_name="Salta Capital — Sector Norte",
            notes="Vuelo de inspección lineal sobre perímetro y tendido.",
            kp_override=2.3,
        )

        finding = Finding(
            flight_id=flight_lin.id,
            title="Vegetación próxima a cerco perimetral",
            category="Infraestructura",
            severity="alta",
            description="Se observa crecimiento de vegetación sobre sector norte del perímetro. Requiere despeje.",
            is_auto_detected=False,
            lat=-24.7790,
            lon=-65.4220,
            altitude_m=62.5,
            notified=True,
        )
        db.add(finding)
        db.flush()
        db.add(
            NotificationLog(
                finding_id=finding.id,
                channel="in_app",
                status="sent",
                detail="Novedad registrada en demostración inicial.",
            )
        )
        img_bytes = _make_sample_aerial_jpeg("DJI_20261215_0001.JPG", -24.7790, -65.4220, 62.5)
        _save_aerial_image(
            db,
            flight_id=flight_lin.id,
            filename="DJI_20261215_0001.JPG",
            raw_bytes=img_bytes,
            caption="Vista aérea del sector norte del perímetro",
            finding_id=finding.id,
        )

        # 2. Operator 2 — Orbital flight
        csv_orbital = _make_sample_csv("orbital", -24.7950, -65.4100)
        parsed_orb = parse_dji_csv(csv_orbital, "FlightRecord_Air3S_Orbital_Demo.csv")
        flight_orb = _persist_parsed_flight(
            db,
            parsed_orb,
            title="Inspección Orbital — Estructura Central",
            pilot_name="Lucía Fernández",
            location_name="Salta — Parque Industrial",
            notes="Vuelo orbital de 360° para inspección visual completa.",
            kp_override=3.0,
        )
        finding_orb = Finding(
            flight_id=flight_orb.id,
            title="Fisura en cubierta de depósito central",
            category="Inspección",
            severity="critica",
            description="Desprendimiento parcial de chapa en techo principal detectado en órbita a 70 m.",
            is_auto_detected=False,
            lat=-24.7942,
            lon=-65.4095,
            altitude_m=70.0,
            notified=True,
        )
        db.add(finding_orb)
        db.flush()
        img_orb = _make_sample_aerial_jpeg("DJI_20261215_0014.JPG", -24.7942, -65.4095, 70.0)
        _save_aerial_image(
            db,
            flight_id=flight_orb.id,
            filename="DJI_20261215_0014.JPG",
            raw_bytes=img_orb,
            caption="Toma orbital cenital de estructura",
            finding_id=finding_orb.id,
        )

        # 3. Operator 3 — Lineal flight (Valle de Lerma)
        csv_op3 = _make_sample_csv("lineal", -24.8120, -65.4420)
        parsed_op3 = parse_dji_csv(csv_op3, "FlightRecord_Air3S_Lerma_Demo.csv")
        flight_op3 = _persist_parsed_flight(
            db,
            parsed_op3,
            title="Patrullaje Perimetral — Acceso Oeste",
            pilot_name="Carlos Quiroga",
            location_name="San Lorenzo / Acceso Oeste",
            notes="Control preventivo de accesos y línea de media tensión.",
            kp_override=2.7,
        )
        finding_op3 = Finding(
            flight_id=flight_op3.id,
            title="Vehículo detenido en servidumbre de paso",
            category="Seguridad",
            severity="media",
            description="Se detectó camioneta estacionada dentro de la traza de servidumbre.",
            is_auto_detected=False,
            lat=-24.8085,
            lon=-65.4408,
            altitude_m=55.0,
            notified=True,
        )
        db.add(finding_op3)
        db.flush()
        img_op3 = _make_sample_aerial_jpeg("DJI_20261215_0027.JPG", -24.8085, -65.4408, 55.0)
        _save_aerial_image(
            db,
            flight_id=flight_op3.id,
            filename="DJI_20261215_0027.JPG",
            raw_bytes=img_op3,
            caption="Registro de acceso oeste",
            finding_id=finding_op3.id,
        )

        db.commit()
        print(
            f"Seeded flights #{flight_lin.id} ({flight_lin.pilot_name}), "
            f"#{flight_orb.id} ({flight_orb.pilot_name}), "
            f"#{flight_op3.id} ({flight_op3.pilot_name})."
        )
    finally:
        db.close()


if __name__ == "__main__":
    seed()
