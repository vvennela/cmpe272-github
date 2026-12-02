"""Demo-only: drive the demo rider's shuttle slowly along its real route, in real time.

There is no background worker. Each poll from the dashboard (or the admin report) calls
tick(), which moves the shuttle to where it would be now and writes the same tracking fields
a driver's phone would. The trip loops: it starts a short way before the rider's pickup, so
the rider always sees it approach, arrive, and continue to the office.
"""
from threading import Lock
from time import monotonic
from datetime import datetime, timedelta, timezone

from flask import current_app
from werkzeug.exceptions import HTTPException

from backend.database import db
from backend.models import Employee
from backend.repositories import route_repository, user_repository
from backend.services import google_maps
from backend.services.geo import distance_km, pickup_rank

SPEED_KMH = 12            # a visible crawl on the map
APPROACH_KM = 1.5         # each loop starts this far before the rider's pickup
TICK_SECONDS = 3
PATH_CACHE_SECONDS = 6 * 3600
DEMO_RIDER_EMAIL = "demo.rider@example.com"


def _decode_polyline(encoded):
    """Google encoded polyline -> [(lat, lng), ...]."""
    points, index, lat, lng = [], 0, 0, 0
    while index < len(encoded):
        for axis in (0, 1):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if axis == 0:
                lat += delta
            else:
                lng += delta
        points.append((lat / 1e5, lng / 1e5))
    return points


def _route_stops(route):
    """(order, hub_id, lat, lng) for the origin and each stop, in schedule order."""
    stops = [(0, route.pickup_location_id, float(route.pickup_location.latitude), float(route.pickup_location.longitude))]
    for stop in route.stops:
        place = stop.pickup_location or stop
        stops.append((stop.stop_order, stop.pickup_location_id, float(place.latitude), float(place.longitude)))
    return stops


def _path(route):
    """Road path (or straight segments) with cumulative km, cached per route and stop list."""
    stops = _route_stops(route)
    cache = current_app.extensions.setdefault("demo_motion_paths", {})
    key = (route.id, tuple(stops))
    cached = cache.get(key)
    if cached and monotonic() < cached[0]:
        return cached[1]
    ttl = PATH_CACHE_SECONDS
    points = [(lat, lng) for _, _, lat, lng in stops]
    if len(points) >= 2 and current_app.config.get("GOOGLE_MAPS_API_KEY"):
        ttl = 60
        try:
            routes = google_maps.compute_routes(
                {"lat": points[0][0], "lng": points[0][1]}, {"lat": points[-1][0], "lng": points[-1][1]},
                intermediate=[{"lat": lat, "lng": lng} for lat, lng in points[1:-1]],
                timeout=4, cache_seconds=PATH_CACHE_SECONDS)
            encoded = (routes[0].get("polyline") or {}).get("encodedPolyline") if routes else None
            if encoded:
                decoded = _decode_polyline(encoded)
                if len(decoded) >= 2:
                    points = decoded
                    ttl = PATH_CACHE_SECONDS
        except (HTTPException, IndexError, ValueError):
            pass  # straight segments between stops still move believably
    distances = [0.0]
    for (a_lat, a_lng), (b_lat, b_lng) in zip(points, points[1:]):
        distances.append(distances[-1] + distance_km({"lat": a_lat, "lng": a_lng}, {"lat": b_lat, "lng": b_lng}))

    def along(lat, lng):
        nearest = min(range(len(points)), key=lambda i: (points[i][0] - lat) ** 2 + (points[i][1] - lng) ** 2)
        return distances[nearest]

    stop_km = [(order, hub_id, along(lat, lng)) for order, hub_id, lat, lng in stops]
    result = points, distances, stop_km
    cache[key] = monotonic() + ttl, result
    return result


def _position(points, distances, km):
    if km <= 0 or len(points) == 1:
        return points[0]
    for i in range(1, len(points)):
        if distances[i] >= km:
            span = distances[i] - distances[i - 1] or 1
            share = (km - distances[i - 1]) / span
            (a_lat, a_lng), (b_lat, b_lng) = points[i - 1], points[i]
            return a_lat + (b_lat - a_lat) * share, a_lng + (b_lng - a_lng) * share
    return points[-1]


def _demo_employee():
    user = user_repository.get_by_email(current_app.config.get("DEMO_ACCOUNTS", {}).get("rider") or DEMO_RIDER_EMAIL)
    return user.employee if user else None


def assign_demo_rider(user):
    """Find a pickup and an available seat for the demo rider."""
    emp = user.employee or Employee(user_id=user.id)
    if emp.id is None:
        db.session.add(emp)
    if emp.shuttle_route_id is not None or user.latitude is None:
        return
    home = {"lat": float(user.latitude), "lng": float(user.longitude)}
    best = None
    for route in route_repository.list_routes(active_only=True, include_employees=True):
        if not (route.shuttle.is_active and route.pickup_location.is_active):
            continue
        has_seat = len(route.employees) < route.effective_capacity
        pickups = [route.pickup_location, *(stop.pickup_location for stop in route.stops)]
        for order, hub in enumerate(pickups):
            if not hub or not hub.is_active or hub.type == "COMPANY" or hub.id == route.destination_location_id:
                continue
            distance = distance_km(home, {"lat": hub.latitude, "lng": hub.longitude})
            ordinary, km = pickup_rank(hub.name, distance)
            score = (ordinary, not has_seat, km, order == 0)
            if best is None or score < best[0]:
                best = (score, route.id if has_seat else None, hub.id)
    if best:
        _, emp.shuttle_route_id, emp.pickup_location_id = best
    db.session.commit()


def tick(now=None):
    now = now or datetime.now(timezone.utc)
    # The fleet feed and the rider card poll together. Both must see the committed fix.
    lock = current_app.extensions.setdefault("demo_motion_lock", Lock())
    with lock:
        last = current_app.extensions.get("demo_motion_tick")
        if last and (now - last).total_seconds() < TICK_SECONDS:
            return
        _advance(now)
        current_app.extensions["demo_motion_tick"] = now


def _advance(now):
    emp = _demo_employee()
    route = emp.shuttle_route if emp else None
    if route is None or not (route.is_active and route.shuttle.is_active and route.pickup_location.is_active):
        return

    points, distances, stop_km = _path(route)
    total = distances[-1]
    pickup_km = next((km for _, hub_id, km in stop_km if hub_id == emp.pickup_location_id), 0.0)
    # Before the first pickup the shuttle approaches along the first stretch of road.
    start_km = pickup_km - min(APPROACH_KM, total)
    shuttle = route.shuttle
    started = shuttle.tracking_started_at
    if started is not None and started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if shuttle.tracking_route_id != route.id or started is None or started > now:
        started = now
    travelled = start_km + (now - started).total_seconds() / 3600 * SPEED_KMH
    if travelled >= total:  # loop: begin the next approach to the rider's stop
        started, travelled = now, start_km

    lat, lng = _position(points, distances, abs(travelled))
    reached = [(order, km) for order, _, km in stop_km if km <= travelled + 1e-6]
    last_order, last_km = reached[-1] if reached else (None, None)
    shuttle.tracking_route_id = route.id
    shuttle.tracking_started_at = started
    shuttle.latitude, shuttle.longitude = round(lat, 7), round(lng, 7)
    shuttle.last_stop_order = last_order
    shuttle.last_stop_at = (started + timedelta(hours=max(0.0, last_km - start_km) / SPEED_KMH)
                           if reached else None)
    shuttle.last_updated_at = now
    db.session.commit()
    # A simulated trip has a known speed along its path, including the inbound approach.
    current_app.extensions["demo_stop_arrivals"] = {
        (route.id, hub_id, order): started + timedelta(hours=(km - start_km) / SPEED_KMH)
        for order, hub_id, km in stop_km if hub_id is not None
    }, now
