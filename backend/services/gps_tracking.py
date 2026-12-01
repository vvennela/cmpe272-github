from datetime import datetime, timedelta, timezone

from werkzeug.exceptions import BadRequest, Conflict, Forbidden, NotFound

from backend.database import db
from backend.models import Shuttle, ShuttleRoute
from backend.repositories import shuttle_repository
from backend.services.fleet_capacity import lock_fleet_writes
from backend.services.geo import distance_km, parse_lat_lng
from backend.services.shuttle_tracking import STALE_AFTER, STOP_RADIUS_KM, utc


def available_routes(actor):
    query = db.select(ShuttleRoute).join(Shuttle, Shuttle.id == ShuttleRoute.shuttle_id).where(
        Shuttle.is_active.is_(True), ShuttleRoute.is_active.is_(True),
    )
    if actor.role == "DRIVER":
        query = query.where(ShuttleRoute.driver_user_id == actor.id)
    return db.session.scalars(query.order_by(ShuttleRoute.departure_time, ShuttleRoute.id)).all()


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


def _coords(data):
    try:
        return parse_lat_lng(data.get("latitude"), data.get("longitude"), required=True)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


def end_tracking(shuttle):
    shuttle.tracking_route_id = None
    shuttle.last_stop_order = None
    shuttle.last_stop_at = None
    shuttle.last_updated_at = None


def _start(shuttle, route, started, now):
    previous = shuttle.tracking_started_at
    if previous and utc(previous) == started and shuttle.tracking_route_id == route.id:
        return
    if previous and started <= utc(previous):
        raise Conflict("This trip has ended or a newer trip has started.")
    if now - started > STALE_AFTER:
        raise Conflict("The start request expired. Start a new trip.")
    if shuttle.tracking_route_id is not None:
        last_contact = shuttle.last_updated_at or shuttle.tracking_started_at
        if last_contact and now - utc(last_contact) < STALE_AFTER:
            raise Conflict("This shuttle is already sharing a trip. Stop that trip before starting another.")
    end_tracking(shuttle)
    shuttle.tracking_started_at = started
    shuttle.tracking_route_id = route.id


def _at_stop(position, stop):
    target = {"lat": float(stop.latitude), "lng": float(stop.longitude)}
    return distance_km(position, target) <= STOP_RADIUS_KM


def _reached_stop(shuttle, route, position):
    order = shuttle.last_stop_order
    if order is None:
        return 0 if _at_stop(position, route.pickup_location) else None
    stops = [(0, route.pickup_location)]
    stops.extend((stop.stop_order, stop) for stop in route.stops)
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


def _route(shuttle, route_id, actor):
    if type(route_id) is not int or not 0 < route_id < 2**63:
        raise BadRequest("Select a route for this trip.")
    route = db.session.get(ShuttleRoute, route_id)
    if route is None or route.shuttle_id != shuttle.id or not route.is_active:
        raise NotFound("Active shuttle route not found.")
    if actor.role == "DRIVER" and route.driver_user_id != actor.id:
        raise Forbidden("This route is assigned to another driver.")
    return route


def _legacy_position(shuttle, data, actor):
    if actor.role == "DRIVER" and not any(r.driver_user_id == actor.id and r.is_active for r in shuttle.routes):
        raise Forbidden("Drivers can only update positions for shuttles on their assigned routes.")
    if shuttle.tracking_route_id is not None:
        raise Conflict("Updates during a tracked trip require its route and start time.")
    lat, lng = _coords(data)
    shuttle_repository.update_shuttle_position(shuttle, latitude=lat, longitude=lng)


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
    elif action in ("stop", "fix"):
        if not shuttle.tracking_started_at or utc(shuttle.tracking_started_at) != started:
            raise Conflict("This trip is no longer active.")
        if action == "stop" and shuttle.tracking_route_id is None:
            return shuttle
        if shuttle.tracking_route_id != route.id:
            raise Conflict("This trip is no longer active.")
        if action == "stop":
            end_tracking(shuttle)
        else:
            _record_fix(shuttle, route, started, data, now)
    else:
        raise BadRequest("action must be start, fix or stop.")
    return shuttle
