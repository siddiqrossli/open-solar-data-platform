#!/bin/bash
# Runs once, on first start of an empty Postgres volume (after 01_schema.sql).
# Grafana is public, and a Viewer can send any SQL to its datasource, so Grafana
# connects as a role that can only read.
set -euo pipefail

psql -v ON_ERROR_STOP=1 -v reader_password="$GRAFANA_DB_PASSWORD" \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
CREATE ROLE grafana_reader LOGIN PASSWORD :'reader_password';
GRANT CONNECT ON DATABASE solar_platform TO grafana_reader;
GRANT USAGE ON SCHEMA public TO grafana_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO grafana_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE solar_user IN SCHEMA public GRANT SELECT ON TABLES TO grafana_reader;
SQL
