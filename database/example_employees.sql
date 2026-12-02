-- Synthetic homes for local fleet planning. Each group spans three residential areas.
-- Group order and counts keep the same employee IDs when regenerating locations.
WITH districts (id, city, people, lat_a, lng_a, lat_b, lng_b, lat_c, lng_c) AS (
    VALUES
        ( 1, 'San Jose',      64, 37.398, -121.874, 37.355, -121.823, 37.342, -121.887),
        ( 2, 'Milpitas', 36, 37.449, -121.896, 37.430, -121.872, 37.410, -121.882),
        ( 3, 'San Jose',       42, 37.310, -121.933, 37.275, -121.850, 37.236, -121.871),
        ( 4, 'San Jose', 28, 37.255, -121.818, 37.235, -121.793, 37.247, -121.845),
        ( 5, 'Sunnyvale',      56, 37.398, -122.016, 37.342, -122.042, 37.373, -122.064),
        ( 6, 'Cupertino', 34, 37.335, -122.063, 37.311, -122.051, 37.318, -122.016),
        ( 7, 'Santa Clara',    37, 37.375, -121.969, 37.332, -121.980, 37.347, -121.938),
        ( 8, 'Campbell', 18, 37.299, -121.975, 37.272, -121.960, 37.290, -121.935),
        ( 9, 'Mountain View',  29, 37.409, -122.086, 37.395, -122.110, 37.372, -122.073),
        (10, 'Palo Alto', 16, 37.447, -122.155, 37.420, -122.144, 37.429, -122.110),
        (11, 'Redwood City',   26, 37.478, -122.253, 37.457, -122.242, 37.479, -122.204),
        (12, 'Menlo Park', 14, 37.456, -122.191, 37.431, -122.204, 37.452, -122.165),
        (13, 'San Mateo',      23, 37.579, -122.335, 37.542, -122.326, 37.544, -122.291),
        (14, 'Burlingame', 12, 37.591, -122.367, 37.596, -122.379, 37.583, -122.350),
        (15, 'Daly City',      16, 37.698, -122.486, 37.707, -122.459, 37.661, -122.468),
        (16, 'South San Francisco', 9, 37.655, -122.447, 37.644, -122.458, 37.653, -122.421),
        (17, 'San Francisco',  50, 37.780, -122.496, 37.782, -122.452, 37.749, -122.485),
        (18, 'San Francisco',  45, 37.763, -122.425, 37.717, -122.445, 37.733, -122.408),
        (19, 'Oakland',        43, 37.843, -122.258, 37.823, -122.280, 37.772, -122.194),
        (20, 'San Leandro', 22, 37.733, -122.159, 37.712, -122.170, 37.696, -122.135),
        (21, 'Berkeley',       35, 37.890, -122.285, 37.869, -122.292, 37.852, -122.260),
        (22, 'Fremont',        41, 37.579, -122.036, 37.532, -122.008, 37.511, -121.941),
        (23, 'Union City', 24, 37.593, -122.076, 37.581, -122.044, 37.600, -122.023),
        (24, 'Hayward',        40, 37.679, -122.080, 37.634, -122.088, 37.624, -122.054),
        (25, 'Pleasanton',     22, 37.689, -121.888, 37.673, -121.926, 37.652, -121.871),
        (26, 'Livermore', 13, 37.699, -121.786, 37.675, -121.777, 37.685, -121.730),
        (27, 'Concord',        22, 37.982, -122.046, 37.947, -122.015, 37.963, -121.970),
        (28, 'Clayton', 13, 37.945, -121.944, 37.941, -121.921, 37.928, -121.935),
        (29, 'Walnut Creek',   25, 37.924, -122.053, 37.899, -122.077, 37.878, -122.040),
        (30, 'Richmond',       25, 37.959, -122.362, 37.922, -122.349, 37.948, -122.323),
        (31, 'San Rafael',     23, 37.984, -122.549, 37.969, -122.514, 38.013, -122.544),
        (32, 'Novato', 12, 38.109, -122.591, 38.082, -122.569, 38.101, -122.554),
        (33, 'Santa Rosa',     22, 38.471, -122.736, 38.440, -122.670, 38.409, -122.722),
        (34, 'Rohnert Park', 13, 38.365, -122.696, 38.348, -122.686, 38.341, -122.707),
        (35, 'Napa',           20, 38.331, -122.315, 38.304, -122.267, 38.281, -122.294),
        (36, 'Fairfield',      20, 38.278, -122.060, 38.260, -122.008, 38.245, -122.066),
        (37, 'Vacaville', 10, 38.375, -121.997, 38.345, -121.977, 38.361, -121.948)
), people AS (
    SELECT districts.*, row_number() OVER (ORDER BY id, i)::int AS person_id
    FROM districts CROSS JOIN LATERAL generate_series(1, people) AS seq(i)
), samples AS (
    -- Stable random draws per employee keep the demo repeatable across reloads.
    SELECT people.*, decode(md5('bay-area-home-' || person_id), 'hex') AS noise
    FROM people
), homes AS (
    -- Sample the area between the anchors, with independent offsets up to 400 m.
    SELECT samples.*, sqrt((get_byte(noise, 0) + 0.5) / 256.0) AS radius,
           (get_byte(noise, 1) + 0.5) / 256.0 AS fraction,
           (get_byte(noise, 2) / 255.0 - 0.5) * 0.8 AS north_km,
           (get_byte(noise, 3) / 255.0 - 0.5) * 0.8 AS east_km
    FROM samples
), names (given, family) AS (
    VALUES (
        ARRAY['Aisha','Alex','Amara','Anika','Arjun','Avery','Cameron','Carmen',
              'Devin','Elena','Emery','Gabriel','Harper','Inez','Jae','Jamie',
              'Jordan','Kai','Leila','Luca','Maya','Mei','Nadia','Noah',
              'Priya','Quinn','Ravi','Riley','Samira','Sofia','Theo','Zoe'],
        ARRAY['Ahmed','Alvarez','Brooks','Castillo','Chandra','Chen','Davis','Diaz',
              'Ellis','Fernandez','Garcia','Haddad','Huang','Ito','Jackson','Kim',
              'Lee','Lin','Martinez','Nguyen','Ortiz','Park','Patel','Reed',
              'Rivera','Santos','Shah','Singh','Torres','Tran','Walker','Wong']
    )
), inserted AS (
    INSERT INTO users (name, address, latitude, longitude, password_hash, email, role)
    SELECT given[1 + name_index % 32] || ' ' || family[1 + name_index / 32],
           format('Sample home %s, %s, CA', person_id, city),
           lat_a + radius * ((1 - fraction) * (lat_b - lat_a) + fraction * (lat_c - lat_a)) + north_km / 111.32,
           lng_a + radius * ((1 - fraction) * (lng_b - lng_a) + fraction * (lng_c - lng_a))
               + east_km / (111.32 * cos(radians(lat_a))),
           '!mock-account-no-login!',
           'employee-' || lpad(person_id::text, 4, '0') || '@bayarea.example.test',
           'EMPLOYEE'
    FROM homes CROSS JOIN names
    -- Permute the 32 x 32 name pairs so each person has a distinct full name.
    CROSS JOIN LATERAL (SELECT (person_id * 389) % 1024 AS name_index) AS pick
    ORDER BY person_id
    ON CONFLICT (lower(email)) DO UPDATE
        SET latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude, address = EXCLUDED.address
        WHERE users.password_hash = '!mock-account-no-login!' AND users.role = 'EMPLOYEE'
          AND (users.latitude, users.longitude, users.address) IS DISTINCT FROM
              (EXCLUDED.latitude, EXCLUDED.longitude, EXCLUDED.address)
    RETURNING id
)
INSERT INTO employees (user_id) SELECT id FROM inserted ON CONFLICT (user_id) DO NOTHING;
