# Open Solar Data Platform

An end-to-end data engineering project that ingests weather and solar radiation data from the Open-Meteo API, validates and transforms the records, and loads them into PostgreSQL.

## Project Overview

This project demonstrates the fundamentals of building a reliable data pipeline using Python, PostgreSQL, Docker, and automated testing.

The pipeline retrieves hourly environmental observations, applies data quality checks, quarantines invalid records, and loads valid records into a relational database.

## Architecture

```text
Open-Meteo API
      |
      v
Data Ingestion (Python)
      |
      v
Raw JSON Data
      |
      v
Transformation & Validation
      |
      +------> Invalid Records / Quarantine
      |
      v
PostgreSQL Database
      |
      v
SQL Queries & Data Analysis
```

## Technology Stack

- **Python** — ingestion, transformation, validation, and ETL logic
- **Open-Meteo API** — public weather and solar radiation data source
- **PostgreSQL** — persistent relational data storage
- **SQLAlchemy** — database connectivity and SQL execution
- **Pydantic** — record validation
- **Docker Compose** — reproducible PostgreSQL environment
- **pytest** — automated pipeline testing
- **Git** — version control

## Data Fields

The pipeline processes hourly observations including:

- Observation timestamp
- Latitude and longitude
- Temperature
- Relative humidity
- Cloud cover
- Wind speed
- Shortwave radiation
- Direct radiation
- Diffuse radiation

## Data Quality and Reliability

The pipeline includes:

- Schema and value validation
- Rejection of invalid records
- Quarantine handling for rejected records
- Validation pass-rate and key-field completeness reporting
- Idempotent database loading using a unique constraint and PostgreSQL upsert
- Automated tests for transformations, timezone handling, and validation

## Current Validation Results

The initial dataset contained 72 hourly records.

| Metric | Initial run |
|---|---:|
| Records extracted | 72 |
| Valid records | 72 |
| Invalid records | 0 |
| Validation pass rate | 100% |
| Key-field completeness | 100% |

These results describe the initial dataset and may change when new data is ingested.

## Getting Started

### Prerequisites

- Python 3.11 or later
- Docker Desktop
- Git

### 1. Clone the repository

```bash
git clone <YOUR_GITHUB_REPOSITORY_URL>
cd open-solar-data-platform
```

### 2. Create and activate a virtual environment

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```powershell
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a local `.env` file based on `.env.example`.

Set `DATABASE_URL` to your local PostgreSQL connection string. Do not commit `.env` or real credentials.

### 5. Start PostgreSQL

```powershell
docker compose up -d
```

### 6. Initialize the database schema

Run the SQL in `database/schema.sql` against the `solar_platform` database if the schema has not already been initialized.

### 7. Run the ingestion pipeline

```powershell
python ingestion/open-meteo/ingest.py
```

### 8. Run the ETL pipeline

```powershell
python ingestion/open-meteo/etl.py
```

### 9. Run automated tests

```powershell
python -m pytest tests/test_etl.py -v
```

## Project Status

The initial ingestion and ETL pipeline is working with PostgreSQL in Docker. The initial 72-record dataset has passed validation and the existing automated tests.

Planned improvements include:

- Scheduled orchestration with Apache Airflow
- Expanded data quality monitoring and historical quarantine reporting
- Analytical data modeling
- Batch processing with Apache Spark
- Streaming pipelines
- Cloud data warehouse integration
- CI/CD automation

## Data Source

Weather and solar radiation observations are sourced from the [Open-Meteo API](https://open-meteo.com/).

## Disclaimer

This project is intended for educational and portfolio purposes. It uses public environmental data and is not an official forecasting or energy-production system.
