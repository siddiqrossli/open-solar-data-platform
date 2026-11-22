import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
dashboard_path = PROJECT_ROOT / "grafana" / "dashboards" / "solar_dashboard.json"

with open(dashboard_path, "r", encoding="utf-8") as f:
    d = json.load(f)

d["version"] = d.get("version", 1) + 1

# Update global time range to cover full historical + forecast data
d["time"] = {
    "from": "now-7d",
    "to": "now+3d"
}

DATASOURCE_CONFIG = {
    "type": "grafana-postgresql-datasource",
    "uid": "PostgreSQL-Solar"
}

# Recursively update all datasources in panels and targets
for panel in d.get("panels", []):
    if panel.get("type") != "row":
        panel["datasource"] = DATASOURCE_CONFIG
        for target in panel.get("targets", []):
            target["datasource"] = DATASOURCE_CONFIG

with open(dashboard_path, "w", encoding="utf-8") as f:
    json.dump(d, f, indent=2)

print("Successfully updated all dashboard panels and targets to use PostgreSQL-Solar datasource!")
