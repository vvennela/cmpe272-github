-- Each employee may commute to a specific company campus (a COMPANY pickup location).
-- NULL keeps the previous behaviour: the singleton company address is the destination.
ALTER TABLE employees
    ADD COLUMN IF NOT EXISTS office_location_id BIGINT REFERENCES pickup_locations (id);
