"""
Continuous Live Worker for Open Solar Data Platform.

Runs as an autonomous background daemon in Docker.
Periodically fetches real-time environmental and solar observations
from the live Open-Meteo API, publishes messages into RabbitMQ,
validates records with Pydantic, and upserts them into PostgreSQL.
"""

import os
import time
import json
import signal
import logging
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from logging.handlers import RotatingFileHandler

import requests
import pika
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError
from sqlalchemy import create_engine, text

# =========================================================
# Configuration
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://solar_user:solar_password@localhost:5432/solar_platform",
)
RABBITMQ_URL = os.getenv(
    "RABBITMQ_URL",
    "amqp://solar_user:solar_password@localhost:5672/",
)
DEFAULT_QUEUE = os.getenv("RABBITMQ_QUEUE", "solar_weather_raw")
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "60"))
# How often to refresh ML PV forecasts in solar_predictions; 0 disables it.
PREDICT_INTERVAL_SECONDS = int(os.getenv("PREDICT_INTERVAL_SECONDS", "3600"))

MALAYSIA_TIMEZONE = ZoneInfo("Asia/Kuala_Lumpur")

API_URL = "https://api.open-meteo.com/v1/forecast"
PARAMS = {
    "latitude": 3.1390,
    "longitude": 101.6869,
    "current": ",".join(
        [
            "temperature_2m",
            "relative_humidity_2m",
            "cloud_cover",
            "wind_speed_10m",
            "shortwave_radiation",
            "direct_radiation",
            "diffuse_radiation",
        ]
    ),
    "hourly": ",".join(
        [
            "temperature_2m",
            "relative_humidity_2m",
            "cloud_cover",
            "wind_speed_10m",
            "shortwave_radiation",
            "direct_radiation",
            "diffuse_radiation",
        ]
    ),
    "timezone": "Asia/Kuala_Lumpur",
    "forecast_days": 1,
}

# =========================================================
# Logging Configuration
# =========================================================

LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "live_worker.log"

logger = logging.getLogger("live_solar_worker")
logger.setLevel(logging.INFO)
logger.propagate = False

if not logger.handlers:
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)


# =========================================================
# Data Validation Schema
# =========================================================

class WeatherRecord(BaseModel):
    observation_time: datetime
    latitude: float
    longitude: float

    temperature_c: float | None = None
    relative_humidity_pct: float | None = None
    cloud_cover_pct: float | None = None
    wind_speed_kmh: float | None = None

    shortwave_radiation_w_m2: float | None = None
    direct_radiation_w_m2: float | None = None
    diffuse_radiation_w_m2: float | None = None

    source: str


# =========================================================
# Fetching & Transformation
# =========================================================

def fetch_live_data(timeout: int = 15) -> dict:
    """Fetch live current conditions and hourly forecast from Open-Meteo."""
    response = requests.get(API_URL, params=PARAMS, timeout=timeout)
    response.raise_for_status()
    return response.json()


def parse_observations(data: dict) -> list[dict]:
    """Parse both current and hourly records from API response."""
    records = []
    lat = data["latitude"]
    lon = data["longitude"]

    # 1. Parse current live minute reading if present
    if "current" in data:
        curr = data["current"]
        curr_time_str = curr["time"]
        obs_time = datetime.fromisoformat(curr_time_str)
        if obs_time.tzinfo is None:
            obs_time = obs_time.replace(tzinfo=MALAYSIA_TIMEZONE)

        records.append({
            "observation_time": obs_time,
            "latitude": lat,
            "longitude": lon,
            "temperature_c": curr.get("temperature_2m"),
            "relative_humidity_pct": curr.get("relative_humidity_2m"),
            "cloud_cover_pct": curr.get("cloud_cover"),
            "wind_speed_kmh": curr.get("wind_speed_10m"),
            "shortwave_radiation_w_m2": curr.get("shortwave_radiation"),
            "direct_radiation_w_m2": curr.get("direct_radiation"),
            "diffuse_radiation_w_m2": curr.get("diffuse_radiation"),
            "source": "open-meteo-live",
        })

    # 2. Parse hourly readings
    if "hourly" in data:
        hourly = data["hourly"]
        timestamps = hourly.get("time", [])
        temps = hourly.get("temperature_2m", [])
        hum = hourly.get("relative_humidity_2m", [])
        clouds = hourly.get("cloud_cover", [])
        winds = hourly.get("wind_speed_10m", [])
        shortwaves = hourly.get("shortwave_radiation", [])
        directs = hourly.get("direct_radiation", [])
        diffuses = hourly.get("diffuse_radiation", [])

        for i in range(len(timestamps)):
            obs_time = datetime.fromisoformat(timestamps[i])
            if obs_time.tzinfo is None:
                obs_time = obs_time.replace(tzinfo=MALAYSIA_TIMEZONE)

            records.append({
                "observation_time": obs_time,
                "latitude": lat,
                "longitude": lon,
                "temperature_c": temps[i] if i < len(temps) else None,
                "relative_humidity_pct": hum[i] if i < len(hum) else None,
                "cloud_cover_pct": clouds[i] if i < len(clouds) else None,
                "wind_speed_kmh": winds[i] if i < len(winds) else None,
                "shortwave_radiation_w_m2": shortwaves[i] if i < len(shortwaves) else None,
                "direct_radiation_w_m2": directs[i] if i < len(directs) else None,
                "diffuse_radiation_w_m2": diffuses[i] if i < len(diffuses) else None,
                "source": "open-meteo",
            })

    return records


def validate_records(raw_records: list[dict]) -> tuple[list[WeatherRecord], list[dict]]:
    """Validate records against physical boundaries."""
    valid = []
    invalid = []

    for r in raw_records:
        try:
            val = WeatherRecord.model_validate(r)

            if not -90 <= val.latitude <= 90 or not -180 <= val.longitude <= 180:
                raise ValueError("Invalid coordinates")

            if val.relative_humidity_pct is not None and not 0 <= val.relative_humidity_pct <= 100:
                raise ValueError("Relative humidity out of bounds")

            if val.cloud_cover_pct is not None and not 0 <= val.cloud_cover_pct <= 100:
                raise ValueError("Cloud cover out of bounds")

            if val.wind_speed_kmh is not None and val.wind_speed_kmh < 0:
                raise ValueError("Negative wind speed")

            for rad_name, rad_val in [
                ("shortwave", val.shortwave_radiation_w_m2),
                ("direct", val.direct_radiation_w_m2),
                ("diffuse", val.diffuse_radiation_w_m2),
            ]:
                if rad_val is not None and rad_val < 0:
                    raise ValueError(f"Negative {rad_name} radiation")

            valid.append(val)
        except (ValidationError, ValueError) as err:
            invalid.append({"record": r, "error": str(err)})

    return valid, invalid


# =========================================================
# RabbitMQ & Database
# =========================================================

def publish_to_rabbitmq(envelope: dict, rabbitmq_url: str = RABBITMQ_URL, queue_name: str = DEFAULT_QUEUE):
    """Publish validated live observation batch to RabbitMQ."""
    try:
        params = pika.URLParameters(rabbitmq_url)
        params.socket_timeout = 5
        connection = pika.BlockingConnection(params)
        channel = connection.channel()

        channel.queue_declare(queue=queue_name, durable=True)
        channel.basic_publish(
            exchange="",
            routing_key=queue_name,
            body=json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
            properties=pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json",
            ),
        )
        connection.close()
    except Exception as e:
        logger.warning("Could not publish to RabbitMQ (%s); continuing with database upsert.", e)


def upsert_to_postgres(records: list[WeatherRecord], database_url: str = DATABASE_URL):
    """Upsert validated records into PostgreSQL."""
    if not records:
        return

    engine = create_engine(database_url)
    upsert_query = text("""
        INSERT INTO weather_observations (
            observation_time,
            latitude,
            longitude,
            temperature_c,
            relative_humidity_pct,
            cloud_cover_pct,
            wind_speed_kmh,
            shortwave_radiation_w_m2,
            direct_radiation_w_m2,
            diffuse_radiation_w_m2,
            source
        )
        VALUES (
            :observation_time,
            :latitude,
            :longitude,
            :temperature_c,
            :relative_humidity_pct,
            :cloud_cover_pct,
            :wind_speed_kmh,
            :shortwave_radiation_w_m2,
            :direct_radiation_w_m2,
            :diffuse_radiation_w_m2,
            :source
        )
        ON CONFLICT (
            observation_time,
            latitude,
            longitude,
            source
        )
        DO UPDATE SET
            temperature_c = EXCLUDED.temperature_c,
            relative_humidity_pct = EXCLUDED.relative_humidity_pct,
            cloud_cover_pct = EXCLUDED.cloud_cover_pct,
            wind_speed_kmh = EXCLUDED.wind_speed_kmh,
            shortwave_radiation_w_m2 = EXCLUDED.shortwave_radiation_w_m2,
            direct_radiation_w_m2 = EXCLUDED.direct_radiation_w_m2,
            diffuse_radiation_w_m2 = EXCLUDED.diffuse_radiation_w_m2,
            ingested_at = CURRENT_TIMESTAMP
    """)

    try:
        with engine.begin() as conn:
            for rec in records:
                conn.execute(upsert_query, rec.model_dump())
        logger.info("Upserted %d live records into PostgreSQL.", len(records))
    finally:
        engine.dispose()


# =========================================================
# Main Polling Daemon Loop
# =========================================================

RUNNING = True

def handle_signal(signum, frame):
    global RUNNING
    logger.info("Received termination signal %d. Shutting down worker...", signum)
    RUNNING = False

signal.signal(signal.SIGINT, handle_signal)
signal.signal(signal.SIGTERM, handle_signal)


def run_single_cycle():
    """Fetch, validate, queue, and persist a single live observation batch."""
    logger.info("--- Polling live Open-Meteo API ---")
    data = fetch_live_data()
    raw_records = parse_observations(data)
    valid_records, invalid_records = validate_records(raw_records)

    logger.info("Validation: %d valid, %d invalid.", len(valid_records), len(invalid_records))

    if valid_records:
        envelope = {
            "published_at": datetime.now(timezone.utc).isoformat(),
            "source": "live-stream",
            "total_records": len(valid_records),
            "records": [r.model_dump(mode="json") for r in valid_records],
        }
        publish_to_rabbitmq(envelope)
        upsert_to_postgres(valid_records)

    return len(valid_records)


def refresh_predictions():
    """Re-run ML inference so the API's PV forecast stays current."""
    import sys
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from ml.predict import generate_and_save_predictions  # heavy deps, load lazily

    count = generate_and_save_predictions(DATABASE_URL)
    logger.info("Refreshed %d PV predictions.", count)
    return count


def main():
    logger.info("==================================================")
    logger.info("LIVE SOLAR STREAMING WORKER STARTED")
    logger.info("Poll Interval: %d seconds", POLL_INTERVAL_SECONDS)
    logger.info("PostgreSQL: %s", DATABASE_URL.split("@")[-1])
    logger.info("RabbitMQ: %s", RABBITMQ_URL.split("@")[-1])
    logger.info("Prediction refresh: %s",
                f"every {PREDICT_INTERVAL_SECONDS} seconds" if PREDICT_INTERVAL_SECONDS > 0 else "disabled")
    logger.info("==================================================")

    next_prediction_at = time.monotonic()
    while RUNNING:
        try:
            run_single_cycle()
        except Exception as e:
            logger.error("Live polling cycle failed: %s", e)

        if PREDICT_INTERVAL_SECONDS > 0 and time.monotonic() >= next_prediction_at:
            next_prediction_at = time.monotonic() + PREDICT_INTERVAL_SECONDS
            try:
                refresh_predictions()
            except Exception as e:
                logger.error("Prediction refresh failed: %s", e)

        # Sleep in small increments for responsive SIGINT/SIGTERM handling
        for _ in range(POLL_INTERVAL_SECONDS):
            if not RUNNING:
                break
            time.sleep(1)

    logger.info("Live Solar Streaming Worker stopped.")


if __name__ == "__main__":
    main()
