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

    ingested_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_weather_obs_location_time_source UNIQUE (observation_time, latitude, longitude, source)
);

CREATE INDEX IF NOT EXISTS idx_weather_observation_time
ON weather_observations(observation_time);

CREATE INDEX IF NOT EXISTS idx_weather_location_time
ON weather_observations(latitude, longitude, observation_time);

CREATE TABLE IF NOT EXISTS solar_predictions (
    id BIGSERIAL PRIMARY KEY,

    prediction_time TIMESTAMPTZ NOT NULL,

    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,

    predicted_radiation_w_m2 DOUBLE PRECISION NOT NULL,
    predicted_pv_power_kw DOUBLE PRECISION NOT NULL,
    actual_radiation_w_m2 DOUBLE PRECISION,

    model_name VARCHAR(100) NOT NULL,

    generated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_solar_pred_time_model UNIQUE (prediction_time, model_name)
);

CREATE INDEX IF NOT EXISTS idx_solar_pred_time
ON solar_predictions(prediction_time);

CREATE INDEX IF NOT EXISTS idx_solar_pred_loc_time
ON solar_predictions(latitude, longitude, prediction_time);
