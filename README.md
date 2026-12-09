<div align="center">

# Open Solar Data Platform

An event-driven data pipeline that collects solar and weather data for Malaysia, validates it, stores it in PostgreSQL, forecasts PV output and shows it all live in Grafana.

<img src="https://skillicons.dev/icons?i=py,fastapi,postgres,rabbitmq,grafana,docker,sklearn,githubactions,azure" alt="Python, FastAPI, PostgreSQL, RabbitMQ, Grafana, Docker, scikit-learn, GitHub Actions, Azure" />

[Live dashboard](https://70.153.144.233.sslip.io/) · [Live API docs](https://api.70.153.144.233.sslip.io/docs) · [Deployment guide](deploy/DEPLOY.md)

</div>

## Overview

The platform pulls hourly solar radiation and weather data from the Open-Meteo API, sends it through RabbitMQ, validates every record with Pydantic and loads clean data into PostgreSQL. Invalid records are set aside in a quarantine store instead of being lost. On top of the data sit a machine learning forecast of PV power, a FastAPI service, a Grafana dashboard and n8n workflows that send Telegram alerts.

The whole stack starts with one `docker compose` command and runs 24/7 on a single Azure VM.

## Architecture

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

## Features

- **Live ingestion:** a worker publishes Open-Meteo data to RabbitMQ every 60 seconds.
- **Validation and quarantine:** Pydantic enforces physical limits on every field. Rejected records are written to `invalid_*.json` files.
- **Idempotent loading:** SQLAlchemy and psycopg 3 upsert into PostgreSQL with `ON CONFLICT DO UPDATE`, so replays never create duplicates.
- **Reliable messaging:** durable queues, persistent delivery, and explicit `basic_ack` / `basic_nack` handling in the consumer.
- **PV forecast:** a Histogram Gradient Boosting model, compared against a Ridge regression baseline, predicts hourly irradiance. The prediction script converts it to PV power for a 10 kWp array and stores it in `solar_predictions`.
- **REST API:** latest observation, 72-hour PV forecast and a health check that probes the database, broker and data freshness.
- **Grafana dashboard:** solar irradiance curves (GHI, DNI, DHI) and weather trends, with a public read-only view.
- **Telegram alerts:** n8n checks the forecast and platform health every hour.
- **Tested and linted in CI:** 41 pytest tests and ruff on every push and pull request.

### Forecast model results

From `models/model_metrics.json` (1,728 training and 432 test samples, chronological split):

| Model | R² | MAE (W/m²) | RMSE (W/m²) |
| :--- | :---: | :---: | :---: |
| Ridge regression (baseline) | 0.9688 | 31.05 | 47.82 |
| Histogram Gradient Boosting | **0.9988** | **5.14** | **9.25** |

## Tech stack

| Area | Tools |
| :--- | :--- |
| Language | Python 3.11+ |
| Messaging | RabbitMQ (pika) |
| Validation | Pydantic v2 |
| Database | PostgreSQL 17, SQLAlchemy, psycopg 3 |
| API | FastAPI, Uvicorn |
| Machine learning | scikit-learn, pandas |
| Dashboards | Grafana |
| Automation and alerts | n8n, Telegram |
| Infrastructure | Docker, Docker Compose, Caddy (HTTPS), Azure VM |
| Quality | pytest, ruff, GitHub Actions |

## Data fields

Each hourly observation stores:

| Field | Description |
| :--- | :--- |
| `observation_time` | Observation time in Malaysia local time (`Asia/Kuala_Lumpur`) |
| `latitude`, `longitude` | Location |
| `temperature_c` | Air temperature at 2 m (°C) |
| `relative_humidity_pct` | Relative humidity (0–100%) |
| `cloud_cover_pct` | Total cloud cover (0–100%) |
| `wind_speed_kmh` | Wind speed at 10 m (km/h) |
| `shortwave_radiation_w_m2` | Global Horizontal Irradiance (GHI), W/m² |
| `direct_radiation_w_m2` | Direct Normal Irradiance (DNI), W/m² |
| `diffuse_radiation_w_m2` | Diffuse Horizontal Irradiance (DHI), W/m² |
| `source` | Data provider (`open-meteo`) |
| `ingested_at` | UTC time the record was loaded |

## Getting started

### Prerequisites

- Python 3.11+
- Docker Desktop
- Git

### 1. Configure the environment

Copy `.env.example` to `.env` and replace every `change-me` and the Telegram values. Docker Compose refuses to start while a required value is missing.

```bash
cp .env.example .env
```

### 2. Start the platform

```bash
docker compose up -d --build
```

This starts PostgreSQL, RabbitMQ, the live worker (Open-Meteo to RabbitMQ every 60 s), the consumer (RabbitMQ to validation to PostgreSQL), the API, Grafana and n8n. A one-shot `n8n-import` container imports and activates the alert workflow from `n8n/workflows/` on every start.

**Upgrading an existing local volume:** the read-only `grafana_reader` role is only created when the Postgres volume is first initialised. If your volume already existed, create it once with:

```bash
docker compose exec postgres bash /docker-entrypoint-initdb.d/02_grafana_reader.sh
```

### 3. Open the services

`.env.example` sets `COMPOSE_PROFILES=data,apps`, which runs the whole stack on one machine. All ports are bound to `127.0.0.1` only. On a server, reach RabbitMQ, n8n and PostgreSQL through an SSH tunnel; only Grafana and the API are published through Caddy.

| Service | URL | Credentials | Purpose |
| :--- | :--- | :--- | :--- |
| Grafana | `http://localhost:3001` | anonymous read-only, or `admin` / `GRAFANA_ADMIN_PASSWORD` | Solar charts, irradiance profiles and data quality |
| RabbitMQ Management | `http://localhost:15672` | `solar_user` / `RABBITMQ_PASSWORD` | Queues, delivery rates and consumer health |
| n8n | `http://localhost:5678` | create the owner account on first visit | Workflows and Telegram alerts |
| Solar REST API | `http://localhost:8000/docs` | none | Latest observations, 72 h PV forecast, health |
| PostgreSQL | `localhost:5432` | `solar_user` / `POSTGRES_PASSWORD` | Direct SQL queries |

### 4. Run the producer and consumer by hand (optional)

Docker Compose already runs both continuously. To demo them from the host, set `DATABASE_URL` and `RABBITMQ_URL` in `.env`, then:

```bash
# Publish data to RabbitMQ (add --from-file to use saved raw JSON without internet)
python ingestion/open-meteo/producer.py

# Consume one batch and load PostgreSQL (drop --single-batch to keep listening)
python ingestion/open-meteo/consumer.py --single-batch
```

## REST API

The `api` service serves on port 8000, with interactive docs at `/docs`. To run it outside Docker:

```bash
uvicorn api.main:app --reload --port 8000
```

| Endpoint | Description |
| :--- | :--- |
| `GET /api/v1/observations/latest?source=open-meteo` | Most recent observation at or before now (GHI, DNI, DHI, temperature, humidity, cloud, wind), in `Asia/Kuala_Lumpur` time. 404 if the table is empty. |
| `GET /api/v1/forecast/pv?hours=72&model_name=...` | Hourly `predicted_pv_power_kw` for the next `hours` (1–168, default 72) from the current hour, plus `total_energy_kwh`, `peak_power_kw` and `peak_time`. Defaults to the most recently run model. |
| `GET /api/v1/health` | Checks PostgreSQL (`SELECT 1`), RabbitMQ (AMQP connect) and ingestion freshness (newest `ingested_at` younger than `MAX_DATA_AGE_SECONDS`, default 600). 200 when all pass, 503 with per-component detail otherwise. |

## Telegram alerts

The n8n workflow (`n8n/workflows/solar_pipeline_workflow.json`) runs hourly and sends a Telegram message when:

- **Severe cloud attenuation:** 3 or more consecutive daylight hours with cloud cover ≥ 80% and GHI at least 70% below a clear-sky proxy (1000 W/m² × solar elevation proxy).
- **High heat derating:** any daylight hour where `γ × (T − 25) ≥ 3.6%` (ambient ≥ 34 °C with γ = 0.004), matching `ml/predict.py`.
- **Ingestion failure:** Open-Meteo is unreachable or returns no hourly records (critical).
- **Platform unhealthy:** `/api/v1/health` returns 503 (database, broker, or no new data for 10 minutes) or the API does not answer (critical).

Each forecast risk is sent once. The workflow remembers which forecast hours it has already alerted on (in workflow static data, which n8n keeps only for the active workflow, not for manual test runs), and a window is sent again only if it gains new hours. Health alerts repeat every hour until the platform recovers.

Thresholds live in the `CFG` block at the top of the *Evaluate Solar KPIs & Forecast Risk* node. Set `TELEGRAM_BOT_TOKEN` (from @BotFather) and `TELEGRAM_CHAT_ID` in `.env`; the workflow is imported and activated automatically on `docker compose up`.

## Testing and CI

Run the 41 unit and integration tests:

```bash
python -m pytest tests/ -v
```

They cover:

- Ingestion transformations and timezone handling.
- Pydantic boundary rejection and quarantine handling.
- Message serialisation, queue durability and persistent delivery.
- Consumer acknowledgement (`basic_ack`) and error handling (`basic_nack`).
- Database failure recovery and structured logging.
- API responses, PV yield aggregation, input validation and 503 health degradation.
- The ML forecast.

Lint with ruff (config in `ruff.toml`):

```bash
pip install -r requirements-dev.txt
ruff check .
```

`.github/workflows/ci.yml` runs on every push to `main` and every pull request:

1. **Lint:** `ruff check .`
2. **Tests:** `pytest` on Python 3.11 and 3.13, with the JUnit report uploaded as an artifact
3. **Config validation:** `docker compose config`, plus JSON validity of the n8n workflow and Grafana dashboard
4. **Docker build:** builds `Dockerfile.worker` and `Dockerfile.api` after lint and tests pass, then smoke-tests the API image

## Deployment

The live instance runs on one Azure for Students B1ms VM, with Caddy providing free HTTPS on `<ip>.sslip.io`. Grafana and the API are public and read-only; everything else stays private. Compose profiles (`data`, `apps`, `public`) also allow splitting the stack across two smaller VMs. Full steps are in [deploy/DEPLOY.md](deploy/DEPLOY.md).

## Project structure

```text
.
├── ingestion/open-meteo/   # Producer, consumer, ETL and live worker
├── api/                    # FastAPI app, schemas and database queries
├── ml/                     # Model training and PV forecast
├── models/                 # Trained model and metrics
├── database/               # Schema and Grafana read-only role
├── grafana/                # Dashboard and provisioning
├── n8n/workflows/          # Alert workflow
├── deploy/                 # Caddyfile and deployment guide
├── scripts/                # Grafana maintenance scripts
├── tests/                  # pytest suite
├── docker-compose.yml
├── Dockerfile.api
└── Dockerfile.worker
```

## Data source

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). The free API is for non-commercial use with 10,000 calls a day; this platform uses about 1,500.

## Author

**Muhamad Siddiq Rossli** · [Portfolio](https://siddiqrossli.vercel.app/) · [GitHub](https://github.com/siddiqrossli)
