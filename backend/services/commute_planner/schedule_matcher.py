from datetime import datetime, timedelta

from backend.services.geo import distance_km


# Combine a calendar date and wall-clock time for elapsed minute calculations.
def _to_dt(t):
    return datetime.combine(datetime.today(), t)


# Return elapsed minutes from start_t to end_t, rolling across midnight if needed.
def _minutes_between(start_t, end_t):
    s = _to_dt(start_t)
    e = _to_dt(end_t)
    if e < s:
        e += timedelta(days=1)
    return int((e - s).total_seconds() // 60)


def _interpolate_stop_time(route, stop_index, total_stops):
    """Estimate intermediate stop time along route duration when explicit stop times are absent."""
    total_min = max(1, _minutes_between(route.departure_time, route.arrival_time))
    fraction = stop_index / max(1, total_stops)
    dt = _to_dt(route.departure_time) + timedelta(minutes=round(total_min * fraction))
    return dt.time().replace(second=0, microsecond=0)


def find_boarding_options_for_hub(route, hub_id):
    """Return scheduled boarding info if a route starts at or passes through a configured hub."""
    options = []
    if route.pickup_location_id == hub_id:
        loc = route.pickup_location
        options.append({
            "route": route,
            "locationId": loc.id,
            "name": loc.name,
            "address": loc.address,
            "coords": {"lat": float(loc.latitude), "lng": float(loc.longitude)},
            "departureTime": route.departure_time,
            "arrivalTime": route.arrival_time,
            "isScheduled": True,
        })
        return options

    # Allow boarding at an intermediate configured pickup stop along the ordered route.
    total_stops = len(route.stops)
    for idx, stop in enumerate(route.stops, start=1):
        if stop.pickup_location_id == hub_id and idx < total_stops:
            dep_t = stop.departure_time or stop.arrival_time or _interpolate_stop_time(route, idx, total_stops)
            options.append({
                "route": route,
                "locationId": stop.pickup_location_id,
                "name": stop.name,
                "address": stop.address,
                "coords": {"lat": float(stop.latitude), "lng": float(stop.longitude)},
                "departureTime": dep_t,
                "arrivalTime": route.arrival_time,
                "isScheduled": bool(stop.departure_time or stop.arrival_time),
            })
    return options


def resolve_alighting_point(route, work_coords):
    """Return the route's drop-off location closest to the company destination."""
    candidates = []
    if route.destination_location is not None:
        dest = route.destination_location
        candidates.append({
            "name": dest.name,
            "address": dest.address,
            "coords": {"lat": float(dest.latitude), "lng": float(dest.longitude)},
            "arrivalTime": route.arrival_time,
        })
    if route.stops:
        last_stop = route.stops[-1]
        candidates.append({
            "name": last_stop.name,
            "address": last_stop.address,
            "coords": {"lat": float(last_stop.latitude), "lng": float(last_stop.longitude)},
            "arrivalTime": last_stop.arrival_time or route.arrival_time,
        })
    if not candidates:
        return None
    # Prefer the configured destination or terminal stop closest to company coordinates.
    return min(candidates, key=lambda c: distance_km(c["coords"], work_coords))
