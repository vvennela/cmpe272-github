-- Daily closing assignment state for each shuttle, in Pacific time.
-- Retain historical names and counts even after vehicles and routes are removed.
CREATE TABLE IF NOT EXISTS shuttle_utilization (
    shuttle_id BIGINT NOT NULL,
    service_date DATE NOT NULL,
    shuttle_name TEXT NOT NULL,
    capacity INTEGER NOT NULL,
    assigned INTEGER NOT NULL,
    PRIMARY KEY (shuttle_id, service_date)
);

CREATE OR REPLACE FUNCTION record_shuttle_utilization(vehicle BIGINT) RETURNS void
LANGUAGE sql AS $$
    INSERT INTO shuttle_utilization (shuttle_id, service_date, shuttle_name, capacity, assigned)
    SELECT s.id, (statement_timestamp() AT TIME ZONE 'America/Los_Angeles')::date,
           coalesce(s.name, 'Shuttle ' || s.id),
           coalesce(sum(least(s.capacity, r.seat_limit)) FILTER (WHERE h.is_active), 0),
           coalesce(sum((SELECT count(*) FROM employees e WHERE e.shuttle_route_id = r.id))
                    FILTER (WHERE h.is_active), 0)
      FROM shuttles s
      LEFT JOIN shuttle_routes r ON r.shuttle_id = s.id AND s.is_active AND r.is_active
      LEFT JOIN pickup_locations h ON h.id = r.pickup_location_id
     WHERE s.id = vehicle
     GROUP BY s.id
    ON CONFLICT (shuttle_id, service_date) DO UPDATE
       SET shuttle_name = excluded.shuttle_name, capacity = excluded.capacity, assigned = excluded.assigned
     WHERE (shuttle_utilization.shuttle_name, shuttle_utilization.capacity, shuttle_utilization.assigned)
           IS DISTINCT FROM (excluded.shuttle_name, excluded.capacity, excluded.assigned);
$$;

CREATE OR REPLACE FUNCTION track_employee_seats() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    old_route BIGINT;
    new_route BIGINT;
    vehicle BIGINT;
BEGIN
    IF TG_OP <> 'INSERT' THEN old_route := OLD.shuttle_route_id; END IF;
    IF TG_OP <> 'DELETE' THEN new_route := NEW.shuttle_route_id; END IF;
    IF old_route IS DISTINCT FROM new_route THEN
        FOR vehicle IN SELECT DISTINCT shuttle_id FROM shuttle_routes WHERE id IN (old_route, new_route) ORDER BY shuttle_id LOOP
            PERFORM record_shuttle_utilization(vehicle);
        END LOOP;
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION track_route_seats() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN PERFORM record_shuttle_utilization(OLD.shuttle_id); END IF;
    IF TG_OP = 'INSERT' OR (TG_OP = 'UPDATE' AND NEW.shuttle_id <> OLD.shuttle_id) THEN
        PERFORM record_shuttle_utilization(NEW.shuttle_id);
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION track_vehicle_seats() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM record_shuttle_utilization(NEW.id);
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION track_hub_seats() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE vehicle BIGINT;
BEGIN
    FOR vehicle IN SELECT DISTINCT shuttle_id FROM shuttle_routes WHERE pickup_location_id = NEW.id ORDER BY shuttle_id LOOP
        PERFORM record_shuttle_utilization(vehicle);
    END LOOP;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER track_employee_seats AFTER INSERT OR DELETE OR UPDATE OF shuttle_route_id ON employees
    FOR EACH ROW EXECUTE FUNCTION track_employee_seats();
CREATE OR REPLACE TRIGGER track_route_seats AFTER INSERT OR DELETE OR UPDATE OF shuttle_id, seat_limit, is_active, pickup_location_id ON shuttle_routes
    FOR EACH ROW EXECUTE FUNCTION track_route_seats();
CREATE OR REPLACE TRIGGER track_vehicle_seats AFTER UPDATE OF name, capacity, is_active ON shuttles
    FOR EACH ROW EXECUTE FUNCTION track_vehicle_seats();
CREATE OR REPLACE TRIGGER track_hub_seats AFTER UPDATE OF is_active ON pickup_locations
    FOR EACH ROW WHEN (OLD.is_active IS DISTINCT FROM NEW.is_active) EXECUTE FUNCTION track_hub_seats();

SELECT record_shuttle_utilization(s.id) FROM shuttles s
WHERE NOT EXISTS (SELECT 1 FROM shuttle_utilization u WHERE u.shuttle_id = s.id);
