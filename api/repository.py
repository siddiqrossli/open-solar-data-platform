"""Data access for the API: PostgreSQL queries and dependency health probes."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache

import pika
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from api.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"connect_timeout": int(settings.health_timeout_seconds)},
    )


# Forecast rows from Open-Meteo also land in weather_observations with future
# timestamps, so "latest" means the most recent row at or before now().
LATEST_OBSERVATION_SQL = text("""
    SELECT observation_time, latitude, longitude, temperature_c,
           relative_humidity_pct, cloud_cover_pct, wind_speed_kmh,
           shortwave_radiation_w_m2, direct_radiation_w_m2, diffuse_radiation_w_m2,
           source, ingested_at
    FROM weather_observations
    WHERE observation_time <= now()
      AND (CAST(:source AS TEXT) IS NULL OR source = :source)
    ORDER BY observation_time DESC, ingested_at DESC
    LIMIT 1
""")

# When no model is requested, use whichever model produced predictions most recently.
PV_FORECAST_SQL = text("""
    SELECT prediction_time, predicted_radiation_w_m2, predicted_pv_power_kw, model_name
    FROM solar_predictions
    WHERE prediction_time >= :window_start
      AND prediction_time < :window_end
      AND model_name = COALESCE(
          CAST(:model_name AS TEXT),
          (SELECT model_name FROM solar_predictions ORDER BY generated_at DESC LIMIT 1)
      )
    ORDER BY prediction_time
""")


LAST_INGESTED_SQL = text("SELECT max(ingested_at) FROM weather_observations")


class SolarRepository:
    """Thin query layer. Injected into routes so tests can swap in a fake."""

    def __init__(self, engine: Engine | None = None, rabbitmq_url: str | None = None,
                 timeout_seconds: float | None = None):
        settings = get_settings()
        self._engine = engine
        self._rabbitmq_url = rabbitmq_url or settings.rabbitmq_url
        self._timeout = timeout_seconds or settings.health_timeout_seconds
        self._max_data_age = timedelta(seconds=settings.max_data_age_seconds)

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = get_engine()
        return self._engine

    def latest_observation(self, source: str | None = None) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(LATEST_OBSERVATION_SQL, {"source": source}).mappings().first()
        return dict(row) if row else None

    def pv_forecast(self, window_start: datetime, window_end: datetime,
                    model_name: str | None = None) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(PV_FORECAST_SQL, {
                "window_start": window_start,
                "window_end": window_end,
                "model_name": model_name,
            }).mappings().all()
        return [dict(r) for r in rows]

    def check_database(self) -> None:
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    def check_data_freshness(self) -> None:
        """Fail if the worker -> queue -> consumer pipeline has stopped writing rows."""
        with self.engine.connect() as conn:
            last_ingested = conn.execute(LAST_INGESTED_SQL).scalar()
        if last_ingested is None:
            raise RuntimeError("No observations ingested yet.")
        age = datetime.now(timezone.utc) - last_ingested
        if age > self._max_data_age:
            raise RuntimeError(f"Last observation ingested {int(age.total_seconds())}s ago.")

    def check_broker(self) -> None:
        params = pika.URLParameters(self._rabbitmq_url)
        params.socket_timeout = self._timeout
        params.blocked_connection_timeout = self._timeout
        params.stack_timeout = self._timeout
        params.connection_attempts = 1
        connection = pika.BlockingConnection(params)
        connection.close()


def get_repository() -> SolarRepository:
    return SolarRepository()
