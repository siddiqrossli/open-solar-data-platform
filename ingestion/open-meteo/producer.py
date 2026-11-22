"""
RabbitMQ Producer for Open Solar Data Platform.

Fetches solar and weather observations from the Open-Meteo API
(or reads from cached raw JSON) and publishes messages to the
RabbitMQ 'solar_weather_raw' queue.
"""

import os
import sys
import json
import logging
import argparse
from datetime import datetime, timezone
from pathlib import Path
from logging.handlers import RotatingFileHandler

import requests
import pika
from dotenv import load_dotenv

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

RAW_FILE = (
    PROJECT_ROOT
    / "data"
    / "raw"
    / "open_meteo"
    / "weather.json"
)

API_URL = "https://api.open-meteo.com/v1/forecast"
PARAMS = {
    "latitude": 3.1390,
    "longitude": 101.6869,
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
    "forecast_days": 3,
}

# =========================================================
# Logging configuration
# =========================================================

LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "producer.log"

logger = logging.getLogger("open_meteo_producer")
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
# Data Extraction
# =========================================================

def fetch_from_api() -> dict:
    """Fetch hourly weather and solar forecasts from Open-Meteo."""
    logger.info("Fetching fresh forecast from Open-Meteo API: %s", API_URL)
    response = requests.get(API_URL, params=PARAMS, timeout=30)
    response.raise_for_status()
    data = response.json()
    logger.info("Successfully fetched %d records from Open-Meteo.", len(data["hourly"]["time"]))
    return data


def read_from_file(file_path: Path = RAW_FILE) -> dict:
    """Read cached raw JSON from file."""
    logger.info("Reading raw observations from file: %s", file_path)
    if not file_path.exists():
        raise FileNotFoundError(f"Raw data file not found: {file_path}")
    with file_path.open("r", encoding="utf-8") as file:
        data = json.load(file)
    logger.info("Loaded cached observations from %s", file_path)
    return data


# =========================================================
# RabbitMQ Publishing
# =========================================================

def get_rabbitmq_connection(rabbitmq_url: str = RABBITMQ_URL):
    """Establish connection and channel with RabbitMQ."""
    params = pika.URLParameters(rabbitmq_url)
    params.socket_timeout = 10
    connection = pika.BlockingConnection(params)
    channel = connection.channel()
    return connection, channel


def publish_to_queue(
    payload: dict,
    rabbitmq_url: str = RABBITMQ_URL,
    queue_name: str = DEFAULT_QUEUE,
) -> bool:
    """Publish the weather observation payload to RabbitMQ."""
    connection = None
    try:
        logger.info("Connecting to RabbitMQ at %s", rabbitmq_url.split("@")[-1])
        connection, channel = get_rabbitmq_connection(rabbitmq_url)

        # Declare durable queue
        channel.queue_declare(queue=queue_name, durable=True)

        envelope = {
            "published_at": datetime.now(timezone.utc).isoformat(),
            "source": "open-meteo",
            "latitude": payload.get("latitude"),
            "longitude": payload.get("longitude"),
            "timezone": payload.get("timezone"),
            "total_records": len(payload.get("hourly", {}).get("time", [])),
            "payload": payload,
        }

        message_body = json.dumps(envelope, ensure_ascii=False)

        channel.basic_publish(
            exchange="",
            routing_key=queue_name,
            body=message_body.encode("utf-8"),
            properties=pika.BasicProperties(
                delivery_mode=2,  # make message persistent
                content_type="application/json",
            ),
        )

        logger.info(
            "Published batch (%d observations) to RabbitMQ queue '%s'",
            envelope["total_records"],
            queue_name,
        )
        return True

    except Exception:
        logger.exception("Failed to publish message to RabbitMQ queue '%s'", queue_name)
        raise

    finally:
        if connection and connection.is_open:
            connection.close()
            logger.info("RabbitMQ connection closed.")


def main():
    parser = argparse.ArgumentParser(description="Publish Open-Meteo observations to RabbitMQ.")
    parser.add_argument(
        "--from-file",
        action="store_true",
        help="Publish from local raw weather.json file instead of calling the API.",
    )
    parser.add_argument(
        "--queue",
        default=DEFAULT_QUEUE,
        help="RabbitMQ queue name (default: solar_weather_raw).",
    )
    args = parser.parse_args()

    try:
        if args.from_file or not RAW_FILE.exists():
            data = read_from_file(RAW_FILE) if RAW_FILE.exists() else fetch_from_api()
        else:
            try:
                data = fetch_from_api()
            except Exception as e:
                logger.warning("API fetch failed (%s); falling back to cached raw file.", e)
                data = read_from_file(RAW_FILE)

        publish_to_queue(data, queue_name=args.queue)
        logger.info("Producer completed successfully.")

    except Exception as e:
        logger.critical("Producer execution failed: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
