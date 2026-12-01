-- Optional local example. Only populate an empty network.
DO $$
DECLARE
    vehicle bigint;
    hub bigint;
    trip bigint;
    employee_one bigint;
    employee_two bigint;
BEGIN
    LOCK TABLE shuttles, pickup_locations IN SHARE ROW EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM shuttles) OR EXISTS (SELECT FROM pickup_locations) THEN
        RAISE NOTICE 'Existing network found. Skipping sample data.';
        RETURN;
    END IF;
    INSERT INTO shuttles (capacity, latitude, longitude)
    VALUES (24, 37.3686, -122.0363) RETURNING id INTO vehicle;
    INSERT INTO pickup_locations (type, name, address, latitude, longitude, parking_notes, bike_parking_notes)
    VALUES (
        'BUS_STOP',
        'Sunnyvale Transit Center',
        '121 W Evelyn Ave, Sunnyvale, CA',
        37.3781,
        -122.0307,
        'Caltrain surface lot: $5.50/day weekdays via station kiosks or PayByPhone (free evenings after 5:00 PM & weekends). Nearby City Plaza Garage (245 S Frances St) offers 2-hr free parking; enter off W Evelyn Ave.',
        'BikeLink electronic lockers ($0.05/hr with BikeLink card) and covered public bike racks along the W Evelyn Ave plaza beside the station.'
    )
    RETURNING id INTO hub;
    INSERT INTO pickup_locations (type, name, address, latitude, longitude, parking_notes, bike_parking_notes)
    VALUES (
        'BART',
        'Berryessa / North San José',
        '1620 Berryessa Rd, San Jose, CA',
        37.3684,
        -121.8746,
        'BART multi-level garage & surface lot: $3.00/day weekdays 4:00 AM–3:00 PM (Clipper, BART app, or kiosk; free evenings & weekends). Access via Berryessa Station Way off Berryessa Rd.',
        'BikeLink eLockers ($0.05/hr) and outdoor public bike racks near the main station concourse entrance on Berryessa Station Way.'
    );
    INSERT INTO shuttle_routes (shuttle_id, pickup_location_id, departure_time, arrival_time, route_type)
    VALUES (vehicle, hub, '07:30', '08:25', 'BUS') RETURNING id INTO trip;
    INSERT INTO route_stops (shuttle_route_id, name, address, latitude, longitude, stop_order) VALUES
        (trip, 'Lawrence Station', '137 San Zeno Way, Sunnyvale, CA', 37.3708, -121.9970, 1),
        (trip, 'Santa Clara Station', '1001 Railroad Ave, Santa Clara, CA', 37.3532, -121.9364, 2),
        (trip, 'San José office', '4th St and San Fernando St, San Jose, CA', 37.3361, -121.8856, 3);

        -- Demo accounts use reserved example.test addresses and an unusable password hash.
        INSERT INTO users (name, address, latitude, longitude, password_hash, email, role)
        VALUES ('Casey Rivera', '100 Example Way, Sunnyvale, CA', 37.3712, -122.0185,
            '!mock-account-no-login!', 'casey.rivera@example.test', 'EMPLOYEE')
        RETURNING id INTO employee_one;
        INSERT INTO users (name, address, latitude, longitude, password_hash, email, role)
        VALUES ('Morgan Lee', '200 Sample Avenue, Santa Clara, CA', 37.3541, -121.9680,
            '!mock-account-no-login!', 'morgan.lee@example.test', 'EMPLOYEE')
        RETURNING id INTO employee_two;
        INSERT INTO employees (user_id, pickup_location_id, shuttle_route_id) VALUES
        (employee_one, hub, trip),
        (employee_two, hub, trip);
END $$;
