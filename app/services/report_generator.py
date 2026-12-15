"""PDF, GeoJSON, and CSV flight report generator for DJI Air 3S & RC 2."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.graphics.shapes import Circle, Drawing, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image as RLImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services.kp_service import classify_kp


def _fmt_duration(seconds: float | None) -> str:
    if not seconds or seconds <= 0:
        return "00:00"
    total = int(round(seconds))
    mins, secs = divmod(total, 60)
    hrs, mins = divmod(mins, 60)
    if hrs:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _fmt_dt(val: str | datetime | None) -> str:
    if not val:
        return "N/D"
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S UTC")
    return str(val).replace("T", " ")[:19] + " UTC"


def _kp_color(kp: float | None) -> colors.Color:
    if kp is None:
        return colors.HexColor("#64748b")
    if kp < 4.0:
        return colors.HexColor("#16a34a")
    if kp < 5.0:
        return colors.HexColor("#ca8a04")
    if kp < 7.0:
        return colors.HexColor("#ea580c")
    return colors.HexColor("#dc2626")


def _build_track_drawing(
    track: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    width: float = 16.5 * cm,
    height: float = 6.2 * cm,
) -> Drawing:
    """Render a crisp vector GPS trajectory schematic with takeoff, landing, and finding pins."""
    d = Drawing(width, height)
    d.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=colors.HexColor("#f8fafc"),
            strokeColor=colors.HexColor("#cbd5e1"),
            strokeWidth=0.8,
            rx=6,
            ry=6,
        )
    )

    valid = [p for p in track if p.get("lat") and p.get("lon")]
    if len(valid) < 2:
        d.add(
            String(
                width / 2,
                height / 2,
                "Sin suficientes puntos GPS para trazar trayectoria",
                textAnchor="middle",
                fontName="Helvetica",
                fontSize=9,
                fillColor=colors.HexColor("#64748b"),
            )
        )
        return d

    lats = [p["lat"] for p in valid]
    lons = [p["lon"] for p in valid]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)

    pad = 22.0
    span_lat = max(max_lat - min_lat, 1e-5)
    span_lon = max(max_lon - min_lon, 1e-5)
    scale = min((width - 2 * pad) / span_lon, (height - 2 * pad) / span_lat)

    offset_x = (width - span_lon * scale) / 2.0
    offset_y = (height - span_lat * scale) / 2.0

    def project(lat: float, lon: float) -> tuple[float, float]:
        x = offset_x + (lon - min_lon) * scale
        y = offset_y + (lat - min_lat) * scale
        return x, y

    flat_pts: list[float] = []
    for p in valid:
        x, y = project(p["lat"], p["lon"])
        flat_pts.extend([x, y])

    d.add(
        PolyLine(
            flat_pts,
            strokeColor=colors.HexColor("#0284c7"),
            strokeWidth=1.8,
        )
    )

    # Takeoff (green) and Landing (slate)
    sx, sy = project(valid[0]["lat"], valid[0]["lon"])
    ex, ey = project(valid[-1]["lat"], valid[-1]["lon"])
    d.add(Circle(sx, sy, 4.5, fillColor=colors.HexColor("#16a34a"), strokeColor=colors.white, strokeWidth=1))
    d.add(Circle(ex, ey, 4.5, fillColor=colors.HexColor("#0f172a"), strokeColor=colors.white, strokeWidth=1))

    # Findings pins (red/amber)
    for idx, f in enumerate(findings, start=1):
        if f.get("lat") is not None and f.get("lon") is not None:
            fx, fy = project(f["lat"], f["lon"])
            fx = max(10, min(width - 10, fx))
            fy = max(10, min(height - 10, fy))
            d.add(
                Circle(
                    fx,
                    fy,
                    5.5,
                    fillColor=colors.HexColor("#dc2626"),
                    strokeColor=colors.white,
                    strokeWidth=1,
                )
            )
            d.add(
                String(
                    fx,
                    fy - 2.5,
                    str(idx),
                    textAnchor="middle",
                    fontName="Helvetica-Bold",
                    fontSize=7,
                    fillColor=colors.white,
                )
            )

    # Legend
    d.add(
        String(
            10,
            8,
            "● Verde: Despegue   ● Negro: Aterrizaje   ● Rojo: Novedad detectada",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=colors.HexColor("#475569"),
        )
    )
    return d


def generate_flight_pdf(flight: dict[str, Any], output_path: Path) -> Path:
    """Generate a comprehensive technical PDF report for a flight."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=1.8 * cm,
        rightMargin=1.8 * cm,
        topMargin=1.6 * cm,
        bottomMargin=1.6 * cm,
        title=f"Informe de Vuelo #{flight['id']} - {flight['title']}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=17,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12,
    )
    section_style = ParagraphStyle(
        "SectionTitle",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=12,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "Body",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#1e293b"),
    )

    story: list[Any] = []

    # Header
    story.append(Paragraph(f"Informe Técnico de Vuelo — #{flight['id']}", title_style))
    story.append(
        Paragraph(
            f"<b>{flight['title']}</b> · Aeronave: {flight.get('aircraft_model', 'DJI Air 3S')} · "
            f"Control: {flight.get('rc_model', 'DJI RC 2')} · "
            f"Piloto: {flight.get('pilot_name') or 'No especificado'} · "
            f"Ubicación: {flight.get('location_name') or 'No especificada'}",
            subtitle_style,
        )
    )

    # Telemetry Summary Table
    story.append(Paragraph("1. Resumen de Telemetría y Condiciones de Vuelo", section_style))

    bat_start = flight.get("battery_start_pct")
    bat_end = flight.get("battery_end_pct")
    bat_delta = (
        f"{bat_start - bat_end}%"
        if (bat_start is not None and bat_end is not None)
        else "N/D"
    )
    kp_val = flight.get("kp_index")
    kp_label = flight.get("kp_level") or (classify_kp(kp_val)[0] if kp_val is not None else "N/D")
    max_speed_ms = flight.get("max_speed_ms") or 0.0
    avg_speed_ms = flight.get("avg_speed_ms") or 0.0

    takeoff_coord = (
        f"{flight['takeoff_lat']:.6f}, {flight['takeoff_lon']:.6f}"
        if flight.get("takeoff_lat") is not None and flight.get("takeoff_lon") is not None
        else "N/D"
    )
    landing_coord = (
        f"{flight['landing_lat']:.6f}, {flight['landing_lon']:.6f}"
        if flight.get("landing_lat") is not None and flight.get("landing_lon") is not None
        else "N/D"
    )

    sats_text = (
        f"Mín: {flight.get('satellites_min', 'N/D')} / "
        f"Prom: {flight.get('satellites_avg', 'N/D')} / "
        f"Máx: {flight.get('satellites_max', 'N/D')}"
    )

    rows = [
        ["Hora de inicio", _fmt_dt(flight.get("start_time")), "Hora de finalización", _fmt_dt(flight.get("end_time"))],
        ["Tiempo de vuelo", _fmt_duration(flight.get("duration_seconds")), "Tipo de vuelo", str(flight.get("flight_type", "lineal")).upper()],
        ["Altura máxima", f"{flight.get('max_altitude_m', 0):.1f} m", "Altura promedio", f"{flight.get('avg_altitude_m', 0):.1f} m"],
        ["Distancia total", f"{flight.get('total_distance_m', 0):.1f} m", "Dist. máx. al home", f"{flight.get('max_distance_from_home_m', 0):.1f} m"],
        ["Velocidad máxima", f"{max_speed_ms:.1f} m/s ({max_speed_ms * 3.6:.1f} km/h)", "Velocidad promedio", f"{avg_speed_ms:.1f} m/s ({avg_speed_ms * 3.6:.1f} km/h)"],
        ["Batería inicio / fin", f"{bat_start if bat_start is not None else 'N/D'}% → {bat_end if bat_end is not None else 'N/D'}%", "Consumo de batería", bat_delta],
        ["Satélites GNSS", sats_text, "Índice KP (0–9)", f"{kp_val if kp_val is not None else 'N/D'} — {kp_label}"],
        ["Coord. despegue", takeoff_coord, "Coord. aterrizaje", landing_coord],
        ["S/N Aeronave", flight.get("aircraft_sn") or "N/D", "S/N Control / Batería", f"{flight.get('rc_sn') or 'N/D'} / {flight.get('battery_sn') or 'N/D'}"],
    ]

    summary_table = Table(rows, colWidths=[3.5 * cm, 4.9 * cm, 3.6 * cm, 5.2 * cm])
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTNAME", (1, 0), (1, -1), "Helvetica"),
                ("FONTNAME", (3, 0), (3, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.2),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#0f172a")),
                ("TEXTCOLOR", (3, 6), (3, 6), _kp_color(kp_val)),
                ("FONTNAME", (3, 6), (3, 6), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(summary_table)

    # Track vector diagram
    story.append(Paragraph("2. Trayectoria Geográfica del Vuelo", section_style))
    story.append(_build_track_drawing(flight.get("track") or [], flight.get("findings") or []))

    # Findings / Novedades
    findings = flight.get("findings") or []
    story.append(Paragraph(f"3. Novedades Detectadas ({len(findings)})", section_style))
    if not findings:
        story.append(Paragraph("No se registraron novedades ni alertas durante este vuelo.", body_style))
    else:
        f_rows = [["#", "Novedad", "Categoría", "Severidad", "Coordenadas", "Origen"]]
        for idx, f in enumerate(findings, start=1):
            coord = (
                f"{f['lat']:.5f}, {f['lon']:.5f}"
                if f.get("lat") is not None and f.get("lon") is not None
                else "—"
            )
            f_rows.append(
                [
                    str(idx),
                    Paragraph(
                        f"<b>{f['title']}</b><br/>{f.get('description') or ''}",
                        body_style,
                    ),
                    f.get("category", "General"),
                    str(f.get("severity", "media")).upper(),
                    coord,
                    "Automática" if f.get("is_auto_detected") else "Operador",
                ]
            )
        f_table = Table(f_rows, colWidths=[0.8 * cm, 7.2 * cm, 2.4 * cm, 2.0 * cm, 2.8 * cm, 2.0 * cm])
        f_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(f_table)

    # Aerial Images Gallery
    images = flight.get("images") or []
    story.append(Paragraph(f"4. Imágenes Aéreas Adjuntas ({len(images)})", section_style))
    if not images:
        story.append(Paragraph("No se adjuntaron imágenes aéreas a este vuelo.", body_style))
    else:
        for img in images:
            img_path = Path(img["stored_path"])
            if not img_path.exists():
                continue
            try:
                rl_img = RLImage(str(img_path), width=11.5 * cm, height=6.5 * cm, kind="proportional")
                story.append(Spacer(1, 4))
                story.append(rl_img)
                meta_parts = [f"<b>{img['filename']}</b>"]
                if img.get("caption"):
                    meta_parts.append(img["caption"])
                if img.get("lat") is not None and img.get("lon") is not None:
                    meta_parts.append(f"GPS: {img['lat']:.6f}, {img['lon']:.6f}")
                if img.get("altitude_m") is not None:
                    meta_parts.append(f"Alt. rel: {img['altitude_m']:.1f} m")
                if img.get("captured_at"):
                    meta_parts.append(f"Captura: {img['captured_at']}")
                story.append(Paragraph(" · ".join(meta_parts), subtitle_style))
            except Exception:
                continue

    if flight.get("notes"):
        story.append(Paragraph("5. Observaciones del Piloto", section_style))
        story.append(Paragraph(flight["notes"], body_style))

    doc.build(story)
    return output_path


def generate_flight_geojson(flight: dict[str, Any]) -> dict[str, Any]:
    """Export flight track, takeoff/landing, findings, and aerial images as GeoJSON."""
    features: list[dict[str, Any]] = []
    track = [p for p in (flight.get("track") or []) if p.get("lat") and p.get("lon")]

    if len(track) >= 2:
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "kind": "flight_track",
                    "flight_id": flight["id"],
                    "title": flight["title"],
                    "flight_type": flight.get("flight_type"),
                    "aircraft": flight.get("aircraft_model"),
                    "kp_index": flight.get("kp_index"),
                },
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [p["lon"], p["lat"], p.get("altitude_m", 0.0)] for p in track
                    ],
                },
            }
        )

    for f in flight.get("findings") or []:
        if f.get("lat") is not None and f.get("lon") is not None:
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "kind": "finding",
                        "id": f["id"],
                        "title": f["title"],
                        "category": f.get("category"),
                        "severity": f.get("severity"),
                        "description": f.get("description"),
                    },
                    "geometry": {"type": "Point", "coordinates": [f["lon"], f["lat"]]},
                }
            )

    for img in flight.get("images") or []:
        if img.get("lat") is not None and img.get("lon") is not None:
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "kind": "aerial_image",
                        "id": img["id"],
                        "filename": img["filename"],
                        "altitude_m": img.get("altitude_m"),
                        "caption": img.get("caption"),
                    },
                    "geometry": {"type": "Point", "coordinates": [img["lon"], img["lat"]]},
                }
            )

    return {"type": "FeatureCollection", "features": features}


def generate_flight_csv(flight: dict[str, Any]) -> str:
    """Export flight telemetry track as UTF-8 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "timestamp",
            "elapsed_s",
            "latitude",
            "longitude",
            "altitude_m",
            "abs_altitude_m",
            "speed_ms",
            "v_speed_ms",
            "battery_pct",
            "satellites",
            "voltage_v",
        ]
    )
    for pt in flight.get("track") or []:
        writer.writerow(
            [
                pt.get("timestamp", ""),
                pt.get("elapsed_s", ""),
                pt.get("lat", ""),
                pt.get("lon", ""),
                pt.get("altitude_m", ""),
                pt.get("abs_altitude_m", ""),
                pt.get("speed_ms", ""),
                pt.get("v_speed_ms", ""),
                pt.get("battery_pct", ""),
                pt.get("satellites", ""),
                pt.get("voltage_v", ""),
            ]
        )
    return buf.getvalue()
