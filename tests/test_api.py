"""
Tests for the FastAPI REST service. The repository is replaced with an
in-memory fake so these run without PostgreSQL or RabbitMQ.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from api.main import app, summarise_forecast  # noqa: E402
from api.repository import SolarRepository, get_repository  # noqa: E402


class FakeRepository:
    def __init__(self, observation=None, forecast_rows=None, db_error=None, broker_error=None,
                 stale_error=None):
        self.observation = observation
        self.forecast_rows = forecast_rows or []
        self.db_error = db_error
        self.broker_error = broker_error
        self.stale_error = stale_error
        self.forecast_calls = []
        self.observation_calls = []

    def latest_observation(self, source=None):
        self.observation_calls.append(source)
        return self.observation

    def pv_forecast(self, window_start, window_end, model_name=None):
        self.forecast_calls.append((window_start, window_end, model_name))
        return self.forecast_rows

    def check_database(self):
        if self.db_error:
            raise self.db_error

    def check_broker(self):
        if self.broker_error:
            raise self.broker_error

    def check_data_freshness(self):
        if self.stale_error:
            raise self.stale_error


@pytest.fixture
def client_with():
    def _make(repo):
        app.dependency_overrides[get_repository] = lambda: repo
        return TestClient(app)
    yield _make
    app.dependency_overrides.clear()


@pytest.fixture
def sample_observation():
    return {
        "observation_time": datetime(2026, 11, 21, 4, 0, tzinfo=timezone.utc),
        "latitude": 3.139,
        "longitude": 101.6869,
        "temperature_c": 31.2,
        "relative_humidity_pct": 72.0,
        "cloud_cover_pct": 40.0,
        "wind_speed_kmh": 8.4,
        "shortwave_radiation_w_m2": 680.0,
        "direct_radiation_w_m2": 420.0,
        "diffuse_radiation_w_m2": 260.0,
        "source": "open-meteo",
        "ingested_at": datetime(2026, 11, 21, 4, 1, tzinfo=timezone.utc),
    }


def _forecast_rows(start, powers):
    return [
        {
            "prediction_time": start + timedelta(hours=i),
            "predicted_radiation_w_m2": p * 125.0,
            "predicted_pv_power_kw": p,
            "model_name": "HistGradientBoostingRegressor",
        }
        for i, p in enumerate(powers)
    ]


# ---------------------------------------------------------
# Observations
# ---------------------------------------------------------

def test_latest_observation_returns_irradiance_in_local_time(client_with, sample_observation):
    repo = FakeRepository(observation=sample_observation)
    resp = client_with(repo).get("/api/v1/observations/latest")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ghi_w_m2"] == 680.0
    assert body["dni_w_m2"] == 420.0
    assert body["dhi_w_m2"] == 260.0
    assert body["temperature_c"] == 31.2
    # 04:00 UTC is 12:00 in Kuala Lumpur (UTC+8)
    assert body["observation_time"] == "2026-11-21T12:00:00+08:00"


def test_latest_observation_passes_source_filter(client_with, sample_observation):
    repo = FakeRepository(observation=sample_observation)
    client_with(repo).get("/api/v1/observations/latest", params={"source": "open-meteo"})
    assert repo.observation_calls == ["open-meteo"]


def test_latest_observation_404_when_table_empty(client_with):
    resp = client_with(FakeRepository(observation=None)).get("/api/v1/observations/latest")
    assert resp.status_code == 404


# ---------------------------------------------------------
# PV forecast
# ---------------------------------------------------------

def test_pv_forecast_totals_and_peak(client_with):
    start = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)
    repo = FakeRepository(forecast_rows=_forecast_rows(start, [0.0, 2.5, 6.0, 4.5]))
    resp = client_with(repo).get("/api/v1/forecast/pv")

    assert resp.status_code == 200
    body = resp.json()
    assert body["horizon_hours"] == 72
    assert body["point_count"] == 4
    assert body["total_energy_kwh"] == pytest.approx(13.0)
    assert body["peak_power_kw"] == 6.0
    assert body["peak_time"] == "2026-11-21T10:00:00+08:00"
    assert body["model_name"] == "HistGradientBoostingRegressor"


def test_pv_forecast_window_is_72h_from_current_hour(client_with):
    repo = FakeRepository()
    client_with(repo).get("/api/v1/forecast/pv")

    window_start, window_end, model_name = repo.forecast_calls[0]
    assert window_end - window_start == timedelta(hours=72)
    assert window_start.minute == 0 and window_start.second == 0
    assert abs(datetime.now(timezone.utc) - window_start) < timedelta(hours=1)
    assert model_name is None


def test_pv_forecast_custom_horizon_and_model(client_with):
    repo = FakeRepository()
    resp = client_with(repo).get("/api/v1/forecast/pv", params={"hours": 24, "model_name": "Ridge"})
    assert resp.status_code == 200
    window_start, window_end, model_name = repo.forecast_calls[0]
    assert window_end - window_start == timedelta(hours=24)
    assert model_name == "Ridge"


@pytest.mark.parametrize("hours", [0, 169, -5])
def test_pv_forecast_rejects_out_of_range_horizon(client_with, hours):
    resp = client_with(FakeRepository()).get("/api/v1/forecast/pv", params={"hours": hours})
    assert resp.status_code == 422


def test_pv_forecast_empty_returns_zero_yield(client_with):
    resp = client_with(FakeRepository()).get("/api/v1/forecast/pv")
    body = resp.json()
    assert resp.status_code == 200
    assert body["total_energy_kwh"] == 0.0
    assert body["peak_time"] is None
    assert body["points"] == []


def test_summarise_forecast_matches_pv_equation_scale():
    # A clear-sky KL day: ~8 daylight hours averaging 5 kW from a 10 kWp array ~= 40 kWh
    start = datetime(2026, 11, 21, tzinfo=timezone.utc)
    rows = _forecast_rows(start, [5.0] * 8)
    result = summarise_forecast(rows, start, start + timedelta(hours=72), 72)
    assert result.total_energy_kwh == pytest.approx(40.0)


# ---------------------------------------------------------
# Health
# ---------------------------------------------------------

def test_health_ok_when_all_dependencies_up(client_with):
    resp = client_with(FakeRepository()).get("/api/v1/health")
    body = resp.json()
    assert resp.status_code == 200
    assert body["status"] == "ok"
    assert body["components"]["database"]["status"] == "ok"
    assert body["components"]["broker"]["status"] == "ok"
    assert body["components"]["ingestion"]["status"] == "ok"


def test_health_503_when_ingestion_stale(client_with):
    repo = FakeRepository(stale_error=RuntimeError("Last observation ingested 900s ago."))
    resp = client_with(repo).get("/api/v1/health")
    body = resp.json()
    assert resp.status_code == 503
    assert body["components"]["ingestion"]["status"] == "error"
    assert "900s ago" in body["components"]["ingestion"]["detail"]


def _repo_with_last_ingested(value):
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.scalar.return_value = value
    return SolarRepository(engine=engine, rabbitmq_url="amqp://x", timeout_seconds=1)


def test_repository_freshness_passes_for_recent_row():
    _repo_with_last_ingested(datetime.now(timezone.utc) - timedelta(seconds=30)).check_data_freshness()


def test_repository_freshness_fails_for_old_row():
    with pytest.raises(RuntimeError, match="ingested"):
        _repo_with_last_ingested(datetime.now(timezone.utc) - timedelta(hours=1)).check_data_freshness()


def test_repository_freshness_fails_for_empty_table():
    with pytest.raises(RuntimeError, match="No observations"):
        _repo_with_last_ingested(None).check_data_freshness()


def test_health_503_when_broker_down(client_with):
    repo = FakeRepository(broker_error=ConnectionError("AMQP refused"))
    resp = client_with(repo).get("/api/v1/health")
    body = resp.json()
    assert resp.status_code == 503
    assert body["status"] == "degraded"
    assert body["components"]["database"]["status"] == "ok"
    assert body["components"]["broker"]["status"] == "error"
    assert "AMQP refused" in body["components"]["broker"]["detail"]


def test_health_503_when_database_down(client_with):
    repo = FakeRepository(db_error=RuntimeError("connection refused"))
    resp = client_with(repo).get("/api/v1/health")
    assert resp.status_code == 503
    assert resp.json()["components"]["database"]["status"] == "error"


# ---------------------------------------------------------
# Repository wiring (no live services)
# ---------------------------------------------------------

def test_repository_latest_observation_uses_engine():
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    conn.execute.return_value.mappings.return_value.first.return_value = {"source": "open-meteo"}

    repo = SolarRepository(engine=engine, rabbitmq_url="amqp://x", timeout_seconds=1)
    assert repo.latest_observation("open-meteo") == {"source": "open-meteo"}
    params = conn.execute.call_args.args[1]
    assert params == {"source": "open-meteo"}


def test_repository_check_broker_closes_connection(monkeypatch):
    fake_conn = MagicMock()
    monkeypatch.setattr("api.repository.pika.BlockingConnection", lambda params: fake_conn)
    SolarRepository(engine=MagicMock(), rabbitmq_url="amqp://u:p@localhost:5672/", timeout_seconds=1).check_broker()
    fake_conn.close.assert_called_once()
