"""
Unit and integration tests for the Continuous Live Worker.
"""

import sys
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import patch
from importlib.util import spec_from_file_location, module_from_spec

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# Load live worker module
worker_path = PROJECT_ROOT / "ingestion" / "open-meteo" / "live_worker.py"
worker_spec = spec_from_file_location("live_worker", worker_path)
live_worker = module_from_spec(worker_spec)
worker_spec.loader.exec_module(live_worker)


@pytest.fixture
def sample_live_api_response():
    return {
        "latitude": 3.1390,
        "longitude": 101.6869,
        "timezone": "Asia/Kuala_Lumpur",
        "current": {
            "time": "2026-11-14T16:30",
            "temperature_2m": 32.4,
            "relative_humidity_2m": 65.0,
            "cloud_cover": 40.0,
            "wind_speed_10m": 12.0,
            "shortwave_radiation": 580.0,
            "direct_radiation": 350.0,
            "diffuse_radiation": 230.0,
        },
        "hourly": {
            "time": ["2026-11-14T16:00", "2026-11-14T17:00"],
            "temperature_2m": [32.0, 31.0],
            "relative_humidity_2m": [66.0, 70.0],
            "cloud_cover": [42.0, 55.0],
            "wind_speed_10m": [11.0, 10.0],
            "shortwave_radiation": [600.0, 300.0],
            "direct_radiation": [380.0, 150.0],
            "diffuse_radiation": [220.0, 150.0],
        },
    }


def test_parse_observations_extracts_both_current_and_hourly(sample_live_api_response):
    records = live_worker.parse_observations(sample_live_api_response)
    # 1 current observation + 2 hourly observations = 3 records
    assert len(records) == 3

    current_record = records[0]
    assert current_record["source"] == "open-meteo-live"
    assert current_record["temperature_c"] == 32.4
    assert current_record["shortwave_radiation_w_m2"] == 580.0
    assert current_record["observation_time"].tzinfo == ZoneInfo("Asia/Kuala_Lumpur")


def test_validate_records_rejects_out_of_bounds_data(sample_live_api_response):
    records = live_worker.parse_observations(sample_live_api_response)
    # Corrupt one record with impossible relative humidity
    records[0]["relative_humidity_pct"] = 150.0

    valid, invalid = live_worker.validate_records(records)
    assert len(valid) == 2
    assert len(invalid) == 1
    assert "Relative humidity out of bounds" in invalid[0]["error"]


def test_run_single_cycle_executes_end_to_end(sample_live_api_response):
    with patch.object(live_worker, "fetch_live_data", return_value=sample_live_api_response), \
         patch.object(live_worker, "publish_to_rabbitmq") as mock_rabbit, \
         patch.object(live_worker, "upsert_to_postgres") as mock_postgres:

        valid_count = live_worker.run_single_cycle()

    assert valid_count == 3
    mock_rabbit.assert_called_once()
    mock_postgres.assert_called_once()


def test_refresh_predictions_calls_ml_pipeline_with_worker_database():
    with patch("ml.predict.generate_and_save_predictions", return_value=42) as mock_predict:
        count = live_worker.refresh_predictions()

    assert count == 42
    mock_predict.assert_called_once_with(live_worker.DATABASE_URL)
