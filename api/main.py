"""
FastAPI service exposing solar observations, PV forecasts and platform health.

Run locally:
    uvicorn api.main:app --reload --port 8000
Interactive docs at http://localhost:8000/docs
"""

import logging
import time
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

from api.config import MALAYSIA_TIMEZONE
from api.repository import SolarRepository, get_repository
from api.schemas import ComponentHealth, ForecastPoint, HealthReport, Observation, PVForecast

logger = logging.getLogger("solar_api")

app = FastAPI(
    title="Open Solar Data Platform API",
    version="1.0.0",
    description="Live weather/irradiance observations, ML PV forecasts and platform health for Kuala Lumpur.",
)

# Forecast rows are hourly, so each kW value represents 1 hour of generation.
RESOLUTION_HOURS = 1.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_local(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MALAYSIA_TIMEZONE)


def summarise_forecast(rows: list[dict], window_start: datetime, window_end: datetime,
                       horizon_hours: int) -> PVForecast:
    points = [
        ForecastPoint(
            prediction_time=_to_local(r["prediction_time"]),
            predicted_radiation_w_m2=float(r["predicted_radiation_w_m2"]),
            predicted_pv_power_kw=float(r["predicted_pv_power_kw"]),
        )
        for r in rows
    ]
    peak = max(points, key=lambda p: p.predicted_pv_power_kw, default=None)
    total_kwh = sum(p.predicted_pv_power_kw for p in points) * RESOLUTION_HOURS
    return PVForecast(
        model_name=rows[0]["model_name"] if rows else None,
        window_start=_to_local(window_start),
        window_end=_to_local(window_end),
        horizon_hours=horizon_hours,
        resolution_hours=RESOLUTION_HOURS,
        point_count=len(points),
        total_energy_kwh=round(total_kwh, 3),
        peak_power_kw=peak.predicted_pv_power_kw if peak else 0.0,
        peak_time=peak.prediction_time if peak else None,
        points=points,
    )


@app.get("/api/v1/observations/latest", response_model=Observation, tags=["observations"])
def latest_observation(
    source: str | None = Query(None, description="Filter by data source, e.g. open-meteo"),
    repo: SolarRepository = Depends(get_repository),
):
    """Most recent weather & irradiance observation at or before the current time."""
    row = repo.latest_observation(source=source)
    if row is None:
        raise HTTPException(status_code=404, detail="No observations available yet.")
    return Observation(
        observation_time=_to_local(row["observation_time"]),
        latitude=row["latitude"],
        longitude=row["longitude"],
        temperature_c=row.get("temperature_c"),
        relative_humidity_pct=row.get("relative_humidity_pct"),
        cloud_cover_pct=row.get("cloud_cover_pct"),
        wind_speed_kmh=row.get("wind_speed_kmh"),
        ghi_w_m2=row.get("shortwave_radiation_w_m2"),
        dni_w_m2=row.get("direct_radiation_w_m2"),
        dhi_w_m2=row.get("diffuse_radiation_w_m2"),
        source=row["source"],
        ingested_at=_to_local(row.get("ingested_at")),
    )


@app.get("/api/v1/forecast/pv", response_model=PVForecast, tags=["forecast"])
def pv_forecast(
    hours: int = Query(72, ge=1, le=168, description="Forecast horizon in hours from the current hour"),
    model_name: str | None = Query(None, description="Model to read; defaults to the most recently run model"),
    repo: SolarRepository = Depends(get_repository),
):
    """Hourly predicted PV power (kW) for the next N hours and the total energy yield (kWh)."""
    window_start = _now().replace(minute=0, second=0, microsecond=0)
    window_end = window_start + timedelta(hours=hours)
    rows = repo.pv_forecast(window_start, window_end, model_name=model_name)
    return summarise_forecast(rows, window_start, window_end, hours)


def _probe(check) -> ComponentHealth:
    started = time.perf_counter()
    try:
        check()
        status, detail = "ok", None
    except Exception as exc:  # noqa: BLE001 - any failure means the dependency is unhealthy
        logger.warning("Health probe failed: %s", exc)
        status, detail = "error", f"{type(exc).__name__}: {exc}"[:300]
    return ComponentHealth(
        status=status,
        latency_ms=round((time.perf_counter() - started) * 1000, 1),
        detail=detail,
    )


@app.get("/api/v1/health", response_model=HealthReport, tags=["health"],
         responses={503: {"model": HealthReport, "description": "A dependency is unreachable"}})
def health(repo: SolarRepository = Depends(get_repository)):
    """Checks PostgreSQL, RabbitMQ and that new data is still arriving. Returns 503 if any fails."""
    components = {
        "database": _probe(repo.check_database),
        "broker": _probe(repo.check_broker),
        "ingestion": _probe(repo.check_data_freshness),
    }
    healthy = all(c.status == "ok" for c in components.values())
    report = HealthReport(
        status="ok" if healthy else "degraded",
        checked_at=_to_local(_now()),
        components=components,
    )
    return JSONResponse(status_code=200 if healthy else 503, content=report.model_dump(mode="json"))
