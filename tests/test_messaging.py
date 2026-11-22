"""
Unit and integration tests for RabbitMQ Producer and Consumer.
"""

import sys
import json
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import MagicMock, patch

import pytest

from importlib.util import spec_from_file_location, module_from_spec

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# Load producer module
producer_path = PROJECT_ROOT / "ingestion" / "open-meteo" / "producer.py"
producer_spec = spec_from_file_location("producer", producer_path)
producer = module_from_spec(producer_spec)
producer_spec.loader.exec_module(producer)

# Load consumer module
consumer_path = PROJECT_ROOT / "ingestion" / "open-meteo" / "consumer.py"
consumer_spec = spec_from_file_location("consumer", consumer_path)
consumer = module_from_spec(consumer_spec)
consumer_spec.loader.exec_module(consumer)



@pytest.fixture
def sample_api_payload():
    return {
        "latitude": 3.1390,
        "longitude": 101.6869,
        "timezone": "Asia/Kuala_Lumpur",
        "hourly": {
            "time": ["2026-10-02T12:00", "2026-10-02T13:00"],
            "temperature_2m": [31.5, 32.0],
            "relative_humidity_2m": [70.0, 68.0],
            "cloud_cover": [45.0, 50.0],
            "wind_speed_10m": [8.5, 9.0],
            "shortwave_radiation": [650.0, 720.0],
            "direct_radiation": [400.0, 460.0],
            "diffuse_radiation": [250.0, 260.0],
        },
    }


# =========================================================
# Producer Tests
# =========================================================

def test_producer_read_from_file_loads_valid_json(tmp_path):
    dummy_file = tmp_path / "test_weather.json"
    dummy_data = {"test": 123, "hourly": {"time": []}}
    with dummy_file.open("w", encoding="utf-8") as f:
        json.dump(dummy_data, f)

    loaded = producer.read_from_file(dummy_file)
    assert loaded == dummy_data


def test_producer_publish_to_queue_sends_persistent_message(sample_api_payload):
    mock_channel = MagicMock()
    mock_connection = MagicMock()
    mock_connection.channel.return_value = mock_channel
    mock_connection.is_open = True

    with patch.object(producer, "get_rabbitmq_connection", return_value=(mock_connection, mock_channel)):
        success = producer.publish_to_queue(sample_api_payload, queue_name="test_queue")

    assert success is True
    mock_channel.queue_declare.assert_called_once_with(queue="test_queue", durable=True)
    mock_channel.basic_publish.assert_called_once()

    args, kwargs = mock_channel.basic_publish.call_args
    assert kwargs["routing_key"] == "test_queue"
    assert kwargs["properties"].delivery_mode == 2  # Persistent
    assert kwargs["properties"].content_type == "application/json"

    published_envelope = json.loads(kwargs["body"].decode("utf-8"))
    assert published_envelope["total_records"] == 2
    assert published_envelope["source"] == "open-meteo"
    mock_connection.close.assert_called_once()


# =========================================================
# Consumer Tests
# =========================================================

def test_consumer_transform_payload_creates_records_with_timezone(sample_api_payload):
    records = consumer.transform_payload(sample_api_payload)
    assert len(records) == 2

    first_record = records[0]
    assert first_record["latitude"] == 3.1390
    assert first_record["temperature_c"] == 31.5
    assert first_record["shortwave_radiation_w_m2"] == 650.0

    obs_time = first_record["observation_time"]
    assert obs_time.tzinfo == ZoneInfo("Asia/Kuala_Lumpur")


def test_consumer_validate_records_filters_invalid_data(sample_api_payload):
    records = consumer.transform_payload(sample_api_payload)

    # Invalidate one record with negative solar radiation
    records[1]["shortwave_radiation_w_m2"] = -50.0

    valid, invalid = consumer.validate_records(records)
    assert len(valid) == 1
    assert len(invalid) == 1
    assert "Negative solar radiation" in invalid[0]["error"]


def test_consumer_process_message_acks_on_success(sample_api_payload):
    mock_channel = MagicMock()
    mock_method = MagicMock(delivery_tag=42)
    mock_properties = MagicMock()

    body = json.dumps({"payload": sample_api_payload}).encode("utf-8")

    with patch.object(consumer, "load_to_postgres") as mock_load:
        consumer.process_message(mock_channel, mock_method, mock_properties, body)

    mock_load.assert_called_once()
    mock_channel.basic_ack.assert_called_once_with(delivery_tag=42)
    mock_channel.basic_nack.assert_not_called()


def test_consumer_process_message_nacks_on_critical_failure():
    mock_channel = MagicMock()
    mock_method = MagicMock(delivery_tag=99)
    mock_properties = MagicMock()

    corrupt_body = b"NOT_VALID_JSON"

    consumer.process_message(mock_channel, mock_method, mock_properties, corrupt_body)

    mock_channel.basic_nack.assert_called_once_with(delivery_tag=99, requeue=False)
    mock_channel.basic_ack.assert_not_called()
