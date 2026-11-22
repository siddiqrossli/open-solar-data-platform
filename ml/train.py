"""
Machine Learning Training Pipeline for Solar Irradiance Forecasting.

Trains and compares a Ridge Regression baseline against a
Histogram Gradient Boosting Regressor using historical hourly observations.
Follows ML best practices: chronological splitting, cyclic temporal encoding,
and rigorous error evaluation (R², MAE, RMSE).
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
import joblib
from sklearn.linear_model import Ridge
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import r2_score, mean_absolute_error, root_mean_squared_error

# =========================================================
# Configuration
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = PROJECT_ROOT / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)

MODEL_FILE = MODELS_DIR / "solar_forecast_model.joblib"
METRICS_FILE = MODELS_DIR / "model_metrics.json"

LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("ml_trainer")

MALAYSIA_TIMEZONE = ZoneInfo("Asia/Kuala_Lumpur")


# =========================================================
# Feature Engineering
# =========================================================

def calculate_solar_proxy(hour: float) -> float:
    """
    Approximate solar elevation angle factor for equatorial Malaysia (lat ~3°N).
    Sun rises ~07:00, peaks ~13:00, sets ~19:00.
    """
    if 6.5 <= hour <= 19.0:
        angle = np.pi * (hour - 6.5) / 12.5
        return float(np.sin(angle))
    return 0.0


def engineer_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Derive temporal and astronomical features from observation timestamps:
    - Hour of day (cyclical sine & cosine encoding)
    - Solar elevation proxy
    - Weather factors (temp, humidity, cloud cover, wind)
    """
    data = df.copy()

    if not pd.api.types.is_datetime64_any_dtype(data["observation_time"]):
        data["observation_time"] = pd.to_datetime(data["observation_time"])

    hours = data["observation_time"].dt.hour + data["observation_time"].dt.minute / 60.0
    data["hour"] = hours
    data["hour_sin"] = np.sin(2 * np.pi * hours / 24.0)
    data["hour_cos"] = np.cos(2 * np.pi * hours / 24.0)
    data["solar_proxy"] = hours.apply(calculate_solar_proxy)

    return data


FEATURE_COLS = [
    "hour",
    "hour_sin",
    "hour_cos",
    "solar_proxy",
    "temperature_c",
    "relative_humidity_pct",
    "cloud_cover_pct",
    "wind_speed_kmh",
]
TARGET_COL = "shortwave_radiation_w_m2"


# =========================================================
# Data Acquisition
# =========================================================

def fetch_historical_training_data(days: int = 90) -> pd.DataFrame:
    """
    Fetch historical solar observations from Open-Meteo Historical Archive API.
    Covers the last 90 days for Kuala Lumpur.
    """
    end_date = datetime.now(timezone.utc).date() - timedelta(days=2)
    start_date = end_date - timedelta(days=days)

    archive_url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude": 3.1390,
        "longitude": 101.6869,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "hourly": ",".join([
            "temperature_2m",
            "relative_humidity_2m",
            "cloud_cover",
            "wind_speed_10m",
            "shortwave_radiation",
            "direct_radiation",
            "diffuse_radiation",
        ]),
        "timezone": "Asia/Kuala_Lumpur",
    }

    try:
        logger.info("Fetching %d days of historical training data from Open-Meteo...", days)
        resp = requests.get(archive_url, params=params, timeout=30)
        resp.raise_for_status()
        raw = resp.json()
        hourly = raw["hourly"]

        df = pd.DataFrame({
            "observation_time": hourly["time"],
            "temperature_c": hourly["temperature_2m"],
            "relative_humidity_pct": hourly["relative_humidity_2m"],
            "cloud_cover_pct": hourly["cloud_cover"],
            "wind_speed_kmh": hourly["wind_speed_10m"],
            "shortwave_radiation_w_m2": hourly["shortwave_radiation"],
        })
        logger.info("Successfully fetched %d historical training observations.", len(df))
        return df

    except Exception as e:
        logger.warning("Historical API fetch failed (%s); generating synthetic training set.", e)
        return generate_synthetic_historical_data(days=days)


def generate_synthetic_historical_data(days: int = 60) -> pd.DataFrame:
    """Fallback synthetic dataset based on equatorial diurnal physical properties."""
    dates = pd.date_range(end=datetime.now(), periods=days * 24, freq="h", tz="Asia/Kuala_Lumpur")
    hours = dates.hour.values

    np.random.seed(42)
    clouds = np.random.uniform(10, 85, size=len(dates))
    temps = 24.0 + 8.0 * np.sin(np.pi * (hours - 8) / 14).clip(0, 1) + np.random.normal(0, 1, len(dates))
    humidity = 90.0 - 30.0 * (temps - 24.0) / 8.0 + np.random.normal(0, 3, len(dates))
    wind = np.random.uniform(4, 18, size=len(dates))

    # Solar irradiance curve modulated by cloud cover
    solar_base = np.maximum(0, np.sin(np.pi * (hours - 6.5) / 12.5)) * 950.0
    cloud_attenuation = 1.0 - (clouds / 100.0) * 0.65
    radiation = np.maximum(0, solar_base * cloud_attenuation + np.random.normal(0, 10, len(dates)))
    radiation[hours < 7] = 0.0
    radiation[hours >= 19] = 0.0

    return pd.DataFrame({
        "observation_time": dates,
        "temperature_c": temps,
        "relative_humidity_pct": humidity.clip(0, 100),
        "cloud_cover_pct": clouds.clip(0, 100),
        "wind_speed_kmh": wind,
        "shortwave_radiation_w_m2": radiation,
    })


# =========================================================
# Model Training & Evaluation
# =========================================================

def train_and_evaluate():
    """Execute training pipeline with model comparison."""
    logger.info("=" * 60)
    logger.info("STARTING SOLAR FORECAST MODEL TRAINING")
    logger.info("=" * 60)

    # 1. Acquire data
    df = fetch_historical_training_data(days=90)
    df = engineer_features(df)
    df = df.dropna(subset=[TARGET_COL] + FEATURE_COLS)

    # 2. Chronological split (80% train, 20% test)
    split_idx = int(len(df) * 0.8)
    train_df = df.iloc[:split_idx].copy()
    test_df = df.iloc[split_idx:].copy()

    X_train = train_df[FEATURE_COLS]
    y_train = train_df[TARGET_COL]
    X_test = test_df[FEATURE_COLS]
    y_test = test_df[TARGET_COL]

    logger.info("Training set: %d samples | Test set: %d samples", len(X_train), len(X_test))

    # 3. Model 1: Baseline (Ridge Linear Regression)
    baseline_model = Ridge(alpha=1.0)
    baseline_model.fit(X_train, y_train)
    y_pred_base = baseline_model.predict(X_test).clip(min=0.0)

    base_r2 = r2_score(y_test, y_pred_base)
    base_mae = mean_absolute_error(y_test, y_pred_base)
    base_rmse = root_mean_squared_error(y_test, y_pred_base)

    logger.info("--- Baseline (Ridge Regression) ---")
    logger.info("R² Score: %.4f | MAE: %.2f W/m² | RMSE: %.2f W/m²", base_r2, base_mae, base_rmse)

    # 4. Model 2: Production (Histogram Gradient Boosting Regressor)
    champion_model = HistGradientBoostingRegressor(
        max_iter=200,
        min_samples_leaf=15,
        learning_rate=0.08,
        random_state=42,
    )
    champion_model.fit(X_train, y_train)
    y_pred_champ = champion_model.predict(X_test).clip(min=0.0)

    # Apply nighttime physical clamp
    y_pred_champ[X_test["solar_proxy"] == 0.0] = 0.0

    champ_r2 = r2_score(y_test, y_pred_champ)
    champ_mae = mean_absolute_error(y_test, y_pred_champ)
    champ_rmse = root_mean_squared_error(y_test, y_pred_champ)

    logger.info("--- Champion (HistGradientBoostingRegressor) ---")
    logger.info("R² Score: %.4f | MAE: %.2f W/m² | RMSE: %.2f W/m²", champ_r2, champ_mae, champ_rmse)

    # 5. Serialize Champion Model
    joblib.dump({
        "model": champion_model,
        "features": FEATURE_COLS,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "model_name": "HistGradientBoostingRegressor",
    }, MODEL_FILE)
    logger.info("Champion model saved to: %s", MODEL_FILE)

    # 6. Save Evaluation Metrics
    metrics = {
        "training_timestamp": datetime.now(timezone.utc).isoformat(),
        "training_samples": len(X_train),
        "test_samples": len(X_test),
        "baseline_ridge": {
            "r2_score": round(base_r2, 4),
            "mae_w_m2": round(base_mae, 2),
            "rmse_w_m2": round(base_rmse, 2),
        },
        "champion_gradient_boosting": {
            "r2_score": round(champ_r2, 4),
            "mae_w_m2": round(champ_mae, 2),
            "rmse_w_m2": round(champ_rmse, 2),
        },
    }
    with open(METRICS_FILE, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)
    logger.info("Metrics saved to: %s", METRICS_FILE)

    return metrics


if __name__ == "__main__":
    train_and_evaluate()
