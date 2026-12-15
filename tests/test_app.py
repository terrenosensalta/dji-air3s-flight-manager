"""End-to-end tests for DJI Air 3S & RC 2 Flight Manager."""

from __future__ import annotations

import math
from fastapi.testclient import TestClient

from app.main import app
from app.services.flight_classifier import classify_flight_type
from app.services.kp_service import classify_kp
from app.services.telemetry_parser import extract_image_metadata, parse_dji_srt
from scripts.seed_demo_flights import _make_sample_aerial_jpeg, _make_sample_csv

client = TestClient(app)


def test_classify_lineal_and_orbital():
    # Lineal track (~600m straight line)
    lineal_pts = [(-24.78 + i * 0.0001, -65.42 + i * 0.00003) for i in range(60)]
    ftype, _ = classify_flight_type(lineal_pts)
    assert ftype == "lineal"

    # Orbital track (~120m radius full circle)
    orbital_pts = [
        (
            -24.78 + 0.0011 * math.sin(2 * math.pi * i / 60),
            -65.42 + 0.0011 * math.cos(2 * math.pi * i / 60),
        )
        for i in range(75)
    ]
    ftype_orb, _ = classify_flight_type(orbital_pts)
    assert ftype_orb == "orbital"


def test_kp_classification_bounds():
    assert classify_kp(1.5)[2] == "ok"
    assert classify_kp(4.3)[2] == "caution"
    assert classify_kp(5.5)[2] == "warning"
    assert classify_kp(8.2)[2] == "critical"


def test_parse_dji_srt():
    srt = """1
00:00:00,000 --> 00:00:01,000
<font size="28">FrameCnt: 1, DiffTime: 33ms
2026-12-15 10:00:00.000
[iso: 100] [shutter: 1/500.0] [fnum: 1.8] [latitude: -24.782100] [longitude: -65.423200] [rel_alt: 42.500 abs_alt: 1222.500]</font>

2
00:00:01,000 --> 00:00:02,000
<font size="28">FrameCnt: 2, DiffTime: 33ms
2026-12-15 10:00:05.000
[iso: 100] [shutter: 1/500.0] [fnum: 1.8] [latitude: -24.781500] [longitude: -65.423000] [rel_alt: 58.200 abs_alt: 1238.200]</font>
""".encode("utf-8")
    parsed = parse_dji_srt(srt, "DJI_0001.SRT")
    assert parsed.source_format == "dji_srt"
    assert parsed.max_altitude_m == 58.2
    assert parsed.total_distance_m > 50.0
    assert parsed.duration_seconds == 5.0


def test_extract_dji_xmp_from_aerial_image():
    jpeg = _make_sample_aerial_jpeg("TEST", -24.7801, -65.4215, 74.3)
    meta = extract_image_metadata(jpeg)
    assert abs(meta["lat"] - (-24.7801)) < 1e-5
    assert abs(meta["lon"] - (-65.4215)) < 1e-5
    assert meta["altitude_m"] == 74.3


def test_full_flight_import_finding_and_reports():
    csv_bytes = _make_sample_csv("orbital", -24.7821, -65.4232)
    img_bytes = _make_sample_aerial_jpeg("DJI_TEST.JPG", -24.7825, -65.4228, 68.0)

    resp = client.post(
        "/api/flights/import",
        data={
            "title": "Test Orbital Air 3S",
            "pilot_name": "Piloto Prueba",
            "location_name": "Salta",
            "kp_index": "5.3",
        },
        files=[
            ("log_file", ("FlightRecord_test.csv", csv_bytes, "text/csv")),
            ("images", ("DJI_TEST.JPG", img_bytes, "image/jpeg")),
        ],
    )
    assert resp.status_code == 200
    flight = resp.json()["flight"]
    flight_id = flight["id"]
    assert flight["flight_type"] == "orbital"
    assert flight["battery_start_pct"] == 98
    assert flight["battery_end_pct"] <= 40
    assert flight["satellites_min"] >= 20
    assert flight["kp_index"] == 5.3
    # High KP >= 5.0 should trigger an automatic finding
    assert any("KP" in f["title"] for f in flight["findings"])

    # Register manual finding with attached aerial image
    finding_resp = client.post(
        f"/api/flights/{flight_id}/findings",
        data={
            "title": "Anomalía en cubierta metálica",
            "category": "Inspección",
            "severity": "alta",
            "description": "Chapa desplazada detectada en toma aérea.",
            "notify": "true",
        },
        files=[("images", ("DJI_FINDING.JPG", img_bytes, "image/jpeg"))],
    )
    assert finding_resp.status_code == 200
    finding = finding_resp.json()["finding"]
    assert finding["notified"] is True
    assert len(finding["images"]) == 1
    assert finding["lat"] is not None

    # Generate PDF, HTML, GeoJSON, CSV reports
    pdf_resp = client.get(f"/api/flights/{flight_id}/report.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content[:4] == b"%PDF"

    html_resp = client.get(f"/api/flights/{flight_id}/report.html")
    assert html_resp.status_code == 200
    assert "Test Orbital Air 3S" in html_resp.text

    geo_resp = client.get(f"/api/flights/{flight_id}/export.geojson")
    assert geo_resp.status_code == 200
    assert geo_resp.json()["type"] == "FeatureCollection"

    csv_resp = client.get(f"/api/flights/{flight_id}/export.csv")
    assert csv_resp.status_code == 200
    assert "latitude,longitude" in csv_resp.text

    # Cleanup test flight
    del_resp = client.delete(f"/api/flights/{flight_id}")
    assert del_resp.status_code == 200


def test_monitoring_center_multi_operator():
    csv_a = _make_sample_csv("lineal", -24.7821, -65.4232)
    csv_b = _make_sample_csv("orbital", -24.7950, -65.4100)

    r1 = client.post(
        "/api/flights/import",
        data={"title": "Vuelo Op A", "pilot_name": "Operador Alfa", "kp_index": "2.1"},
        files=[("log_file", ("op_a.csv", csv_a, "text/csv"))],
    )
    r2 = client.post(
        "/api/flights/import",
        data={"title": "Vuelo Op B", "pilot_name": "Operador Beta", "kp_index": "2.4"},
        files=[("log_file", ("op_b.csv", csv_b, "text/csv"))],
    )
    assert r1.status_code == 200 and r2.status_code == 200
    f1_id = r1.json()["flight"]["id"]
    f2_id = r2.json()["flight"]["id"]

    try:
        # Page loads
        page = client.get("/monitoreo")
        assert page.status_code == 200
        assert "Centro de Monitoreo Multi-Operador" in page.text

        # Overview aggregates both operators
        ov = client.get("/api/monitoring/overview")
        assert ov.status_code == 200
        data = ov.json()
        op_names = [o["pilot_name"] for o in data["operators"]]
        assert "Operador Alfa" in op_names
        assert "Operador Beta" in op_names
        assert data["kpis"]["active_operators"] >= 2

        # Filtering by single operator works
        ov_filtered = client.get("/api/monitoring/overview?pilot_name=Operador%20Alfa")
        assert ov_filtered.status_code == 200
        fdata = ov_filtered.json()
        assert len(fdata["operators"]) == 1
        assert fdata["operators"][0]["pilot_name"] == "Operador Alfa"
    finally:
        client.delete(f"/api/flights/{f1_id}")
        client.delete(f"/api/flights/{f2_id}")

