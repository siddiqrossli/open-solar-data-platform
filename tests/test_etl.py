
import sys
import logging
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from importlib.util import spec_from_file_location, module_from_spec

import pytest


# ---------------------------------------------------------
# Load the ETL module
# ---------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ETL_PATH = (
    PROJECT_ROOT
    / "ingestion"
    / "open-meteo"
    / "etl.py"
)

sys.path.insert(0, str(PROJECT_ROOT))

spec = spec_from_file_location("etl", ETL_PATH)
etl = module_from_spec(spec)
spec.loader.exec_module(etl)


# ---------------------------------------------------------
# Sample data fixture
# ---------------------------------------------------------

@pytest.fixture
def sample_data():
    return {
        "latitude": 3.1282952,
        "longitude": 101.68548,
        "hourly": {
            "time": [
                "2026-10-02T00:00",
                "2026-10-02T01:00",
            ],
            "temperature_2m": [26.1, 26.2],
            "relative_humidity_2m": [80, 81],
            "cloud_cover": [20, 30],
            "wind_speed_10m": [5.0, 6.0],
            "shortwave_radiation": [0, 48],
            "direct_radiation": [0, 20],
            "diffuse_radiation": [0, 28],
        },
    }


# ---------------------------------------------------------
# Existing tests
# ---------------------------------------------------------

def test_transform_creates_expected_number_of_records(sample_data):
    records = etl.transform(sample_data)

    assert len(records) == 2


def test_transform_preserves_malaysia_timezone(sample_data):
    record = etl.transform(sample_data)[0]
    timestamp = record["observation_time"]

    assert timestamp.utcoffset().total_seconds() == 8 * 3600

    expected_utc = datetime(
        2026, 10, 1, 16, 0,
        tzinfo=ZoneInfo("UTC"),
    )

    assert timestamp.astimezone(ZoneInfo("UTC")) == expected_utc


def test_valid_records_pass_validation(sample_data):
    records = etl.transform(sample_data)

    valid, invalid = etl.validate(records)

    assert len(valid) == 2
    assert len(invalid) == 0


def test_invalid_latitude_is_rejected(sample_data):
    records = etl.transform(sample_data)
    records[0]["latitude"] = 120

    valid, invalid = etl.validate(records)

    assert len(valid) == 1
    assert len(invalid) == 1
    assert "Invalid latitude" in invalid[0]["error"]


# ---------------------------------------------------------
# Error-handling tests
# ---------------------------------------------------------

def test_extract_raises_error_when_raw_file_is_missing(monkeypatch, tmp_path):
    missing_file = tmp_path / "missing_weather.json"

    monkeypatch.setattr(etl, "RAW_FILE", missing_file)

    with pytest.raises(
        FileNotFoundError,
        match="Raw data file not found",
    ):
        etl.extract()


def test_load_logs_and_reraises_database_failure(
    monkeypatch,
    sample_data,
    caplog,
):
    records = etl.transform(sample_data)
    valid_records, invalid_records = etl.validate(records)

    assert not invalid_records
    assert len(valid_records) == 2

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def execute(self, query, parameters):
            raise RuntimeError("Simulated database failure")

    class FakeEngine:
        def __init__(self):
            self.disposed = False

        def begin(self):
            return FakeConnection()

        def dispose(self):
            self.disposed = True

    fake_engine = FakeEngine()

    monkeypatch.setattr(
        etl,
        "create_engine",
        lambda database_url: fake_engine,
    )

    with caplog.at_level(logging.ERROR, logger="open_meteo_etl"):
        with pytest.raises(
            RuntimeError,
            match="Simulated database failure",
        ):
            etl.load(valid_records)

    assert fake_engine.disposed
    assert any(
        "Failed to load records into PostgreSQL"
        in record.message
        for record in caplog.records
    )
