import json
from pathlib import Path

import requests


API_URL = "https://api.open-meteo.com/v1/forecast"

PARAMS = {
    "latitude": 3.1390,
    "longitude": 101.6869,
    "hourly": ",".join(
        [
            "temperature_2m",
            "relative_humidity_2m",
            "cloud_cover",
            "wind_speed_10m",
            "shortwave_radiation",
            "direct_radiation",
            "diffuse_radiation",
        ]
    ),
    "timezone": "Asia/Kuala_Lumpur",
    "forecast_days": 3,
}


def fetch_weather_data():
    response = requests.get(
        API_URL,
        params=PARAMS,
        timeout=30,
    )

    response.raise_for_status()

    return response.json()


def save_raw_data(data):
    output_dir = Path("data/raw/open_meteo")
    output_dir.mkdir(parents=True, exist_ok=True)

    output_file = output_dir / "weather.json"

    with output_file.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)

    print(f"Raw data saved to: {output_file}")


def main():
    print("Fetching Open-Meteo data...")

    data = fetch_weather_data()

    print(
        f"Location: "
        f"{data['latitude']}, "
        f"{data['longitude']}"
    )

    print(f"Timezone: {data['timezone']}")

    print(
        f"Records received: "
        f"{len(data['hourly']['time'])}"
    )

    save_raw_data(data)


if __name__ == "__main__":
    main()
