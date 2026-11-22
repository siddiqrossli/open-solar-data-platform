"""
Unit and integration tests for Machine Learning Solar Forecasting Pipeline.
"""

import sys
from pathlib import Path

import pytest
import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from ml import train, predict


@pytest.fixture
def sample_weather_df():
    times = pd.date_range("2026-11-14 00:00", periods=24, freq="h", tz="Asia/Kuala_Lumpur")
    return pd.DataFrame({
        "observation_time": times,
        "latitude": 3.1390,
        "longitude": 101.6869,
        "temperature_c": np.linspace(24.0, 33.0, 24),
        "relative_humidity_pct": np.linspace(85.0, 55.0, 24),
        "cloud_cover_pct": np.random.uniform(10, 80, 24),
        "wind_speed_kmh": np.random.uniform(5, 15, 24),
        "shortwave_radiation_w_m2": np.maximum(0, np.sin(np.pi * (times.hour - 7) / 12) * 800),
    })


def test_calculate_solar_proxy():
    # Nighttime hours must be zero
    assert train.calculate_solar_proxy(0.0) == 0.0
    assert train.calculate_solar_proxy(5.0) == 0.0
    assert train.calculate_solar_proxy(22.0) == 0.0

    # Solar noon (around 12:45 to 13:00) should be near peak 1.0
    solar_noon = train.calculate_solar_proxy(12.75)
    assert 0.95 <= solar_noon <= 1.0


def test_engineer_features_adds_cyclic_and_proxy_columns(sample_weather_df):
    fe_df = train.engineer_features(sample_weather_df)

    assert "hour" in fe_df.columns
    assert "hour_sin" in fe_df.columns
    assert "hour_cos" in fe_df.columns
    assert "solar_proxy" in fe_df.columns

    # Verify cyclic math
    noon_row = fe_df[fe_df["hour"] == 12.0].iloc[0]
    assert np.isclose(noon_row["hour_sin"], 0.0, atol=1e-3)
    assert np.isclose(noon_row["hour_cos"], -1.0, atol=1e-3)


def test_calculate_pv_power():
    # 0 radiation = 0 power
    assert predict.calculate_pv_power(0.0) == 0.0
    assert predict.calculate_pv_power(-50.0) == 0.0

    # Under standard test conditions (STC: 1000 W/m2, 25C) for a 10 kW system with PR=0.80:
    # P = 10 * (1000/1000) * (1 - 0) * 0.80 = 8.0 kW
    stc_power = predict.calculate_pv_power(
        irradiance_w_m2=1000.0,
        ambient_temp_c=25.0,
        rated_capacity_kw=10.0,
        performance_ratio=0.80,
    )
    assert np.isclose(stc_power, 8.0, atol=0.01)

    # Temperature derating: hotter temperature reduces efficiency
    hot_power = predict.calculate_pv_power(
        irradiance_w_m2=1000.0,
        ambient_temp_c=35.0,
        rated_capacity_kw=10.0,
        performance_ratio=0.80,
    )
    assert hot_power < stc_power


def test_prepare_inference_features(sample_weather_df):
    features = predict.prepare_inference_features(sample_weather_df, train.FEATURE_COLS)
    assert list(features.columns) == train.FEATURE_COLS
    assert len(features) == 24


def test_prepare_inference_features_uses_local_hours_for_utc_timestamps(sample_weather_df):
    # Postgres returns TIMESTAMPTZ in UTC; 04:00 UTC is noon in Kuala Lumpur.
    df = sample_weather_df.copy()
    df["observation_time"] = pd.to_datetime(["2026-11-21T04:00:00Z"] * len(df), utc=True)
    features = predict.prepare_inference_features(df, train.FEATURE_COLS)
    assert (features["hour"] == 12.0).all()
    assert (features["solar_proxy"] > 0.9).all()
