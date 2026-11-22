"""Pydantic response models for the REST API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class Observation(BaseModel):
    observation_time: datetime
    latitude: float
    longitude: float
    temperature_c: float | None = None
    relative_humidity_pct: float | None = None
    cloud_cover_pct: float | None = None
    wind_speed_kmh: float | None = None
    ghi_w_m2: float | None = Field(None, description="Global Horizontal Irradiance (shortwave_radiation_w_m2)")
    dni_w_m2: float | None = Field(None, description="Direct Normal Irradiance (direct_radiation_w_m2)")
    dhi_w_m2: float | None = Field(None, description="Diffuse Horizontal Irradiance (diffuse_radiation_w_m2)")
    source: str
    ingested_at: datetime | None = None


class ForecastPoint(BaseModel):
    prediction_time: datetime
    predicted_radiation_w_m2: float
    predicted_pv_power_kw: float


class PVForecast(BaseModel):
    model_name: str | None
    window_start: datetime
    window_end: datetime
    horizon_hours: int
    resolution_hours: float = 1.0
    point_count: int
    total_energy_kwh: float = Field(description="Sum of hourly predicted PV power (kW x 1 h)")
    peak_power_kw: float
    peak_time: datetime | None
    points: list[ForecastPoint]


class ComponentHealth(BaseModel):
    status: Literal["ok", "error"]
    latency_ms: float
    detail: str | None = None


class HealthReport(BaseModel):
    status: Literal["ok", "degraded"]
    checked_at: datetime
    components: dict[str, ComponentHealth]
