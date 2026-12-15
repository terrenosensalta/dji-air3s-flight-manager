"""SQLAlchemy ORM models for flights, findings (novedades), aerial media, and notifications."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Flight(Base):
    __tablename__ = "flights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    pilot_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    location_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Hardware & source log metadata
    source_format: Mapped[str] = mapped_column(String(40), default="manual")
    source_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    aircraft_model: Mapped[str] = mapped_column(String(80), default="DJI Air 3S")
    aircraft_name: Mapped[str] = mapped_column(String(120), default="DJI Air 3S")
    aircraft_sn: Mapped[str | None] = mapped_column(String(80), nullable=True)
    rc_model: Mapped[str] = mapped_column(String(80), default="DJI RC 2")
    rc_sn: Mapped[str | None] = mapped_column(String(80), nullable=True)
    battery_sn: Mapped[str | None] = mapped_column(String(80), nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(40), nullable=True)

    # Timing
    start_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)

    # Telemetry
    max_altitude_m: Mapped[float] = mapped_column(Float, default=0.0)
    avg_altitude_m: Mapped[float] = mapped_column(Float, default=0.0)
    takeoff_altitude_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_distance_m: Mapped[float] = mapped_column(Float, default=0.0)
    max_distance_from_home_m: Mapped[float] = mapped_column(Float, default=0.0)
    max_speed_ms: Mapped[float] = mapped_column(Float, default=0.0)
    avg_speed_ms: Mapped[float] = mapped_column(Float, default=0.0)
    max_vertical_speed_ms: Mapped[float] = mapped_column(Float, default=0.0)

    # Battery
    battery_start_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    battery_end_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    battery_min_voltage_v: Mapped[float | None] = mapped_column(Float, nullable=True)

    # GNSS & Geomagnetic KP
    satellites_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    satellites_avg: Mapped[float | None] = mapped_column(Float, nullable=True)
    satellites_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kp_index: Mapped[float | None] = mapped_column(Float, nullable=True)
    kp_level: Mapped[str | None] = mapped_column(String(80), nullable=True)
    kp_source: Mapped[str | None] = mapped_column(String(80), nullable=True)

    # Flight pattern & coordinates
    flight_type: Mapped[str] = mapped_column(String(32), default="lineal")  # lineal, orbital, grilla, estacionario
    takeoff_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    takeoff_lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    landing_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    landing_lon: Mapped[float | None] = mapped_column(Float, nullable=True)

    # JSON blobs
    track_json: Mapped[str] = mapped_column(Text, default="[]")
    parse_notes_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    findings: Mapped[list["Finding"]] = relationship(
        "Finding", back_populates="flight", cascade="all, delete-orphan"
    )
    images: Mapped[list["AerialImage"]] = relationship(
        "AerialImage", back_populates="flight", cascade="all, delete-orphan"
    )


class Finding(Base):
    """Novedad detectada durante el vuelo (automática por telemetría o registrada por el operador)."""

    __tablename__ = "findings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    flight_id: Mapped[int] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(60), default="Inspección")
    severity: Mapped[str] = mapped_column(String(20), default="media")  # baja, media, alta, critica
    status: Mapped[str] = mapped_column(String(24), default="abierta")  # abierta, en_revision, resuelta
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_auto_detected: Mapped[bool] = mapped_column(Boolean, default=False)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    altitude_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    notified: Mapped[bool] = mapped_column(Boolean, default=False)

    flight: Mapped["Flight"] = relationship("Flight", back_populates="findings")
    images: Mapped[list["AerialImage"]] = relationship("AerialImage", back_populates="finding")
    notifications: Mapped[list["NotificationLog"]] = relationship(
        "NotificationLog", back_populates="finding", cascade="all, delete-orphan"
    )


class AerialImage(Base):
    """Imagen aérea capturada por el DJI Air 3S asociada a un vuelo y opcionalmente a una novedad."""

    __tablename__ = "aerial_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    flight_id: Mapped[int] = mapped_column(ForeignKey("flights.id", ondelete="CASCADE"), index=True)
    finding_id: Mapped[int | None] = mapped_column(
        ForeignKey("findings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(400), nullable=False)
    caption: Mapped[str | None] = mapped_column(String(300), nullable=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    altitude_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    abs_altitude_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    gimbal_pitch_deg: Mapped[float | None] = mapped_column(Float, nullable=True)
    camera_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    captured_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    flight: Mapped["Flight"] = relationship("Flight", back_populates="images")
    finding: Mapped["Finding | None"] = relationship("Finding", back_populates="images")


class NotificationLog(Base):
    """Registro de notificaciones enviadas al detectarse una novedad."""

    __tablename__ = "notification_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)  # in_app, webhook, telegram, email
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # sent, skipped, failed
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    finding: Mapped["Finding"] = relationship("Finding", back_populates="notifications")
