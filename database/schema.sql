CREATE TABLE IF NOT EXISTS weather_observations (
    id BIGSERIAL PRIMARY KEY,

    observation_time TIMESTAMPTZ NOT NULL,

    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,

    temperature_c DOUBLE PRECISION,
    relative_humidity_pct DOUBLE PRECISION,
    cloud_cover_pct DOUBLE PRECISION,

    wind_speed_kmh DOUBLE PRECISION,

    shortwave_radiation_w_m2 DOUBLE PRECISION,
    direct_radiation_w_m2 DOUBLE PRECISION,
    diffuse_radiation_w_m2 DOUBLE PRECISION,

    source VARCHAR(100) NOT NULL,

    ingested_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_weather_observation_time
ON weather_observations(observation_time);

CREATE INDEX IF NOT EXISTS idx_weather_location_time
ON weather_observations(latitude, longitude, observation_time);