from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from math import isfinite

from flask import current_app
from werkzeug.exceptions import HTTPException, NotFound

from backend.database import db
from backend.repositories.route_repository import tracking_snapshot
from backend.services import google_maps
from backend.services.commute_planner.transfer_validator import PACIFIC
from backend.services.geo import distance_km
from backend.services.integrations.transit_adapter import estimate_segment


STOP_RADIUS_KM = 0.075
STALE_AFTER = timedelta(minutes=2)
DEFAULT_DWELL = timedelta(minutes=1)


# Parse a datetime or ISO string and normalize it to timezone-aware UTC.
def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value and value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc) if value else None


# Build a shuttle status payload (live, stale, or unavailable) without exposing stale coordinates.
def public_position(vehicle, now):
    route_id = vehicle["tracking_route_id"]
    stamp = utc(vehicle["last_updated_at"])
    start = utc(vehicle["tracking_started_at"])
    available = route_id is not None and start and stamp and stamp >= start
    status = "unavailable"
    if available:
        status = "stale" if now - stamp >= STALE_AFTER else "live"
    return {
        "id": str(vehicle["id"]), "routeId": str(route_id) if route_id is not None else None,
        "updatedAt": stamp.isoformat() if available else None, "status": status,
        "position": {"lat": float(vehicle["latitude"]), "lng": float(vehicle["longitude"])} if available else None,
    }


# Immutable scheduled stop metadata used for live shuttle ETA progression.
@dataclass(frozen=True)
class Stop:
    order: int
    hub_id: int | None
    name: str
    position: dict
    arrival: datetime | None
    departure: datetime | None


# Coerce a string or datetime.time schedule field into a time object.
def _clock(value):
    return time.fromisoformat(value) if isinstance(value, str) else value


# Anchor a route's recurring Pacific schedule onto the active trip's service day.
def _scheduled_stops(route, rows):
    # A trip may start shortly before or after midnight. Anchor the recurring
    # timetable to the origin departure nearest the start of this particular run.
    start = utc(route["tracking_started_at"]).astimezone(PACIFIC)
    origin_clock = _clock(route["departure_time"])
    origin_day = min((start.date() + timedelta(days=i) for i in (-1, 0, 1)),
                     key=lambda day: abs(datetime.combine(day, origin_clock, PACIFIC) - start))
    previous = datetime.combine(origin_day, origin_clock, PACIFIC)
    stops = [Stop(0, route["pickup_location_id"], route["name"], {
        "lat": float(route["hub_lat"]), "lng": float(route["hub_lng"]),
    }, None, previous.astimezone(timezone.utc))]

    # Resolve a monotonic stop timestamp forward from the previous scheduled stop.
    def next_instant(value):
        nonlocal previous
        if value is None:
            return None
        scheduled = datetime.combine(previous.date(), _clock(value), PACIFIC)
        if scheduled < previous:
            scheduled += timedelta(days=1)
        previous = scheduled
        return scheduled.astimezone(timezone.utc)

    for row in rows:
        stops.append(Stop(row["stop_order"], row["stop_hub_id"], row["stop_name"], {
            "lat": float(row["stop_lat"]), "lng": float(row["stop_lng"]),
        }, next_instant(row["arrival_time"]), next_instant(row["stop_departure"])))
    return stops


# Compute expected stop departure time from observed arrival, dwell, and scheduled hold time.
def _departure_from(stop, arrived):
    dwell = stop.departure - stop.arrival if stop.arrival and stop.departure else DEFAULT_DWELL
    departure = arrived + dwell
    if stop.departure:
        departure = max(departure, stop.departure)
    elif stop.arrival:
        departure = max(departure, stop.arrival + dwell)
    return departure


# Parse a Google Routes duration string (e.g. "420s") into bounded float seconds.
# Parse a Google Routes duration string (e.g. "420s") into bounded float seconds.
def _seconds(duration):
    if isinstance(duration, str) and duration.endswith("s"):
        try:
            value = float(duration[:-1])
            if isfinite(value) and 0 <= value <= 86400:
                return value
        except ValueError:
            pass
    return None


def _drive_times(points, traffic_minute):
    """Compute one ordered Google route for this path, or estimate each leg by distance."""
    coordinates = [{"lat": lat, "lng": lng} for lat, lng in points]
    if len(points) <= 27 and current_app.config.get("GOOGLE_MAPS_API_KEY"):
        try:
            # ETAs refresh constantly; a quick distance estimate beats waiting on a slow provider.
            routes = google_maps.compute_routes(coordinates[0], coordinates[-1], intermediate=coordinates[1:-1],
                                               leg_durations=True, timeout=3)
        except HTTPException:
            routes = []
        if routes:
            legs = [_seconds(leg.get("duration")) for leg in routes[0].get("legs", [])]
            if len(legs) == len(points) - 1 and all(s is not None for s in legs):
                return legs, "google_routes", routes
    times = [estimate_segment("DRIVE", a, b, "", "").duration_minutes * 60
             for a, b in zip(coordinates, coordinates[1:])]
    return times, "distance_estimate", []


# Look up per-minute cached leg drive times from position across remaining stops.
def _travel_times(position, stops, now):
    # Share routing results between riders on this server. A repeat poll still
    # recalculates dwell and absolute ETA using the current time.
    cache = current_app.extensions.get("shuttle_drive_times")
    if cache is None:
        cache = current_app.extensions["shuttle_drive_times"] = lru_cache(maxsize=256)(_drive_times)
    positions = [position, *(s.position for s in stops)]
    points = tuple((round(p["lat"], 4), round(p["lng"], 4)) for p in positions)
    return cache(points, int(now.timestamp()) // 60)


# Calculate arrival status and projected ETA for a target pickup hub from live trip state.
def pickup_eta(route, rows, hub_id, now):
    target_id = route["pickup_location_id"] if hub_id is None else hub_id
    if target_id != route["pickup_location_id"] and not any(r["stop_hub_id"] == target_id for r in rows):
        raise NotFound("This route does not serve that pickup hub.")

    vehicle = public_position(route, now)
    result = {"routeId": str(route["route_id"]), "hubId": str(target_id), "status": "unavailable",
              "updatedAt": None, "arrivalAt": None, "source": None, "remainingStops": [], "routes": []}
    if route["tracking_route_id"] != route["route_id"]:
        return result
    result.update(status=vehicle["status"], updatedAt=vehicle["updatedAt"])
    if vehicle["status"] != "live":
        return result

    stops = _scheduled_stops(route, rows)
    progress = route["last_stop_order"]
    position = vehicle["position"]
    current = next((s for s in stops if s.order == progress), None)
    at_current = current is not None and distance_km(position, current.position) <= STOP_RADIUS_KM
    reached_at = utc(route["last_stop_at"]) or utc(route["last_updated_at"])
    if at_current and current.hub_id == target_id:
        result.update(status="arrived", arrivalAt=reached_at.isoformat())
        return result

    remaining = []
    for stop in stops:
        if progress is None or stop.order > progress:
            remaining.append(stop)
            if stop.hub_id == target_id:
                break
    else:
        result["status"] = "passed"
        return result

    arrival = max(now, _departure_from(current, reached_at)) if at_current else now
    simulated, reported_at = current_app.extensions.get("demo_stop_arrivals", ({}, None))
    target = remaining[-1]
    expected = simulated.get((route["route_id"], target.hub_id, target.order))
    if expected and reported_at == utc(route["last_updated_at"]):
        result.update(arrivalAt=max(now, expected).isoformat(), source="demo_motion",
                      remainingStops=[{"name": s.name, "hubId": str(s.hub_id) if s.hub_id is not None else None}
                                      for s in remaining])
        return result
    durations, source, routes = _travel_times(position, remaining, now)
    for stop, seconds in zip(remaining, durations):
        arrival += timedelta(seconds=seconds)
        if stop is not remaining[-1]:
            arrival = _departure_from(stop, arrival)
    result.update(arrivalAt=arrival.isoformat(), source=source, routes=routes,
                  remainingStops=[{"name": s.name, "hubId": str(s.hub_id) if s.hub_id is not None else None}
                                  for s in remaining])
    return result


# Load tracking snapshot rows for route_id and return computed pickup ETA for hub_id.
def get_pickup_eta(route_id, hub_id, now):
    records = tracking_snapshot(route_id)
    if not records:
        raise NotFound("Shuttle route not found.")
    db.session.remove()
    stops = [row for row in records if row["stop_order"] is not None]
    return pickup_eta(records[0], stops, hub_id, now)
