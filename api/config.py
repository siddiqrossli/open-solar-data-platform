"""Runtime configuration for the API service, read from the environment / .env."""

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

MALAYSIA_TIMEZONE = ZoneInfo("Asia/Kuala_Lumpur")


@dataclass(frozen=True)
class Settings:
    database_url: str
    rabbitmq_url: str
    health_timeout_seconds: float
    max_data_age_seconds: int


@lru_cache
def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://solar_user:solar_password@localhost:5432/solar_platform",
        ),
        rabbitmq_url=os.getenv(
            "RABBITMQ_URL",
            "amqp://solar_user:solar_password@localhost:5672/",
        ),
        health_timeout_seconds=float(os.getenv("HEALTH_TIMEOUT_SECONDS", "3")),
        # The worker polls every minute; 10 minutes without a new row means ingestion stopped.
        max_data_age_seconds=int(os.getenv("MAX_DATA_AGE_SECONDS", "600")),
    )
