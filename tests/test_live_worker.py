"""
Unit and integration tests for the Continuous Live Worker.
"""

import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import MagicMock, patch
from importlib.util import spec_from_file_location, module_from_spec

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# Load live worker module
worker_path = PROJECT_ROOT / "ingestion" / "open-meteo" / "live_worker.py"
worker_spec = spec_from_file_location("live_worker", worker_path)
live_worker = module_from_spec(worker_spec)
worker_spec.loader.exec_module(live_worker)

consumer_path = PROJECT_ROOT / "ingestion" / "open-meteo" / "consumer.py"
consumer_spec = spec_from_file_location("consumer_for_worker_tests", consumer_path)
consumer = module_from_spec(consumer_spec)
consumer_spec.loader.exec_module(consumer)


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


def test_consumer_turns_live_worker_message_into_current_and_hourly_records(sample_live_api_response):
    """The worker's queued message must be loadable by consumer.py (1 current + 2 hourly)."""
    with patch.object(live_worker, "fetch_live_data", return_value=sample_live_api_response), \
         patch.object(live_worker, "publish_to_rabbitmq") as mock_rabbit:
        live_worker.run_single_cycle()

    envelope = mock_rabbit.call_args.args[0]
    body = json.dumps(envelope).encode("utf-8")
    channel, method = MagicMock(), MagicMock(delivery_tag=7)

    with patch.object(consumer, "load_to_postgres") as mock_load:
        consumer.process_message(channel, method, None, body)

    channel.basic_ack.assert_called_once_with(delivery_tag=7)
    channel.basic_nack.assert_not_called()
    loaded = mock_load.call_args.args[0]
    assert len(loaded) == 3
    assert loaded[0].source == "open-meteo-live"
    assert loaded[0].temperature_c == 32.4
    assert loaded[0].observation_time.tzinfo == ZoneInfo("Asia/Kuala_Lumpur")
    assert {r.source for r in loaded[1:]} == {"open-meteo"}


def test_run_single_cycle_publishes_raw_response_and_does_not_touch_database(sample_live_api_response):
    with patch.object(live_worker, "fetch_live_data", return_value=sample_live_api_response), \
         patch.object(live_worker, "publish_to_rabbitmq") as mock_rabbit:
        hourly_count = live_worker.run_single_cycle()

    assert hourly_count == 2
    mock_rabbit.assert_called_once()
    assert mock_rabbit.call_args.args[0]["payload"] == sample_live_api_response
    assert not hasattr(live_worker, "upsert_to_postgres")


def test_run_single_cycle_raises_when_broker_is_down(sample_live_api_response):
    with patch.object(live_worker, "fetch_live_data", return_value=sample_live_api_response), \
         patch.object(live_worker, "publish_to_rabbitmq", side_effect=ConnectionError("broker down")):
        with pytest.raises(ConnectionError):
            live_worker.run_single_cycle()


def test_refresh_predictions_calls_ml_pipeline_with_worker_database():
    with patch("ml.predict.generate_and_save_predictions", return_value=42) as mock_predict:
        count = live_worker.refresh_predictions()

    assert count == 42
    mock_predict.assert_called_once_with(live_worker.DATABASE_URL)
