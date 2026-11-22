"""
Continuous Live Worker for Open Solar Data Platform.

Runs as an autonomous background daemon in Docker.
Periodically fetches real-time environmental and solar observations
from the live Open-Meteo API and publishes each raw response to RabbitMQ.
consumer.py validates the records and loads them into PostgreSQL.
"""

import os
import time
import json
import signal
import logging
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
# Fetching & Transformation
# =========================================================

def fetch_live_data(timeout: int = 15) -> dict:
    """Fetch live current conditions and hourly forecast from Open-Meteo."""
    response = requests.get(API_URL, params=PARAMS, timeout=timeout)
    response.raise_for_status()
    return response.json()


# =========================================================
# RabbitMQ
# =========================================================

def publish_to_rabbitmq(envelope: dict, rabbitmq_url: str = RABBITMQ_URL, queue_name: str = DEFAULT_QUEUE):
    """Publish one raw Open-Meteo response to RabbitMQ. Raises if the broker is unreachable."""
    params = pika.URLParameters(rabbitmq_url)
    params.socket_timeout = 5
    connection = pika.BlockingConnection(params)
    try:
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
    finally:
        connection.close()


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
    """Fetch one live Open-Meteo response and queue it for consumer.py."""
    logger.info("--- Polling live Open-Meteo API ---")
    data = fetch_live_data()
    envelope = {
        "published_at": datetime.now(timezone.utc).isoformat(),
        "source": "open-meteo-live-worker",
        "payload": data,
    }
    publish_to_rabbitmq(envelope)
    hourly_count = len(data["hourly"]["time"])
    logger.info("Queued live response (1 current + %d hourly readings).", hourly_count)
    return hourly_count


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
