CREATE TABLE IF NOT EXISTS fleet_publications (
    plan_id VARCHAR(64) PRIMARY KEY,
    settings_hash VARCHAR(64) NOT NULL,
    result JSON NOT NULL
);
