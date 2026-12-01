-- Additive migration for company config, driver role, fleet timestamps, and route management.
ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'DRIVER';
ALTER TYPE transit_route_type ADD VALUE IF NOT EXISTS 'SHUTTLE';

BEGIN;

CREATE TABLE IF NOT EXISTS company (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name VARCHAR(255) NOT NULL,
    address TEXT NOT NULL,
    latitude NUMERIC(9, 7) CHECK (latitude BETWEEN -90 AND 90),
    longitude NUMERIC(10, 7) CHECK (longitude BETWEEN -180 AND 180)
);

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS latitude NUMERIC(9, 7) CHECK (latitude BETWEEN -90 AND 90),
    ADD COLUMN IF NOT EXISTS longitude NUMERIC(10, 7) CHECK (longitude BETWEEN -180 AND 180),
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;

ALTER TABLE shuttles
    ADD COLUMN IF NOT EXISTS name TEXT,
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS last_updated_at TIMESTAMPTZ;

ALTER TABLE pickup_locations
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;

ALTER TABLE shuttle_routes
    ADD COLUMN IF NOT EXISTS name TEXT,
    ADD COLUMN IF NOT EXISTS driver_user_id BIGINT REFERENCES users (id),
    ADD COLUMN IF NOT EXISTS destination_location_id BIGINT REFERENCES pickup_locations (id),
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;

ALTER TABLE employees
    ALTER COLUMN pickup_location_id DROP NOT NULL,
    ALTER COLUMN shuttle_route_id DROP NOT NULL;

ALTER TABLE route_stops
    ADD COLUMN IF NOT EXISTS pickup_location_id BIGINT REFERENCES pickup_locations (id),
    ADD COLUMN IF NOT EXISTS arrival_time TIME,
    ADD COLUMN IF NOT EXISTS departure_time TIME;

COMMIT;
