from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import defaultload
from werkzeug.exceptions import BadRequest, Conflict, Forbidden, NotFound

from backend.database import db
from backend.models import RouteStop, Shuttle, ShuttleRoute
from backend.repositories import shuttle_repository
from backend.services.fleet_capacity import lock_fleet_writes
from backend.services.geo import distance_km, parse_lat_lng
from backend.services.shuttle_tracking import STALE_AFTER, STOP_RADIUS_KM, utc


# Return active shuttle routes the actor is allowed to stream GPS positions for.
def available_routes(actor):
    query = db.select(ShuttleRoute).join(Shuttle, Shuttle.id == ShuttleRoute.shuttle_id).where(
        Shuttle.is_active.is_(True), ShuttleRoute.is_active.is_(True),
    )
    if actor.role == "DRIVER":
        query = query.where(ShuttleRoute.driver_user_id == actor.id)
    return db.session.scalars(query.order_by(ShuttleRoute.departure_time, ShuttleRoute.id)).all()


# Parse an ISO-8601 timezone-aware timestamp and reject readings ahead of server time.
def _timestamp(data, key, now):
    try:
        value = datetime.fromisoformat(data[key])
        if value.tzinfo is None:
            raise ValueError
        value = value.astimezone(timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise BadRequest(f"{key} must include a date, time and time zone.") from None
    if value > now + timedelta(seconds=10):
        raise BadRequest(f"{key} is ahead of the server clock.")
    return value


# Validate and extract required (latitude, longitude) coordinates from a GPS payload.
def _coords(data):
    try:
        return parse_lat_lng(data.get("latitude"), data.get("longitude"), required=True)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


# Clear live trip-tracking progress columns from a shuttle without removing coordinates.
def end_tracking(shuttle):
    shuttle.tracking_route_id = None
    shuttle.last_stop_order = None
    shuttle.last_stop_at = None
    shuttle.last_updated_at = None


# Verify that starting a trip at started does not collide with an active or newer trip.
def _check_new_trip(shuttle, started, now):
    previous = shuttle.tracking_started_at
    if previous and started <= utc(previous):
        raise Conflict("This trip has ended or a newer trip has started.")
    if now - started > STALE_AFTER:
        raise Conflict("The start request expired. Start a new trip.")
    if shuttle.tracking_route_id is not None:
        last_contact = shuttle.last_updated_at or shuttle.tracking_started_at
        if last_contact and now - utc(last_contact) < STALE_AFTER:
            raise Conflict("This shuttle is already sharing a trip. Stop that trip before starting another.")


# Begin or idempotently confirm an active GPS trip for shuttle on route.
def _start(shuttle, route, started, now):
    if utc(shuttle.tracking_started_at) == started and shuttle.tracking_route_id == route.id:
        return
    _check_new_trip(shuttle, started, now)
    end_tracking(shuttle)
    shuttle.tracking_started_at = started
    shuttle.tracking_route_id = route.id


# End an active GPS trip idempotently, allowing late stop calls after page unload.
def _stop(shuttle, route, started, now):
    if utc(shuttle.tracking_started_at) != started:
        # A driver can leave the page before its start request reaches the server.
        _check_new_trip(shuttle, started, now)
        shuttle.tracking_started_at = started
    elif shuttle.tracking_route_id is None:
        return
    elif shuttle.tracking_route_id != route.id:
        raise Conflict("This trip is no longer active.")
    end_tracking(shuttle)


# Return True when position lies within STOP_RADIUS_KM of stop.
def _at_stop(position, stop):
    target = {"lat": float(stop.latitude), "lng": float(stop.longitude)}
    return distance_km(position, target) <= STOP_RADIUS_KM


# Infer the initial stop order when a trip has not yet recorded any stop visit.
def _first_observed_stop(shuttle, stops, position):
    if _at_stop(position, stops[0][1]):
        return 0
    matches = [(order, stop) for order, stop in stops[1:] if _at_stop(position, stop)]
    if len(matches) != 1:
        return None
    order, stop = matches[0]
    if order != stops[-1][0]:
        return order
    # A shuttle may be parked at the terminal before its run. Count arrival
    # there only after observing it enter from outside the stop.
    if not shuttle.last_updated_at:
        return None
    previous = {"lat": float(shuttle.latitude), "lng": float(shuttle.longitude)}
    return None if _at_stop(previous, stop) else order


# Determine which forward route stop (if any) was newly reached by position.
def _reached_stop(shuttle, route, position):
    order = shuttle.last_stop_order
    stops = [(0, route.pickup_location)]
    stops.extend((stop.stop_order, stop.pickup_location or stop) for stop in route.stops)
    if order is None:
        return _first_observed_stop(shuttle, stops, position)
    current_stop = next((stop for index, stop in stops if index == order), None)
    previous = {"lat": float(shuttle.latitude), "lng": float(shuttle.longitude)}
    if current_stop and _at_stop(previous, current_stop) and _at_stop(position, current_stop):
        return None  # Staying put cannot confirm another visit to the same station.
    upcoming = [(index, stop) for index, stop in stops if index > order]
    if upcoming and _at_stop(position, upcoming[0][1]):
        return upcoming[0][0]
    # Resume after missing a GPS fix only if the later station is unambiguous.
    matches = [index for index, stop in stops if _at_stop(position, stop)]
    if len(matches) == 1 and matches[0] > order:
        return matches[0]
    return None


# Record a monotonic GPS reading for an active trip and advance stop progress when reached.
def _record_fix(shuttle, route, started, data, now):
    observed = _timestamp(data, "observedAt", now)
    lat, lng = _coords(data)
    if observed < started:
        raise Conflict("The GPS fix predates this trip.")
    # Ignore duplicates and out-of-order delivery without changing the public position.
    if shuttle.last_updated_at and observed <= utc(shuttle.last_updated_at):
        return
    reached = _reached_stop(shuttle, route, {"lat": lat, "lng": lng})
    if reached is not None:
        shuttle.last_stop_order = reached
        shuttle.last_stop_at = observed
    shuttle_repository.update_shuttle_position(shuttle, latitude=lat, longitude=lng, updated_at=observed)


# Load and authorize the active shuttle route referenced by a GPS trip event.
def _route(shuttle, route_id, actor):
    if type(route_id) is not int or not 0 < route_id < 2**63:
        raise BadRequest("Select a route for this trip.")
    route = db.session.get(ShuttleRoute, route_id, options=[
        defaultload(ShuttleRoute.stops).joinedload(RouteStop.pickup_location),
    ])
    if route is None or route.shuttle_id != shuttle.id or not route.is_active:
        raise NotFound("Active shuttle route not found.")
    if actor.role == "DRIVER" and route.driver_user_id != actor.id:
        raise Forbidden("This route is assigned to another driver.")
    return route


# Apply a manual coordinate update when no live tracked trip is running.
def _legacy_position(shuttle, data, actor):
    if actor.role == "DRIVER" and not any(r.driver_user_id == actor.id and r.is_active for r in shuttle.routes):
        raise Forbidden("Drivers can only update positions for shuttles on their assigned routes.")
    if shuttle.tracking_route_id is not None:
        raise Conflict("Updates during a tracked trip require its route and start time.")
    lat, lng = _coords(data)
    shuttle_repository.update_shuttle_position(shuttle, latitude=lat, longitude=lng)


# Authorize and dispatch a start, fix, stop, or legacy manual shuttle position update.
def update_position(shuttle_id, data, actor):
    lock_fleet_writes(shared=True)
    db.session.refresh(actor, ["role", "is_active"])
    if not actor.is_active or actor.role not in ("ADMIN", "DRIVER"):
        raise Forbidden("This account cannot share shuttle positions.")
    shuttle = db.session.scalar(db.select(Shuttle).where(Shuttle.id == shuttle_id).with_for_update())
    if shuttle is None or not shuttle.is_active:
        raise NotFound("Active shuttle not found.")
    if not ({"action", "routeId", "tripStartedAt", "observedAt"} & data.keys()):
        _legacy_position(shuttle, data, actor)
        return shuttle

    route = _route(shuttle, data.get("routeId"), actor)
    now = datetime.now(timezone.utc)
    started = _timestamp(data, "tripStartedAt", now)
    action = data.get("action", "fix")
    if action == "start":
        _start(shuttle, route, started, now)
    elif action == "stop":
        _stop(shuttle, route, started, now)
    elif action == "fix":
        if utc(shuttle.tracking_started_at) != started or shuttle.tracking_route_id != route.id:
            raise Conflict("This trip is no longer active.")
        _record_fix(shuttle, route, started, data, now)
    else:
        raise BadRequest("action must be start, fix or stop.")
    return shuttle
