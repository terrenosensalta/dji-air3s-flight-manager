"""Pydantic request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class FlightUpdate(BaseModel):
    title: str | None = None
    pilot_name: str | None = None
    location_name: str | None = None
    notes: str | None = None
    flight_type: str | None = Field(default=None, pattern="^(lineal|orbital|grilla|estacionario)$")
    kp_index: float | None = Field(default=None, ge=0.0, le=9.0)
    battery_start_pct: int | None = Field(default=None, ge=0, le=100)
    battery_end_pct: int | None = Field(default=None, ge=0, le=100)
    satellites_min: int | None = Field(default=None, ge=0, le=60)
    satellites_avg: float | None = Field(default=None, ge=0, le=60)
    satellites_max: int | None = Field(default=None, ge=0, le=60)


class FlightManualCreate(BaseModel):
    title: str
    pilot_name: str | None = None
    location_name: str | None = None
    notes: str | None = None
    aircraft_model: str = "DJI Air 3S"
    rc_model: str = "DJI RC 2"
    start_time: datetime | None = None
    end_time: datetime | None = None
    duration_seconds: float = 0.0
    max_altitude_m: float = 0.0
    total_distance_m: float = 0.0
    max_speed_ms: float = 0.0
    battery_start_pct: int | None = Field(default=None, ge=0, le=100)
    battery_end_pct: int | None = Field(default=None, ge=0, le=100)
    satellites_avg: float | None = Field(default=None, ge=0, le=60)
    kp_index: float | None = Field(default=None, ge=0.0, le=9.0)
    flight_type: str = Field(default="lineal", pattern="^(lineal|orbital|grilla|estacionario)$")
    takeoff_lat: float | None = None
    takeoff_lon: float | None = None


class FindingCreate(BaseModel):
    title: str
    category: str = "Inspección"
    severity: str = Field(default="media", pattern="^(baja|media|alta|critica)$")
    description: str | None = None
    lat: float | None = None
    lon: float | None = None
    altitude_m: float | None = None
    notify: bool = True
    image_ids: list[int] = Field(default_factory=list)


class FindingUpdate(BaseModel):
    title: str | None = None
    category: str | None = None
    severity: str | None = Field(default=None, pattern="^(baja|media|alta|critica)$")
    status: str | None = Field(default=None, pattern="^(abierta|en_revision|resuelta)$")
    description: str | None = None
    lat: float | None = None
    lon: float | None = None


class DeviceSyncRequest(BaseModel):
    mode: str = Field(default="folder", pattern="^(folder|mtp)$")
    source_path: str | None = None
    pilot_name: str | None = None
    location_name: str | None = None
    dji_api_key: str | None = None


class ApiMessage(BaseModel):
    ok: bool = True
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
