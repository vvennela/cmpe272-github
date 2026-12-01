from datetime import time

from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import BadRequest, Conflict, NotFound

from backend.database import db
from backend.models import User
from backend.models.Route import effective_seats
from backend.repositories import (
    company_repository,
    employee_repository,
    location_repository,
    route_repository,
    shuttle_repository,
    user_repository,
)
from backend.services import google_maps, gps_tracking
from backend.services.fleet_capacity import check_route_schedule, check_shuttle_capacity, lock_fleet_writes
from backend.services.geo import parse_lat_lng
from backend.services.serializers import (
    serialize_company,
    serialize_employee_user,
    serialize_location,
    serialize_route,
    serialize_shuttle,
)
from backend.services.validation import (
    ADDRESS_MAX,
    NAME_MAX,
    PASSWORD_MAX,
    PASSWORD_MIN,
    LABEL_MAX,
    boolean,
    normalize_email,
    optional_text,
    parse_id as _parse_id,
    required_text,
    valid_password,
)

NOTES_MAX = 1000

# Accounts the admin employee APIs manage; ADMIN accounts are out of scope.
MANAGED_ROLES = ("EMPLOYEE", "DRIVER")
LOCATION_TYPES = ("COMPANY", "BART", "BUS_STOP")


def _parse_time(value, field_name):
    """Parse HH:MM or HH:MM:SS into a datetime.time object."""
    if not isinstance(value, str) or not value.strip():
        raise BadRequest(f"{field_name} is required in HH:MM format.")
    parts = value.strip().split(":")
    if len(parts) not in (2, 3):
        raise BadRequest(f"{field_name} must use HH:MM or HH:MM:SS format.")
    try:
        hours, minutes = int(parts[0]), int(parts[1])
        seconds = int(parts[2]) if len(parts) == 3 else 0
        return time(hours, minutes, seconds)
    except ValueError as exc:
        raise BadRequest(f"{field_name} is not a valid time.") from exc


def _resolve_coords(address, lat_raw, lng_raw, *, required=True):
    try:
        lat, lng = google_maps.resolve_coordinates(address, lat_raw, lng_raw)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    if lat is None and required:
        raise BadRequest("Click the map to select the pickup location or enter valid latitude and longitude.")
    return lat, lng


def get_company():
    return serialize_company(company_repository.get_company())


def update_company(data):
    lock_fleet_writes()
    name = required_text(data, "name", LABEL_MAX, "Company name")
    address = required_text(data, "address", ADDRESS_MAX, "Company address")
    lat, lng = _resolve_coords(address, data.get("latitude"), data.get("longitude"), required=False)
    company = company_repository.upsert_company(name=name, address=address, latitude=lat, longitude=lng)
    db.session.commit()
    return serialize_company(company)


def list_drivers():
    drivers = user_repository.list_drivers(active_only=True)
    return [{"id": d.id, "name": d.name, "email": d.email} for d in drivers]


def list_employees(search=None):
    return [serialize_employee_user(u) for u in employee_repository.list_employees(search=search, include_inactive=True)]


def create_employee(data):
    name = required_text(data, "name", NAME_MAX, "Name")
    address = required_text(data, "address", ADDRESS_MAX, "Address")
    try:
        email = normalize_email(data.get("email"))
    except ValueError as exc:
        raise BadRequest("Enter a valid email address.") from exc
    password = data.get("password")
    if not valid_password(password):
        raise BadRequest(f"Password must be between {PASSWORD_MIN} and {PASSWORD_MAX} characters.")
    if user_repository.get_by_email(email) is not None:
        raise Conflict("An account already uses this email address.")
    latitude, longitude = _resolve_coords(address, data.get("latitude"), data.get("longitude"), required=False)
    try:
        user = user_repository.create_employee_account(
            name=name, address=address, email=email, password=password,
            latitude=latitude, longitude=longitude,
        )
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("An account already uses this email address.") from exc
    return serialize_employee_user(user_repository.get_user_with_employee(user.id))


def _managed_user(user_id):
    user = user_repository.get_user_with_employee(user_id)
    if user is None or user.role not in MANAGED_ROLES:
        raise NotFound("Employee not found.")
    return user


def get_employee(user_id):
    return serialize_employee_user(_managed_user(user_id))


def update_employee(user_id, data):
    lock_fleet_writes()
    user = _managed_user(user_id)

    if "name" in data:
        user.name = required_text(data, "name", NAME_MAX, "Name")

    if "address" in data:
        address = required_text(data, "address", ADDRESS_MAX, "Address")
        user.address = address
        if "latitude" not in data and "longitude" not in data:
            lat, lng = _resolve_coords(address, None, None, required=False)
            user.latitude = lat
            user.longitude = lng

    if "latitude" in data or "longitude" in data:
        lat, lng = _resolve_coords(user.address, data.get("latitude"), data.get("longitude"), required=False)
        user.latitude = lat
        user.longitude = lng

    if "role" in data:
        role = data["role"]
        if role not in MANAGED_ROLES:
            raise BadRequest("role must be EMPLOYEE or DRIVER.")
        if role != user.role:
            # Routes may only reference active DRIVER users; riders only hold EMPLOYEE seats.
            if user.role == "DRIVER" and user.driven_routes:
                raise Conflict("Reassign this driver's routes before changing the role.")
            if role == "DRIVER" and user.employee is not None:
                user.employee.pickup_location_id = None
                user.employee.shuttle_route_id = None
            user.role = role

    if "isActive" in data:
        active = boolean(data, "isActive")
        if not active and user.role == "DRIVER" and user.driven_routes:
            raise Conflict("Reassign this driver's routes before deactivating the account.")
        user.is_active = active

    if "pickupLocationId" in data or "shuttleRouteId" in data:
        if user.role != "EMPLOYEE":
            raise BadRequest("Only employees can be assigned a pickup hub or shuttle route.")
        pickup_id = _parse_id(data["pickupLocationId"], "pickupLocationId") if data.get("pickupLocationId") is not None else None
        route_id = _parse_id(data["shuttleRouteId"], "shuttleRouteId") if data.get("shuttleRouteId") is not None else None
        emp = employee_repository.get_or_create_employee(user.id)
        # Keeping an existing assignment is allowed even after its hub or route was deactivated.
        if pickup_id is not None and pickup_id != emp.pickup_location_id:
            hub = location_repository.get_location(pickup_id)
            if hub is None or not hub.is_active:
                raise BadRequest("Selected pickup location does not exist or is inactive.")
        if route_id is not None and route_id != emp.shuttle_route_id:
            route = route_repository.get_route(route_id)
            if route is None or not route.is_active:
                raise BadRequest("Selected shuttle route does not exist or is inactive.")
        employee_repository.assign_employee(
            user.id,
            pickup_location_id=pickup_id if "pickupLocationId" in data else emp.pickup_location_id,
            shuttle_route_id=route_id if "shuttleRouteId" in data else emp.shuttle_route_id,
        )

    db.session.commit()
    return serialize_employee_user(user_repository.get_user_with_employee(user.id))


def delete_employee(user_id):
    lock_fleet_writes()
    user = _managed_user(user_id)
    if user.role == "DRIVER" and user.driven_routes:
        raise Conflict("Reassign this driver's routes before deleting the account.")
    # Deactivate if user is referenced elsewhere, otherwise delete account cleanly.
    try:
        db.session.delete(user)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        user = user_repository.get_user_with_employee(user_id)
        if user is not None:
            user.is_active = False
            db.session.commit()


def list_shuttles():
    return [serialize_shuttle(s) for s in shuttle_repository.list_shuttles(active_only=False)]


def create_shuttle(data):
    lock_fleet_writes()
    capacity = data.get("capacity")
    if type(capacity) is not int or capacity <= 0:
        raise BadRequest("Capacity must be a positive integer.")
    name = optional_text(data, "name", LABEL_MAX, "Shuttle name")
    try:
        lat, lng = parse_lat_lng(data.get("latitude"), data.get("longitude"), required=True)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    shuttle = shuttle_repository.create_shuttle(name=name, capacity=capacity, latitude=lat, longitude=lng)
    db.session.commit()
    return serialize_shuttle(shuttle_repository.get_shuttle(shuttle.id))


def update_shuttle(shuttle_id, data):
    lock_fleet_writes()
    shuttle = shuttle_repository.get_shuttle(shuttle_id)
    if shuttle is None:
        raise NotFound("Shuttle not found.")
    if "name" in data:
        shuttle.name = optional_text(data, "name", LABEL_MAX, "Shuttle name")
    if "capacity" in data:
        cap = data.get("capacity")
        if type(cap) is not int or cap <= 0:
            raise BadRequest("Capacity must be a positive integer.")
        if cap < shuttle.capacity:
            check_shuttle_capacity(shuttle_id, cap)
        shuttle.capacity = cap
    if "isActive" in data:
        shuttle.is_active = boolean(data, "isActive")
        if not shuttle.is_active and shuttle.tracking_route_id is not None:
            gps_tracking.end_tracking(shuttle)
    if "latitude" in data or "longitude" in data:
        if shuttle.tracking_route_id is not None:
            raise Conflict("Stop GPS sharing before changing the shuttle position manually.")
        try:
            lat, lng = parse_lat_lng(
                data.get("latitude", shuttle.latitude),
                data.get("longitude", shuttle.longitude),
                required=True,
            )
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc
        shuttle_repository.update_shuttle_position(shuttle, latitude=lat, longitude=lng)
    db.session.commit()
    return serialize_shuttle(shuttle_repository.get_shuttle(shuttle.id))


def update_shuttle_position(shuttle_id, data, actor):
    shuttle = gps_tracking.update_position(shuttle_id, data, actor)
    db.session.commit()
    return serialize_shuttle(shuttle)


def delete_shuttle(shuttle_id):
    lock_fleet_writes()
    shuttle = shuttle_repository.get_shuttle(shuttle_id)
    if shuttle is None:
        raise NotFound("Shuttle not found.")
    if shuttle.routes:
        raise Conflict("Cannot delete a shuttle assigned to existing routes; deactivate it instead.")
    db.session.delete(shuttle)
    db.session.commit()


def _location_type(value):
    if value not in LOCATION_TYPES:
        raise BadRequest("type must be COMPANY, BART, or BUS_STOP.")
    return value


def list_locations():
    return [serialize_location(loc) for loc in location_repository.list_locations(active_only=False)]


def create_location(data):
    lock_fleet_writes()
    loc_type = _location_type(data.get("type", "BUS_STOP"))
    name = required_text(data, "name", LABEL_MAX, "Location name")
    address = required_text(data, "address", ADDRESS_MAX, "Location address")
    lat, lng = _resolve_coords(address, data.get("latitude"), data.get("longitude"), required=True)
    loc = location_repository.create_location(
        type=loc_type,
        name=name,
        address=address,
        latitude=lat,
        longitude=lng,
        parking_notes=optional_text(data, "parkingNotes", NOTES_MAX, "Parking notes"),
        bike_parking_notes=optional_text(data, "bikeParkingNotes", NOTES_MAX, "Bike parking notes"),
    )
    db.session.commit()
    return serialize_location(loc)


def update_location(location_id, data):
    lock_fleet_writes()
    loc = location_repository.get_location(location_id)
    if loc is None:
        raise NotFound("Pickup location not found.")
    if "type" in data:
        loc.type = _location_type(data["type"])
    if "name" in data:
        loc.name = required_text(data, "name", LABEL_MAX, "Location name")
    if "address" in data:
        loc.address = required_text(data, "address", ADDRESS_MAX, "Location address")
    if "latitude" in data or "longitude" in data:
        lat, lng = _resolve_coords(loc.address, data.get("latitude"), data.get("longitude"), required=True)
        loc.latitude = lat
        loc.longitude = lng
    if "parkingNotes" in data:
        loc.parking_notes = optional_text(data, "parkingNotes", NOTES_MAX, "Parking notes")
    if "bikeParkingNotes" in data:
        loc.bike_parking_notes = optional_text(data, "bikeParkingNotes", NOTES_MAX, "Bike parking notes")
    if "isActive" in data:
        loc.is_active = boolean(data, "isActive")
    db.session.commit()
    return serialize_location(loc)


def delete_location(location_id):
    lock_fleet_writes()
    loc = location_repository.get_location(location_id)
    if loc is None:
        raise NotFound("Pickup location not found.")
    if loc.origin_routes or loc.destination_routes or loc.employees or loc.route_stops:
        raise Conflict("Pickup location is referenced by routes or employees; deactivate it instead.")
    db.session.delete(loc)
    db.session.commit()


def _validate_route_fields(data, *, existing=None):
    raw_shuttle_id = data.get("shuttleId", existing.shuttle_id if existing else None)
    shuttle_id = _parse_id(raw_shuttle_id, "shuttleId") if raw_shuttle_id is not None else None
    shuttle = shuttle_repository.get_shuttle(shuttle_id) if shuttle_id is not None else None
    if shuttle is None or not shuttle.is_active:
        raise BadRequest("A valid active shuttle must be assigned.")

    raw_driver_id = data.get("driverUserId", existing.driver_user_id if existing else None)
    driver_user_id = _parse_id(raw_driver_id, "driverUserId") if raw_driver_id is not None else None
    if driver_user_id is not None:
        driver = db.session.get(User, driver_user_id)
        if driver is None or not driver.is_active or driver.role != "DRIVER":
            raise BadRequest("Assigned driver must be an active user with the DRIVER role.")

    raw_pickup_id = data.get("pickupLocationId", existing.pickup_location_id if existing else None)
    pickup_id = _parse_id(raw_pickup_id, "pickupLocationId") if raw_pickup_id is not None else None
    pickup = location_repository.get_location(pickup_id) if pickup_id is not None else None
    if pickup is None or not pickup.is_active:
        raise BadRequest("A valid active starting pickup location is required.")

    raw_dest_id = data.get("destinationLocationId", existing.destination_location_id if existing else None)
    dest_id = _parse_id(raw_dest_id, "destinationLocationId") if raw_dest_id is not None else None
    if dest_id is not None:
        dest = location_repository.get_location(dest_id)
        if dest is None or not dest.is_active:
            raise BadRequest("Destination location must be an active configured location.")

    route_type = data.get("routeType", existing.route_type if existing else "SHUTTLE")
    if route_type not in ("SHUTTLE", "BUS", "BART"):
        raise BadRequest("routeType must be SHUTTLE, BUS, or BART.")

    dep = _parse_time(data["departureTime"], "departureTime") if "departureTime" in data else existing.departure_time
    arr = _parse_time(data["arrivalTime"], "arrivalTime") if "arrivalTime" in data else existing.arrival_time

    stops_payload = None
    if "stops" in data:
        raw_stops = data.get("stops") or []
        if not isinstance(raw_stops, list):
            raise BadRequest("stops must be an ordered list.")
        stops_payload = []
        for idx, item in enumerate(raw_stops, start=1):
            if not isinstance(item, dict):
                raise BadRequest("Each stop must be an object.")
            raw_loc_id = item.get("pickupLocationId")
            if raw_loc_id is None:
                raise BadRequest("Each stop must reference an administrator-configured pickup location.")
            loc_id = _parse_id(raw_loc_id, "pickupLocationId")
            # GPS progress and ETAs identify stops by hub, so each hub may appear once per route.
            if loc_id == pickup.id or any(s["pickup_location_id"] == loc_id for s in stops_payload):
                raise BadRequest(f"Pickup location {loc_id} appears more than once on this route.")
            stop_loc = location_repository.get_location(loc_id)
            if stop_loc is None or not stop_loc.is_active:
                raise BadRequest(f"Configured pickup location {loc_id} was not found or is inactive.")
            stops_payload.append({
                "pickup_location_id": stop_loc.id,
                "name": stop_loc.name,
                "address": stop_loc.address,
                "latitude": stop_loc.latitude,
                "longitude": stop_loc.longitude,
                "stop_order": idx,
                "arrival_time": _parse_time(item["arrivalTime"], "stop arrivalTime") if item.get("arrivalTime") else None,
                "departure_time": _parse_time(item["departureTime"], "stop departureTime") if item.get("departureTime") else None,
            })

    name = optional_text(data, "name", LABEL_MAX, "Route name") if "name" in data else (existing.name if existing else None)
    is_active = boolean(data, "isActive") if "isActive" in data else (existing.is_active if existing else True)

    return {
        "name": name,
        "shuttle_id": shuttle.id,
        "driver_user_id": driver_user_id,
        "pickup_location_id": pickup.id,
        "destination_location_id": dest_id,
        "departure_time": dep,
        "arrival_time": arr,
        "route_type": route_type,
        "is_active": is_active,
        "stops": stops_payload,
    }


def list_routes():
    return [serialize_route(r) for r in route_repository.list_routes(active_only=False)]


def create_route(data):
    lock_fleet_writes()
    if "departureTime" not in data or "arrivalTime" not in data:
        raise BadRequest("departureTime and arrivalTime are required.")
    parsed = _validate_route_fields(data)
    check_route_schedule(parsed)
    stops = parsed.pop("stops") or []
    route = route_repository.create_route(**parsed, stops=stops)
    db.session.commit()
    return serialize_route(route_repository.get_route(route.id))


def update_route(route_id, data):
    lock_fleet_writes()
    route = route_repository.get_route(route_id)
    if route is None:
        raise NotFound("Shuttle route not found.")
    parsed = _validate_route_fields(data, existing=route)
    check_route_schedule(parsed, route)
    if parsed["shuttle_id"] != route.shuttle_id:
        replacement = shuttle_repository.get_shuttle(parsed["shuttle_id"])
        if len(route.employees) > effective_seats(replacement.capacity, route.seat_limit):
            raise Conflict("The replacement shuttle has fewer seats than the route's assigned riders.")
    stops = parsed.pop("stops")
    if route.shuttle.tracking_route_id == route.id and (
        stops is not None or any(parsed[field] != getattr(route, field) for field in
                                 ("shuttle_id", "driver_user_id", "pickup_location_id", "is_active"))
    ):
        gps_tracking.end_tracking(route.shuttle)
    for field, value in parsed.items():
        setattr(route, field, value)
    if stops is not None:
        route_repository.replace_stops(route, stops)
    db.session.commit()
    return serialize_route(route_repository.get_route(route.id))


def delete_route(route_id):
    lock_fleet_writes()
    route = route_repository.get_route(route_id)
    if route is None:
        raise NotFound("Shuttle route not found.")
    if route.employees:
        raise Conflict("Route has assigned employees; unassign employees or deactivate it instead.")
    if route.shuttle.tracking_route_id == route.id:
        # The FK would null tracking_route_id but leave stop progress behind.
        gps_tracking.end_tracking(route.shuttle)
    db.session.delete(route)
    db.session.commit()


def monitoring_overview():
    """Return active routes, assigned drivers, shuttle positions, and seat availability."""
    routes = route_repository.list_routes(active_only=False)
    shuttles = shuttle_repository.list_shuttles(active_only=False)
    return {
        "company": get_company(),
        "routes": [serialize_route(r) for r in routes],
        "shuttles": [serialize_shuttle(s) for s in shuttles],
    }
