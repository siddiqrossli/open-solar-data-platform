"""
Machine Learning Inference & PV Power Calculation Pipeline.

Loads the trained solar forecast model, predicts hourly solar irradiance (W/m²),
calculates estimated photovoltaic power generation (kW) for a 10 kWp solar array,
and upserts the predictions into the PostgreSQL 'solar_predictions' table.
"""

import os
import sys
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# =========================================================
# Configuration
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

MODEL_FILE = PROJECT_ROOT / "models" / "solar_forecast_model.joblib"
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://solar_user:solar_password@localhost:5432/solar_platform",
)

MALAYSIA_TIMEZONE = ZoneInfo("Asia/Kuala_Lumpur")

LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("ml_predictor")


# =========================================================
# Solar Engineering PV Calculation
# =========================================================

def calculate_pv_power(
    irradiance_w_m2: float,
    ambient_temp_c: float = 28.0,
    rated_capacity_kw: float = 10.0,
    temp_coefficient: float = 0.004,
    performance_ratio: float = 0.80,
) -> float:
    """
    Calculate estimated PV electrical power output (kW) using standard solar equations:
    P = P_rated * (GHI / 1000) * [1 - gamma * (T_ambient - 25)] * PR
    """
    if irradiance_w_m2 <= 0.0:
        return 0.0

    # Cell temperature runs ~25°C hotter than ambient under full sun
    temp_derating = 1.0 - temp_coefficient * max(0.0, ambient_temp_c - 25.0)
    power_kw = rated_capacity_kw * (irradiance_w_m2 / 1000.0) * temp_derating * performance_ratio
    return round(float(max(0.0, power_kw)), 3)


# =========================================================
# Feature Engineering for Inference
# =========================================================

def calculate_solar_proxy(hour: float) -> float:
    if 6.5 <= hour <= 19.0:
        angle = np.pi * (hour - 6.5) / 12.5
        return float(np.sin(angle))
    return 0.0


def prepare_inference_features(df: pd.DataFrame, feature_cols: list[str]) -> pd.DataFrame:
    data = df.copy()
    if not pd.api.types.is_datetime64_any_dtype(data["observation_time"]):
        data["observation_time"] = pd.to_datetime(data["observation_time"])

    # The model was trained on naive Kuala Lumpur local times, but Postgres
    # returns TIMESTAMPTZ values in UTC. Convert so hour features match training.
    if data["observation_time"].dt.tz is not None:
        data["observation_time"] = data["observation_time"].dt.tz_convert(MALAYSIA_TIMEZONE)

    hours = data["observation_time"].dt.hour + data["observation_time"].dt.minute / 60.0
    data["hour"] = hours
    data["hour_sin"] = np.sin(2 * np.pi * hours / 24.0)
    data["hour_cos"] = np.cos(2 * np.pi * hours / 24.0)
    data["solar_proxy"] = hours.apply(calculate_solar_proxy)

    return data[feature_cols]


# =========================================================
# Prediction & Database Upsert
# =========================================================

def load_observations_from_db(database_url: str = DATABASE_URL) -> pd.DataFrame:
    """Query recent observations from PostgreSQL."""
    engine = create_engine(database_url)
    query = """
        SELECT
            observation_time,
            latitude,
            longitude,
            temperature_c,
            relative_humidity_pct,
            cloud_cover_pct,
            wind_speed_kmh,
            shortwave_radiation_w_m2
        FROM weather_observations
        ORDER BY observation_time;
    """
    try:
        with engine.connect() as conn:
            df = pd.read_sql(query, conn)
        logger.info("Loaded %d observations from PostgreSQL for inference.", len(df))
        return df
    finally:
        engine.dispose()


def generate_and_save_predictions(database_url: str = DATABASE_URL):
    """Run model inference and persist predictions to PostgreSQL."""
    if not MODEL_FILE.exists():
        raise FileNotFoundError(f"Trained model artifact not found at: {MODEL_FILE}. Run ml/train.py first.")

    model_bundle = joblib.load(MODEL_FILE)
    model = model_bundle["model"]
    feature_cols = model_bundle["features"]
    model_name = model_bundle.get("model_name", "HistGradientBoostingRegressor")

    df = load_observations_from_db(database_url)
    if df.empty:
        logger.warning("No observations found in database. Exiting predictor.")
        return 0

    # Fill any null values using forward fill
    df = df.ffill().bfill()

    X = prepare_inference_features(df, feature_cols)
    raw_predictions = model.predict(X).clip(min=0.0)

    # Apply nighttime physical zero-clamp
    raw_predictions[X["solar_proxy"] == 0.0] = 0.0

    df["predicted_radiation_w_m2"] = np.round(raw_predictions, 1)
    df["predicted_pv_power_kw"] = [
        calculate_pv_power(rad, temp)
        for rad, temp in zip(df["predicted_radiation_w_m2"], df["temperature_c"], strict=True)
    ]
    df["model_name"] = model_name

    # Upsert into PostgreSQL table 'solar_predictions'
    engine = create_engine(database_url)
    create_table_query = text("""
        CREATE TABLE IF NOT EXISTS solar_predictions (
            id BIGSERIAL PRIMARY KEY,
            prediction_time TIMESTAMPTZ NOT NULL,
            latitude DOUBLE PRECISION NOT NULL,
            longitude DOUBLE PRECISION NOT NULL,
            predicted_radiation_w_m2 DOUBLE PRECISION NOT NULL,
            predicted_pv_power_kw DOUBLE PRECISION NOT NULL,
            actual_radiation_w_m2 DOUBLE PRECISION,
            model_name VARCHAR(100) NOT NULL,
            generated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_solar_pred_time_model UNIQUE (prediction_time, model_name)
        );
        CREATE INDEX IF NOT EXISTS idx_solar_pred_time ON solar_predictions(prediction_time);
    """)

    upsert_query = text("""
        INSERT INTO solar_predictions (
            prediction_time,
            latitude,
            longitude,
            predicted_radiation_w_m2,
            predicted_pv_power_kw,
            actual_radiation_w_m2,
            model_name,
            generated_at
        )
        VALUES (
            :prediction_time,
            :latitude,
            :longitude,
            :predicted_radiation_w_m2,
            :predicted_pv_power_kw,
            :actual_radiation_w_m2,
            :model_name,
            CURRENT_TIMESTAMP
        )
        ON CONFLICT (prediction_time, model_name)
        DO UPDATE SET
            predicted_radiation_w_m2 = EXCLUDED.predicted_radiation_w_m2,
            predicted_pv_power_kw = EXCLUDED.predicted_pv_power_kw,
            actual_radiation_w_m2 = EXCLUDED.actual_radiation_w_m2,
            generated_at = CURRENT_TIMESTAMP;
    """)

    try:
        with engine.begin() as conn:
            conn.execute(create_table_query)
            for _, row in df.iterrows():
                conn.execute(upsert_query, {
                    "prediction_time": row["observation_time"],
                    "latitude": row["latitude"],
                    "longitude": row["longitude"],
                    "predicted_radiation_w_m2": float(row["predicted_radiation_w_m2"]),
                    "predicted_pv_power_kw": float(row["predicted_pv_power_kw"]),
                    "actual_radiation_w_m2": float(row["shortwave_radiation_w_m2"]) if pd.notnull(row["shortwave_radiation_w_m2"]) else None,
                    "model_name": row["model_name"],
                })

        total_pv_energy_kwh = df["predicted_pv_power_kw"].sum()
        logger.info(
            "Successfully saved %d predictions to PostgreSQL. Total estimated 72h PV yield: %.2f kWh.",
            len(df),
            total_pv_energy_kwh,
        )
        return len(df)

    finally:
        engine.dispose()


def main():
    try:
        generate_and_save_predictions()
    except Exception as e:
        logger.critical("ML Prediction pipeline failed: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
