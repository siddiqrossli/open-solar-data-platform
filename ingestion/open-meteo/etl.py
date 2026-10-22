import os
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError
from sqlalchemy import create_engine, text


# =========================================================
# Configuration
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Load .env from the project root
load_dotenv(PROJECT_ROOT / ".env")

RAW_FILE = (
    PROJECT_ROOT
    / "data"
    / "raw"
    / "open_meteo"
    / "weather.json"
)

QUARANTINE_FILE = (
    PROJECT_ROOT
    / "data"
    / "quarantine"
    / "invalid_weather_records.json"
)

# Read the connection string from the DATABASE_URL variable
DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError(
        "DATABASE_URL is missing. "
        "Ensure your .env file exists in the project root."
    )

MALAYSIA_TIMEZONE = ZoneInfo("Asia/Kuala_Lumpur")

# =========================================================
# Data validation model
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
# Extract
# =========================================================

def extract():
    """Read raw weather observations from the JSON file."""

    print("Reading raw Open-Meteo data...")

    if not RAW_FILE.exists():
        raise FileNotFoundError(
            f"Raw data file not found: {RAW_FILE}"
        )

    with RAW_FILE.open("r", encoding="utf-8") as file:
        return json.load(file)


# =========================================================
# Transform
# =========================================================

def transform(data):
    """Transform hourly API data into individual records."""

    hourly = data["hourly"]

    timestamps = hourly["time"]
    temperatures = hourly["temperature_2m"]
    humidity = hourly["relative_humidity_2m"]
    cloud_cover = hourly["cloud_cover"]
    wind_speed = hourly["wind_speed_10m"]

    shortwave = hourly["shortwave_radiation"]
    direct = hourly["direct_radiation"]
    diffuse = hourly["diffuse_radiation"]

    records = []

    for i in range(len(timestamps)):
        observation_time = datetime.fromisoformat(
            timestamps[i]
        )

        # Open-Meteo timestamps are local Malaysia time
        # when the API request uses Asia/Kuala_Lumpur.
        # Preserve any timezone already supplied.
        if observation_time.tzinfo is None:
            observation_time = observation_time.replace(
                tzinfo=MALAYSIA_TIMEZONE
            )

        record = {
            "observation_time": observation_time,
            "latitude": data["latitude"],
            "longitude": data["longitude"],
            "temperature_c": temperatures[i],
            "relative_humidity_pct": humidity[i],
            "cloud_cover_pct": cloud_cover[i],
            "wind_speed_kmh": wind_speed[i],
            "shortwave_radiation_w_m2": shortwave[i],
            "direct_radiation_w_m2": direct[i],
            "diffuse_radiation_w_m2": diffuse[i],
            "source": "open-meteo",
        }

        records.append(record)

    return records


# =========================================================
# Validation
# =========================================================

def validate(records):
    """Validate observations and separate invalid records."""

    valid_records = []
    invalid_records = []

    for record in records:
        try:
            validated = WeatherRecord.model_validate(record)

            # Geographic validation
            if not -90 <= validated.latitude <= 90:
                raise ValueError("Invalid latitude")

            if not -180 <= validated.longitude <= 180:
                raise ValueError("Invalid longitude")

            # Relative humidity must be between 0 and 100.
            if validated.relative_humidity_pct is not None:
                if not 0 <= validated.relative_humidity_pct <= 100:
                    raise ValueError("Invalid relative humidity")

            # Cloud cover must be between 0 and 100.
            if validated.cloud_cover_pct is not None:
                if not 0 <= validated.cloud_cover_pct <= 100:
                    raise ValueError("Invalid cloud cover")

            # Wind speed cannot be negative.
            if validated.wind_speed_kmh is not None:
                if validated.wind_speed_kmh < 0:
                    raise ValueError("Negative wind speed")

            # Solar radiation cannot be negative.
            radiation_fields = {
                "shortwave_radiation_w_m2":
                    validated.shortwave_radiation_w_m2,
                "direct_radiation_w_m2":
                    validated.direct_radiation_w_m2,
                "diffuse_radiation_w_m2":
                    validated.diffuse_radiation_w_m2,
            }

            for field_name, radiation in radiation_fields.items():
                if radiation is not None and radiation < 0:
                    raise ValueError(
                        f"Negative solar radiation: {field_name}"
                    )

            valid_records.append(validated)

        except (ValidationError, ValueError) as error:
            invalid_records.append({
                "record": record,
                "error": str(error),
            })

    return valid_records, invalid_records


# =========================================================
# Quarantine invalid records
# =========================================================

def quarantine_invalid_records(invalid_records):
    """Save invalid records and their validation errors to JSON."""

    if not invalid_records:
        print("No invalid records to quarantine.")
        return

    QUARANTINE_FILE.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    # This initial implementation replaces the previous
    # quarantine file on each run.
    with QUARANTINE_FILE.open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            invalid_records,
            file,
            indent=2,
            default=str,
        )

    print(
        f"Quarantined {len(invalid_records)} invalid records "
        f"to {QUARANTINE_FILE}"
    )


# =========================================================
# Load into PostgreSQL
# =========================================================

def load(records):
    """Insert new observations or update existing observations."""

    if not records:
        print("No valid records to load.")
        return

    engine = create_engine(DATABASE_URL)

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
            shortwave_radiation_w_m2 =
                EXCLUDED.shortwave_radiation_w_m2,
            direct_radiation_w_m2 =
                EXCLUDED.direct_radiation_w_m2,
            diffuse_radiation_w_m2 =
                EXCLUDED.diffuse_radiation_w_m2
    """)

    try:
        with engine.begin() as connection:
            for record in records:
                connection.execute(
                    upsert_query,
                    record.model_dump(),
                )
    finally:
        engine.dispose()

    print(
        f"Processed {len(records)} records "
        "(inserted or updated)."
    )


# =========================================================
# Pipeline
# =========================================================

def main():
    print("=" * 60)
    print("OPEN-METEO ETL PIPELINE")
    print("=" * 60)

    # Extract
    data = extract()

    # Transform
    records = transform(data)
    total_records = len(records)

    print(f"Records extracted: {total_records}")

    # Validate
    valid_records, invalid_records = validate(records)

    valid_count = len(valid_records)
    invalid_count = len(invalid_records)

    validation_rate = (
        valid_count / total_records * 100
        if total_records > 0
        else 0.0
    )

    print(f"Valid records: {valid_count}")
    print(f"Invalid records: {invalid_count}")
    print(f"Validation pass rate: {validation_rate:.2f}%")

    # Measure completeness of key weather fields
    quality_fields = [
        "temperature_c",
        "relative_humidity_pct",
        "cloud_cover_pct",
        "wind_speed_kmh",
        "shortwave_radiation_w_m2",
    ]

    if valid_records:
        total_values = len(valid_records) * len(quality_fields)

        populated_values = sum(
            getattr(record, field) is not None
            for record in valid_records
            for field in quality_fields
        )

        completeness = (
            populated_values / total_values * 100
        )
    else:
        completeness = 0.0

    print(f"Key-field completeness: {completeness:.2f}%")

    # Quarantine invalid records
    quarantine_invalid_records(invalid_records)

    # Load valid records
    if valid_records:
        load(valid_records)

    print("=" * 60)
    print("PIPELINE COMPLETED")
    print("=" * 60)


if __name__ == "__main__":
    main()
