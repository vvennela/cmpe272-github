-- Populate known parking prices, access instructions, and bike-parking notes for sample hubs
-- when those notes are still empty (never overwrite operator-customized notes).
BEGIN;

UPDATE pickup_locations
SET
    parking_notes = COALESCE(
        NULLIF(TRIM(parking_notes), ''),
        'Caltrain surface lot: $5.50/day weekdays via station kiosks or PayByPhone (free evenings after 5:00 PM & weekends). Nearby City Plaza Garage (245 S Frances St) offers 2-hr free parking; enter off W Evelyn Ave.'
    ),
    bike_parking_notes = COALESCE(
        NULLIF(TRIM(bike_parking_notes), ''),
        'BikeLink electronic lockers ($0.05/hr with BikeLink card) and covered public bike racks along the W Evelyn Ave plaza beside the station.'
    )
WHERE name = 'Sunnyvale Transit Center';

UPDATE pickup_locations
SET
    parking_notes = COALESCE(
        NULLIF(TRIM(parking_notes), ''),
        'BART multi-level garage & surface lot: $3.00/day weekdays 4:00 AM–3:00 PM (Clipper, BART app, or kiosk; free evenings & weekends). Access via Berryessa Station Way off Berryessa Rd.'
    ),
    bike_parking_notes = COALESCE(
        NULLIF(TRIM(bike_parking_notes), ''),
        'BikeLink eLockers ($0.05/hr) and outdoor public bike racks near the main station concourse entrance on Berryessa Station Way.'
    )
WHERE name = 'Berryessa / North San José';

COMMIT;
