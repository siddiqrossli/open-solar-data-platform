"""
RabbitMQ Consumer for Open Solar Data Platform.

Consumes solar and weather observation messages from the RabbitMQ
'solar_weather_raw' queue, transforms timestamps to Malaysia time,
validates records with Pydantic, quarantines rejected records,
and idempotently loads valid observations into PostgreSQL.
"""

import os
import sys
import json
import logging
import argparse
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from logging.handlers import RotatingFileHandler

import pika
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError
from sqlalchemy import create_engine, text

# =========================================================
# Configuration
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

RABBITMQ_URL = os.getenv(
    "RABBITMQ_URL",
    "amqp://solar_user:solar_password@localhost:5672/",
)
DEFAULT_QUEUE = os.getenv("RABBITMQ_QUEUE", "solar_weather_raw")
DATABASE_URL = os.getenv("DATABASE_URL")

QUARANTINE_FILE = (
    PROJECT_ROOT
    / "data"
    / "quarantine"
    / "invalid_weather_records.json"
)

MALAYSIA_TIMEZONE = ZoneInfo("Asia/Kuala_Lumpur")

# =========================================================
# Logging configuration
# =========================================================

LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "consumer.log"

logger = logging.getLogger("open_meteo_consumer")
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
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)


# =========================================================
# Data Validation Model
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
# Transformation & Validation
# =========================================================

def transform_current(payload: dict) -> dict:
    """Transform the live 'current' block of an Open-Meteo payload into one record."""
    current = payload["current"]
    obs_time = datetime.fromisoformat(current["time"])
    if obs_time.tzinfo is None:
        obs_time = obs_time.replace(tzinfo=MALAYSIA_TIMEZONE)
    return {
        "observation_time": obs_time,
        "latitude": payload["latitude"],
        "longitude": payload["longitude"],
        "temperature_c": current.get("temperature_2m"),
        "relative_humidity_pct": current.get("relative_humidity_2m"),
        "cloud_cover_pct": current.get("cloud_cover"),
        "wind_speed_kmh": current.get("wind_speed_10m"),
        "shortwave_radiation_w_m2": current.get("shortwave_radiation"),
        "direct_radiation_w_m2": current.get("direct_radiation"),
        "diffuse_radiation_w_m2": current.get("diffuse_radiation"),
        "source": "open-meteo-live",
    }


def transform_payload(payload: dict) -> list[dict]:
    """Transform raw Open-Meteo payload into a list of record dicts.

    The live worker requests a 'current' block as well; it becomes one
    'open-meteo-live' record ahead of the hourly 'open-meteo' records.
    """
    records = [transform_current(payload)] if "current" in payload else []
    hourly = payload["hourly"]
    timestamps = hourly["time"]
    temperatures = hourly.get("temperature_2m", [])
    humidity = hourly.get("relative_humidity_2m", [])
    cloud_cover = hourly.get("cloud_cover", [])
    wind_speed = hourly.get("wind_speed_10m", [])

    shortwave = hourly.get("shortwave_radiation", [])
    direct = hourly.get("direct_radiation", [])
    diffuse = hourly.get("diffuse_radiation", [])

    for i in range(len(timestamps)):
        obs_time = datetime.fromisoformat(timestamps[i])
        if obs_time.tzinfo is None:
            obs_time = obs_time.replace(tzinfo=MALAYSIA_TIMEZONE)

        records.append({
            "observation_time": obs_time,
            "latitude": payload["latitude"],
            "longitude": payload["longitude"],
            "temperature_c": temperatures[i] if i < len(temperatures) else None,
            "relative_humidity_pct": humidity[i] if i < len(humidity) else None,
            "cloud_cover_pct": cloud_cover[i] if i < len(cloud_cover) else None,
            "wind_speed_kmh": wind_speed[i] if i < len(wind_speed) else None,
            "shortwave_radiation_w_m2": shortwave[i] if i < len(shortwave) else None,
            "direct_radiation_w_m2": direct[i] if i < len(direct) else None,
            "diffuse_radiation_w_m2": diffuse[i] if i < len(diffuse) else None,
            "source": "open-meteo",
        })
    return records


def validate_records(records: list[dict]) -> tuple[list[WeatherRecord], list[dict]]:
    """Validate records against physical boundaries and schemas."""
    valid_records = []
    invalid_records = []

    for record in records:
        try:
            validated = WeatherRecord.model_validate(record)

            if not -90 <= validated.latitude <= 90:
                raise ValueError("Invalid latitude")
            if not -180 <= validated.longitude <= 180:
                raise ValueError("Invalid longitude")

            if validated.relative_humidity_pct is not None:
                if not 0 <= validated.relative_humidity_pct <= 100:
                    raise ValueError("Invalid relative humidity")

            if validated.cloud_cover_pct is not None:
                if not 0 <= validated.cloud_cover_pct <= 100:
                    raise ValueError("Invalid cloud cover")

            if validated.wind_speed_kmh is not None and validated.wind_speed_kmh < 0:
                raise ValueError("Negative wind speed")

            radiation_fields = {
                "shortwave_radiation_w_m2": validated.shortwave_radiation_w_m2,
                "direct_radiation_w_m2": validated.direct_radiation_w_m2,
                "diffuse_radiation_w_m2": validated.diffuse_radiation_w_m2,
            }
            for field, val in radiation_fields.items():
                if val is not None and val < 0:
                    raise ValueError(f"Negative solar radiation: {field}")

            valid_records.append(validated)

        except (ValidationError, ValueError) as err:
            invalid_records.append({
                "record": record,
                "error": str(err),
            })

    return valid_records, invalid_records


def quarantine_invalid_records(invalid_records: list[dict]):
    """Save invalid records and errors to the quarantine storage file."""
    if not invalid_records:
        return

    QUARANTINE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with QUARANTINE_FILE.open("w", encoding="utf-8") as file:
        json.dump(invalid_records, file, indent=2, default=str)

    logger.warning("Quarantined %d invalid records to %s", len(invalid_records), QUARANTINE_FILE)


def load_to_postgres(records: list[WeatherRecord], database_url: str = DATABASE_URL):
    """Upsert validated records into PostgreSQL."""
    if not records:
        logger.warning("No valid records to load into PostgreSQL.")
        return

    if not database_url:
        raise ValueError("DATABASE_URL environment variable is missing.")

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
        with engine.begin() as connection:
            for record in records:
                connection.execute(upsert_query, record.model_dump())
        logger.info("Successfully loaded %d records into PostgreSQL.", len(records))
    finally:
        engine.dispose()


# =========================================================
# Message Consumer Callback
# =========================================================

def process_message(channel, method, properties, body):
    """Process an individual AMQP message from RabbitMQ."""
    delivery_tag = method.delivery_tag
    logger.info("Received message delivery_tag=%s", delivery_tag)

    try:
        data = json.loads(body.decode("utf-8"))
        payload = data.get("payload", data)

        records = transform_payload(payload)
        logger.info("Extracted %d observation records from message.", len(records))

        valid_records, invalid_records = validate_records(records)
        logger.info("Validation results: %d valid, %d invalid.", len(valid_records), len(invalid_records))

        if invalid_records:
            quarantine_invalid_records(invalid_records)

        if valid_records:
            load_to_postgres(valid_records)

        channel.basic_ack(delivery_tag=delivery_tag)
        logger.info("Message delivery_tag=%s acknowledged (ACK).", delivery_tag)

    except Exception:
        logger.exception("Failed to process message delivery_tag=%s", delivery_tag)
        channel.basic_nack(delivery_tag=delivery_tag, requeue=False)


def consume(
    rabbitmq_url: str = RABBITMQ_URL,
    queue_name: str = DEFAULT_QUEUE,
    single_batch: bool = False,
):
    """Start listening to RabbitMQ queue and consuming messages."""
    logger.info("Connecting consumer to RabbitMQ at %s", rabbitmq_url.split("@")[-1])
    params = pika.URLParameters(rabbitmq_url)
    connection = pika.BlockingConnection(params)
    channel = connection.channel()

    channel.queue_declare(queue=queue_name, durable=True)
    channel.basic_qos(prefetch_count=1)

    logger.info("Consumer ready. Waiting for messages in queue '%s'...", queue_name)

    if single_batch:
        method_frame, header_frame, body = channel.basic_get(queue=queue_name)
        if method_frame:
            process_message(channel, method_frame, header_frame, body)
            logger.info("Single batch consumed successfully.")
        else:
            logger.info("Queue is empty. No messages to consume.")
        connection.close()
        return

    channel.basic_consume(
        queue=queue_name,
        on_message_callback=process_message,
        auto_ack=False,
    )

    try:
        channel.start_consuming()
    except KeyboardInterrupt:
        logger.info("Stopping consumer gracefully...")
        channel.stop_consuming()
        connection.close()
        logger.info("Consumer stopped.")


def main():
    parser = argparse.ArgumentParser(description="Consume weather observations from RabbitMQ.")
    parser.add_argument(
        "--queue",
        default=DEFAULT_QUEUE,
        help="RabbitMQ queue name (default: solar_weather_raw).",
    )
    parser.add_argument(
        "--single-batch",
        action="store_true",
        help="Process a single message batch and exit.",
    )
    args = parser.parse_args()

    try:
        consume(queue_name=args.queue, single_batch=args.single_batch)
    except Exception as e:
        logger.critical("Consumer fatal error: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
