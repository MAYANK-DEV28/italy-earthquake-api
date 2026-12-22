CREATE TABLE IF NOT EXISTS earthquakes (
    event_id    BIGINT PRIMARY KEY,                 -- INGV event id, makes re-imports idempotent
    occurred_at TIMESTAMPTZ      NOT NULL,
    lat         DOUBLE PRECISION NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon         DOUBLE PRECISION NOT NULL CHECK (lon BETWEEN -180 AND 180),
    depth_km    DOUBLE PRECISION NOT NULL,          -- can be slightly negative (above sea level, e.g. Etna)
    mag         DOUBLE PRECISION NOT NULL,
    mag_type    TEXT,
    location    TEXT
);

CREATE INDEX IF NOT EXISTS idx_earthquakes_time    ON earthquakes (occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_earthquakes_mag     ON earthquakes (mag DESC);
CREATE INDEX IF NOT EXISTS idx_earthquakes_lat_lon ON earthquakes (lat, lon);
