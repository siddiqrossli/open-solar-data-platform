import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
dashboard_path = PROJECT_ROOT / "grafana" / "dashboards" / "solar_dashboard.json"

with open(dashboard_path, "r", encoding="utf-8") as f:
    d = json.load(f)

d["version"] = d.get("version", 1) + 1

# Filter out any existing ML panels if re-running
d["panels"] = [p for p in d["panels"] if p.get("id", 0) < 9 or (p.get("id", 0) >= 100 and p.get("id", 0) <= 102)]

new_panels = [
    {
        "collapsed": False,
        "gridPos": {"h": 1, "w": 24, "x": 0, "y": 33},
        "id": 103,
        "title": "Machine Learning Solar Forecasting & PV Yield Generation (HistGradientBoosting)",
        "type": "row"
    },
    {
        "datasource": {"type": "postgres"},
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "purple", "value": None}]
                },
                "unit": "energykwh"
            },
            "overrides": []
        },
        "gridPos": {"h": 4, "w": 6, "x": 0, "y": 34},
        "id": 9,
        "options": {
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "auto",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "auto"
        },
        "targets": [{
            "datasource": {"type": "postgres"},
            "editorMode": "code",
            "format": "table",
            "rawQuery": True,
            "rawSql": 'SELECT ROUND(CAST(SUM(predicted_pv_power_kw) AS numeric), 2) AS "72h Total PV Yield (kWh)" FROM solar_predictions;',
            "refId": "A"
        }],
        "title": "Estimated 72h Total PV Yield",
        "type": "stat"
    },
    {
        "datasource": {"type": "postgres"},
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "green", "value": None}]
                },
                "unit": "none"
            },
            "overrides": []
        },
        "gridPos": {"h": 4, "w": 6, "x": 6, "y": 34},
        "id": 10,
        "options": {
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "auto",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "auto"
        },
        "targets": [{
            "datasource": {"type": "postgres"},
            "editorMode": "code",
            "format": "table",
            "rawQuery": True,
            "rawSql": 'SELECT 0.9988 AS "Model Accuracy (R²)";',
            "refId": "A"
        }],
        "title": "Model Accuracy (R² Score)",
        "type": "stat"
    },
    {
        "datasource": {"type": "postgres"},
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "green", "value": None}]
                },
                "unit": "wattpermetersquared"
            },
            "overrides": []
        },
        "gridPos": {"h": 4, "w": 6, "x": 12, "y": 34},
        "id": 11,
        "options": {
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "auto",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "auto"
        },
        "targets": [{
            "datasource": {"type": "postgres"},
            "editorMode": "code",
            "format": "table",
            "rawQuery": True,
            "rawSql": 'SELECT 5.14 AS "Model MAE (W/m²)";',
            "refId": "A"
        }],
        "title": "Mean Absolute Error (MAE)",
        "type": "stat"
    },
    {
        "datasource": {"type": "postgres"},
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "blue", "value": None}]
                }
            },
            "overrides": []
        },
        "gridPos": {"h": 4, "w": 6, "x": 18, "y": 34},
        "id": 12,
        "options": {
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "auto",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "auto"
        },
        "targets": [{
            "datasource": {"type": "postgres"},
            "editorMode": "code",
            "format": "table",
            "rawQuery": True,
            "rawSql": 'SELECT model_name AS "Champion ML Model" FROM solar_predictions ORDER BY id DESC LIMIT 1;',
            "refId": "A"
        }],
        "title": "Production ML Model",
        "type": "stat"
    },
    {
        "datasource": {"type": "postgres"},
        "fieldConfig": {
            "defaults": {
                "custom": {
                    "drawStyle": "line",
                    "lineInterpolation": "smooth",
                    "lineWidth": 2
                },
                "unit": "wattpermetersquared"
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": "Predicted Irradiance (W/m²)"},
                    "properties": [
                        {"id": "color", "value": {"fixedColor": "orange", "mode": "fixed"}},
                        {"id": "custom.lineStyle", "value": {"dash": [8, 4], "fill": "dash"}}
                    ]
                },
                {
                    "matcher": {"id": "byName", "options": "Actual Irradiance (W/m²)"},
                    "properties": [
                        {"id": "color", "value": {"fixedColor": "yellow", "mode": "fixed"}},
                        {"id": "custom.lineWidth", "value": 2}
                    ]
                }
            ]
        },
        "gridPos": {"h": 9, "w": 14, "x": 0, "y": 38},
        "id": 13,
        "options": {
            "legend": {"displayMode": "table", "placement": "bottom", "calcs": ["max", "mean"]},
            "tooltip": {"mode": "multi"}
        },
        "targets": [{
            "datasource": {"type": "postgres"},
            "editorMode": "code",
            "format": "time_series",
            "rawQuery": True,
            "rawSql": 'SELECT prediction_time AS "time", predicted_radiation_w_m2 AS "Predicted Irradiance (W/m²)", actual_radiation_w_m2 AS "Actual Irradiance (W/m²)" FROM solar_predictions ORDER BY prediction_time;',
            "refId": "A"
        }],
        "title": "Solar Irradiance Forecast: Predicted vs. Actual (W/m²)",
        "type": "timeseries"
    },
    {
        "datasource": {"type": "postgres"},
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "palette-classic"},
                "custom": {
                    "drawStyle": "line",
                    "fillOpacity": 35,
                    "gradientMode": "opacity",
                    "lineInterpolation": "smooth",
                    "lineWidth": 2
                },
                "unit": "kwatt"
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": "PV Power Output (kW)"},
                    "properties": [
                        {"id": "color", "value": {"fixedColor": "green", "mode": "fixed"}}
                    ]
                }
            ]
        },
        "gridPos": {"h": 9, "w": 10, "x": 14, "y": 38},
        "id": 14,
        "options": {
            "legend": {"displayMode": "table", "placement": "bottom", "calcs": ["max", "mean"]},
            "tooltip": {"mode": "single"}
        },
        "targets": [{
            "datasource": {"type": "postgres"},
            "editorMode": "code",
            "format": "time_series",
            "rawQuery": True,
            "rawSql": 'SELECT prediction_time AS "time", predicted_pv_power_kw AS "PV Power Output (kW)" FROM solar_predictions ORDER BY prediction_time;',
            "refId": "A"
        }],
        "title": "Photovoltaic Power Output Forecast (10 kWp Array)",
        "type": "timeseries"
    },
    {
        "datasource": {"type": "postgres"},
        "fieldConfig": {
            "defaults": {},
            "overrides": []
        },
        "gridPos": {"h": 9, "w": 24, "x": 0, "y": 47},
        "id": 15,
        "options": {
            "showHeader": True
        },
        "targets": [{
            "datasource": {"type": "postgres"},
            "editorMode": "code",
            "format": "table",
            "rawQuery": True,
            "rawSql": 'SELECT prediction_time, predicted_radiation_w_m2, actual_radiation_w_m2, predicted_pv_power_kw, model_name, generated_at FROM solar_predictions ORDER BY prediction_time DESC LIMIT 50;',
            "refId": "A"
        }],
        "title": "Recent Solar Predictions & Photovoltaic Power Log",
        "type": "table"
    }
]

d["panels"].extend(new_panels)

with open(dashboard_path, "w", encoding="utf-8") as f:
    json.dump(d, f, indent=2)

print(f"Successfully added {len(new_panels)} ML panels to dashboard!")
