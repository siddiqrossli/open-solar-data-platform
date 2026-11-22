# Open Solar Data Platform

An end-to-end, event-driven data engineering platform that ingests weather and solar radiation data from the Open-Meteo API, buffers messages via RabbitMQ, validates records using Pydantic, stores time-series data in PostgreSQL, orchestrates workflows in n8n, and visualizes solar analytics in Grafana.

---

## Architecture Overview

```text
                  +-----------------------------------+
                  |        n8n Workflow Engine        |
                  |  (Scheduled Triggers & Alerts)    |
                  +-----------------+-----------------+
                                    |
                                    v
+------------------+     +--------------------+     +------------------------+
|  Open-Meteo API  | --> | Ingestion Producer | --> |    RabbitMQ Broker     |
| (Solar/Weather)  |     |   (Python/pika)    |     | (solar_weather_raw)    |
+------------------+     +--------------------+     +-----------+------------+
                                                                |
                                                                v
                                                    +------------------------+
                                                    |  ETL Consumer Worker   |
                                                    |  (Pydantic Validation) |
                                                    +-----+------------+-----+
                                                          |            |
                                      +-------------------+            | (Rejection)
                                      | (Valid)                        v
                                      v                        +-----------------+
                         +-------------------------+           | Quarantine Store|
                         |   PostgreSQL Database   |           | (invalid_*.json)|
                         | (weather_observations)  |           +-----------------+
                         +------------+------------+
                                      |
                                      v
                         +-------------------------+
                         |    Grafana Dashboard    |
                         | (Solar Curves & KPIs)   |
                         +-------------------------+
```

---

## Technology Stack

- **Python (3.11+)** — Ingestion producer, ETL consumer, data validation, and automated tests.
- **RabbitMQ (3-management)** — Asynchronous message broker decoupling ingestion from database processing.
- **PostgreSQL 17** — Persistent relational time-series storage with indexed timestamps and unique constraints.
- **Grafana** — Automated real-time observability dashboard displaying solar irradiance curves (GHI, DNI, DHI) and weather trends.
- **n8n** — Visual workflow automation for scheduled pipeline runs and anomaly/quarantine alert webhooks.
- **Pydantic (v2)** — Schema validation and physical boundary enforcement.
- **SQLAlchemy & psycopg3** — Connection pooling and idempotent PostgreSQL upserts (`ON CONFLICT DO UPDATE`).
- **Docker & Docker Compose** — Orchestrates the full infrastructure (`postgres`, `rabbitmq`, `grafana`, `n8n`) with one command.
- **pytest** — Comprehensive test suite covering message serialization, timezone math, and error recovery.

---

## Data Fields

The pipeline processes hourly solar and weather observations:

- `observation_time`: Observation timestamp in local Malaysia time (`Asia/Kuala_Lumpur`)
- `latitude` & `longitude`: Geographic coordinates
- `temperature_c`: Ambient 2m temperature (°C)
- `relative_humidity_pct`: Relative humidity (0–100%)
- `cloud_cover_pct`: Total cloud cover (0–100%)
- `wind_speed_kmh`: Wind speed at 10m (km/h)
- `shortwave_radiation_w_m2`: Global Horizontal Irradiance (GHI) in $W/m^2$
- `direct_radiation_w_m2`: Direct Normal Irradiance (DNI) in $W/m^2$
- `diffuse_radiation_w_m2`: Diffuse Horizontal Irradiance (DHI) in $W/m^2$
- `source`: Data provider identifier (`open-meteo`)
- `ingested_at`: UTC timestamp of database ingestion

---

## Quickstart Guide

### 1. Prerequisites

- Python 3.11+
- Docker Desktop
- Git

### 2. Configure Environment

Copy `.env.example` to `.env`:

```powershell
cp .env.example .env
```

Ensure `.env` contains:
```ini
DATABASE_URL=postgresql+psycopg://solar_user:solar_password@localhost:5432/solar_platform
RABBITMQ_URL=amqp://solar_user:solar_password@localhost:5672/
RABBITMQ_QUEUE=solar_weather_raw
```

### 3. Start Infrastructure with Docker Compose

Spin up PostgreSQL, RabbitMQ, Grafana, and n8n:

```powershell
docker compose up -d
```

### 4. Access Platform Web Consoles

| Service | URL | Credentials | Purpose |
| :--- | :--- | :--- | :--- |
| **Grafana Dashboard** | `http://localhost:3000` | `admin` / `admin` | Real-time solar charts, irradiance profiles, and data quality metrics |
| **RabbitMQ Management** | `http://localhost:15672` | `solar_user` / `solar_password` | Monitor message queues, message delivery rates, and consumer health |
| **n8n Automation** | `http://localhost:5678` | None | Visual low-code workflow pipeline and alert triggers |
| **Solar REST API** | `http://localhost:8000/docs` | None | Latest observations, 72h PV forecast, health |
| **PostgreSQL** | `localhost:5432` | `solar_user` / `solar_password` | Direct SQL database queries |

### 5. Run the Ingestion Producer & Consumer

#### Step A: Publish data to RabbitMQ
```powershell
.\.venv\Scripts\python ingestion/open-meteo/producer.py
```
*(Optionally publish from local raw JSON without internet: `.\.venv\Scripts\python ingestion/open-meteo/producer.py --from-file`)*

#### Step B: Start the Consumer to process messages and load PostgreSQL
```powershell
.\.venv\Scripts\python ingestion/open-meteo/consumer.py --single-batch
```
*(Or keep the consumer continuously listening as a background daemon: `.\.venv\Scripts\python ingestion/open-meteo/consumer.py`)*

---

## Automated Tests

Run the full automated test suite (35 unit and integration tests):

```powershell
.\.venv\Scripts\python -m pytest tests/ -v
```

Tests verify:
- Ingestion data transformations and timezone preservation.
- Pydantic physical boundary rejection and quarantine handling.
- Message serialization, RabbitMQ queue durability, and persistent delivery modes.
- Consumer message acknowledgment (`basic_ack`) and error handling (`basic_nack`).
- Database failure recovery and structured logging.
- REST API responses, PV yield aggregation, input validation and 503 health degradation.

Lint with ruff (config in `ruff.toml`):

```powershell
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\ruff check .
```

### Continuous Integration

`.github/workflows/ci.yml` runs on every push to `main` and every pull request:

1. **Lint**: `ruff check .`
2. **Tests**: `pytest` on Python 3.11 and 3.13 (JUnit report uploaded as an artifact)
3. **Config validation**: `docker compose config` and JSON validity of the n8n workflow and Grafana dashboard
4. **Docker build**: builds `Dockerfile.worker` and `Dockerfile.api` (after lint and tests pass) and smoke-tests the API image

---

## REST API (FastAPI)

The `api` service in Docker Compose serves on port 8000 (interactive docs at `http://localhost:8000/docs`). To run it locally instead:

```powershell
.\.venv\Scripts\uvicorn api.main:app --reload --port 8000
```

| Endpoint | Description |
| :--- | :--- |
| `GET /api/v1/observations/latest?source=open-meteo` | Most recent observation at or before now (GHI/DNI/DHI, temperature, humidity, cloud, wind), timestamps in `Asia/Kuala_Lumpur`. 404 if the table is empty. |
| `GET /api/v1/forecast/pv?hours=72&model_name=...` | Hourly `predicted_pv_power_kw` from `solar_predictions` for the next `hours` (1–168, default 72) starting at the current hour, plus `total_energy_kwh`, `peak_power_kw` and `peak_time`. Defaults to the most recently run model. |
| `GET /api/v1/health` | Probes PostgreSQL (`SELECT 1`) and RabbitMQ (AMQP connect). 200 when both are up, 503 with per-component detail otherwise. |

---

## Forecast Alerts (Telegram / Slack)

The n8n workflow (`n8n/workflows/solar_pipeline_workflow.json`) evaluates every hourly Open-Meteo fetch and sends a plain-text alert when:

- **Severe cloud attenuation**: 3 or more consecutive daylight hours with cloud cover ≥ 80% and GHI at least 70% below a clear-sky proxy (1000 W/m² × solar elevation proxy).
- **High heat derating**: any daylight hour where `γ × (T − 25) ≥ 3.6%` (ambient ≥ 34 °C with γ = 0.004), matching `ml/predict.py`.
- **Ingestion failure**: Open-Meteo is unreachable or returns no hourly records (CRITICAL).

Thresholds live in the `CFG` block at the top of the *Evaluate Solar KPIs & Forecast Risk* node.

To enable a channel, set these in `.env` (blank disables it), then recreate n8n with `docker compose up -d n8n`:

```env
TELEGRAM_BOT_TOKEN=123456:ABC...   # from @BotFather
TELEGRAM_CHAT_ID=123456789         # your chat or group id
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
```

Then import the workflow in n8n (*Workflows → Import from File*, the file is mounted at `/data/workflows/solar_pipeline_workflow.json`) and activate it.

---

## Presentation Demo Flow for Supervisor

1. **Architecture Explanation**: Walk through the decoupled producer-queue-consumer diagram.
2. **RabbitMQ Live Demo**: Open `http://localhost:15672`, run `producer.py`, and show the message appearing in `solar_weather_raw`.
3. **Consumer Execution**: Run `consumer.py` to demonstrate consumption, validation, quarantine checks, and PostgreSQL upsert.
4. **Grafana Live Dashboard**: Open `http://localhost:3000` and present the interactive solar radiation profiles and weather correlations.
5. **n8n Workflow**: Open `http://localhost:5678` and demonstrate the visual automated schedule and alerting pipeline.
