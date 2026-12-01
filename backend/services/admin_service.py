from datetime import time

from flask import current_app
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import BadRequest, Conflict, HTTPException, NotFound

from backend.database import db
from backend.models import Employee, User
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
    """Use supplied coordinates directly or geocode only when a provider key is configured."""
    try:
        lat, lng = parse_lat_lng(lat_raw, lng_raw, required=False)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    if lat is not None and lng is not None:
        return lat, lng
    # Only call Google geocoding when GOOGLE_MAPS_API_KEY is configured.
    if current_app.config.get("GOOGLE_MAPS_API_KEY"):
        try:
            geo = google_maps.geocode_address(address)
        except (HTTPException, ValueError):
            geo = None
        if geo:
            return geo["lat"], geo["lng"]
    if required:
        raise BadRequest("Click the map to select the pickup location or enter valid latitude and longitude.")
    return None, None


# Serialize company profile fields and coordinates for API responses.
def serialize_company(company):
    if company is None:
        return None
    return {
        "id": company.id,
        "name": company.name,
        "address": company.address,
        "latitude": float(company.latitude) if company.latitude is not None else None,
        "longitude": float(company.longitude) if company.longitude is not None else None,
    }


# Serialize a pickup hub or company office location with operator parking notes.
def serialize_location(location):
    return {
        "id": location.id,
        "type": location.type,
        "name": location.name,
        "address": location.address,
        "latitude": float(location.latitude),
        "longitude": float(location.longitude),
        "parkingNotes": location.parking_notes,
        "bikeParkingNotes": location.bike_parking_notes,
        "isActive": bool(location.is_active),
    }


# Serialize shuttle vehicle state, last fix timestamp, and assigned route IDs.
def serialize_shuttle(shuttle):
    return {
        "id": shuttle.id,
        "name": shuttle.name or f"Shuttle {shuttle.id}",
        "capacity": shuttle.capacity,
        "latitude": float(shuttle.latitude),
        "longitude": float(shuttle.longitude),
        "isActive": bool(shuttle.is_active),
        "lastUpdatedAt": shuttle.last_updated_at.isoformat() if shuttle.last_updated_at else None,
        "routeIds": [route.id for route in shuttle.routes],
    }


# Serialize a shuttle route with occupancy metrics, driver details, and ordered stops.
def serialize_route(route):
    assigned_riders = len(route.employees)
    capacity = route.effective_capacity
    return {
        "id": route.id,
        "name": route.name or f"Route {route.id}",
        "shuttleId": route.shuttle_id,
        "shuttleName": (route.shuttle.name or f"Shuttle {route.shuttle.id}") if route.shuttle else None,
        "capacity": capacity,
        "assignedRiders": assigned_riders,
        "availableSeats": max(0, capacity - assigned_riders),
        "driverUserId": route.driver_user_id,
        "driverName": route.driver.name if route.driver else None,
        "pickupLocationId": route.pickup_location_id,
        "pickupLocationName": route.pickup_location.name if route.pickup_location else None,
        "destinationLocationId": route.destination_location_id,
        "destinationLocationName": route.destination_location.name if route.destination_location else None,
        "departureTime": route.departure_time.strftime("%H:%M"),
        "arrivalTime": route.arrival_time.strftime("%H:%M"),
        "routeType": route.route_type,
        "isActive": bool(route.is_active),
        "stops": [
            {
                "id": stop.id,
                "pickupLocationId": stop.pickup_location_id,
                "name": stop.name,
                "address": stop.address,
                "latitude": float(stop.latitude),
                "longitude": float(stop.longitude),
                "stopOrder": stop.stop_order,
                "arrivalTime": stop.arrival_time.strftime("%H:%M") if stop.arrival_time else None,
                "departureTime": stop.departure_time.strftime("%H:%M") if stop.departure_time else None,
            }
            for stop in route.stops
        ],
    }


# Serialize an employee user account with home address and shuttle assignment.
def serialize_employee_user(user):
    emp = user.employee
    return {
        "userId": user.id,
        "employeeId": emp.id if emp else None,
        "name": user.name,
        "email": user.email,
        "address": user.address,
        "latitude": float(user.latitude) if user.latitude is not None else None,
        "longitude": float(user.longitude) if user.longitude is not None else None,
        "role": user.role,
        "isActive": bool(user.is_active),
        "pickupLocationId": emp.pickup_location_id if emp else None,
        "pickupLocationName": emp.pickup_location.name if (emp and emp.pickup_location) else None,
        "shuttleRouteId": emp.shuttle_route_id if emp else None,
        "shuttleRouteName": (
            (emp.shuttle_route.name or f"Route {emp.shuttle_route.id}")
            if (emp and emp.shuttle_route)
            else None
        ),
    }


# Return the configured company profile or None if not yet created.
def get_company():
    return serialize_company(company_repository.get_company())


# Validate and save the company work destination name, address, and coordinates.
def update_company(data):
    lock_fleet_writes()
    name = (data.get("name") or "").strip()
    address = (data.get("address") or "").strip()
    if not name or len(name) > 255:
        raise BadRequest("Company name is required (255 characters or fewer).")
    if not address or len(address) > 500:
        raise BadRequest("Company address is required (500 characters or fewer).")
    lat, lng = _resolve_coords(address, data.get("latitude"), data.get("longitude"), required=False)
    company = company_repository.upsert_company(name=name, address=address, latitude=lat, longitude=lng)
    db.session.commit()
    return serialize_company(company)


# Serialize a driver user account with contact details, status, and assigned routes.
def serialize_driver(user):
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "address": user.address,
        "role": user.role,
        "isActive": bool(user.is_active),
        "assignedRoutes": [
            {"id": route.id, "name": route.name or f"Route {route.id}"}
            for route in user.driven_routes
        ],
    }


# Return all driver accounts formatted for admin management and route dropdowns.
def list_drivers():
    drivers = user_repository.list_drivers(active_only=False)
    return [serialize_driver(d) for d in drivers]


# Validate inputs and create an active EMPLOYEE or DRIVER user account cleanly.
def _create_user_account(data, *, role):
    name = data.get("name")
    address = data.get("address")
    password = data.get("password")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        raise BadRequest("Name must be 1 to 100 characters.")
    if not isinstance(address, str) or not address.strip() or len(address.strip()) > 500:
        raise BadRequest("Address must be 1 to 500 characters.")
    try:
        email = user_repository.normalize_email(data.get("email"))
    except ValueError as exc:
        raise BadRequest("Enter a valid email address.") from exc
    if not isinstance(password, str) or not 15 <= len(password) <= 128:
        raise BadRequest("Password must be between 15 and 128 characters.")
    if user_repository.get_by_email(email) is not None:
        raise Conflict("An account already uses this email address.")

    address = address.strip()
    latitude, longitude = _resolve_coords(
        address, data.get("latitude"), data.get("longitude"), required=False
    )

    user = User(
        name=name.strip(),
        address=address,
        email=email,
        role=role,
        latitude=latitude,
        longitude=longitude,
    )
    user.set_password(password)
    db.session.add(user)
    try:
        db.session.flush()
        if role == "EMPLOYEE":
            db.session.add(Employee(user_id=user.id))
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("An account already uses this email address.") from exc
    return user


# Return all employee accounts optionally filtered by a search string.
def list_employees(search=None):
    return [serialize_employee_user(u) for u in employee_repository.list_employees(search=search, include_inactive=True)]


# Validate inputs and create a new employee user account and initial rider record.
def create_employee(data):
    user = _create_user_account(data, role="EMPLOYEE")
    return serialize_employee_user(user_repository.get_user_with_employee(user.id))


# Validate inputs and create a new shuttle driver user account.
def create_driver(data):
    user = _create_user_account(data, role="DRIVER")
    return serialize_driver(user_repository.get_driver(user.id))


# Update a driver account's name, address, or active status.
def update_driver(user_id, data):
    lock_fleet_writes()
    user = user_repository.get_driver(user_id)
    if user is None:
        raise NotFound("Driver not found.")

    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name or len(name) > 100:
            raise BadRequest("Name must be 1 to 100 characters.")
        user.name = name

    if "address" in data:
        address = (data.get("address") or "").strip()
        if not address or len(address) > 500:
            raise BadRequest("Address must be 1 to 500 characters.")
        user.address = address

    if "isActive" in data:
        if not isinstance(data["isActive"], bool):
            raise BadRequest("isActive must be a boolean.")
        user.is_active = data["isActive"]

    db.session.commit()
    return serialize_driver(user_repository.get_driver(user.id))


# Delete a driver account when no shuttle routes reference them.
def delete_driver(user_id):
    lock_fleet_writes()
    user = user_repository.get_driver(user_id)
    if user is None:
        raise NotFound("Driver not found.")
    if user.driven_routes:
        raise Conflict("Driver is assigned to existing routes; unassign or deactivate them instead.")
    db.session.delete(user)
    db.session.commit()


# Fetch a single employee account by user ID or raise 404.
def get_employee(user_id):
    user = user_repository.get_user_with_employee(user_id)
    if user is None or user.role != "EMPLOYEE":
        raise NotFound("Employee not found.")
    return serialize_employee_user(user)


# Update employee profile fields, activation status, role, or shuttle/hub assignment.
def update_employee(user_id, data):
    lock_fleet_writes()
    user = user_repository.get_user_with_employee(user_id)
    if user is None or user.role not in ("EMPLOYEE", "DRIVER"):
        raise NotFound("Employee not found.")

    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name or len(name) > 100:
            raise BadRequest("Name must be 1 to 100 characters.")
        user.name = name

    if "address" in data:
        address = (data.get("address") or "").strip()
        if not address or len(address) > 500:
            raise BadRequest("Address must be 1 to 500 characters.")
        user.address = address
        if "latitude" not in data and "longitude" not in data:
            lat, lng = _resolve_coords(address, None, None, required=False)
            user.latitude = lat
            user.longitude = lng

    if "latitude" in data or "longitude" in data:
        lat, lng = _resolve_coords(user.address, data.get("latitude"), data.get("longitude"), required=False)
        user.latitude = lat
        user.longitude = lng

    if "isActive" in data:
        if not isinstance(data["isActive"], bool):
            raise BadRequest("isActive must be a boolean.")
        user.is_active = data["isActive"]

    if "role" in data and data["role"] in ("EMPLOYEE", "DRIVER"):
        user.role = data["role"]

    if user.role == "EMPLOYEE" and ("pickupLocationId" in data or "shuttleRouteId" in data):
        pickup_id = data.get("pickupLocationId")
        route_id = data.get("shuttleRouteId")
        if pickup_id is not None:
            hub = location_repository.get_location(pickup_id)
            if hub is None or not hub.is_active:
                raise BadRequest("Selected pickup location does not exist or is inactive.")
        if route_id is not None:
            route = route_repository.get_route(route_id)
            if route is None or not route.is_active:
                raise BadRequest("Selected shuttle route does not exist or is inactive.")
        emp = employee_repository.get_or_create_employee(user.id)
        employee_repository.assign_employee(
            user.id,
            pickup_location_id=data.get("pickupLocationId", emp.pickup_location_id),
            shuttle_route_id=data.get("shuttleRouteId", emp.shuttle_route_id),
        )

    db.session.commit()
    return serialize_employee_user(user_repository.get_user_with_employee(user.id))


# Permanently delete an employee user account by ID.
def delete_employee(user_id):
    lock_fleet_writes()
    user = user_repository.get_user_with_employee(user_id)
    if user is None or user.role != "EMPLOYEE":
        raise NotFound("Employee not found.")
    # Deactivate if user is referenced elsewhere, otherwise delete account cleanly.
    db.session.delete(user)
    db.session.commit()


# Return all shuttle vehicles formatted for admin views.
def list_shuttles():
    return [serialize_shuttle(s) for s in shuttle_repository.list_shuttles(active_only=False)]


# Validate inputs and create a new shuttle vehicle record.
def create_shuttle(data):
    lock_fleet_writes()
    capacity = data.get("capacity")
    if type(capacity) is not int or capacity <= 0:
        raise BadRequest("Capacity must be a positive integer.")
    name = (data.get("name") or "").strip() or None
    try:
        lat, lng = parse_lat_lng(data.get("latitude"), data.get("longitude"), required=True)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    shuttle = shuttle_repository.create_shuttle(name=name, capacity=capacity, latitude=lat, longitude=lng)
    db.session.commit()
    return serialize_shuttle(shuttle_repository.get_shuttle(shuttle.id))


# Update shuttle metadata, active status, capacity, or manual coordinates.
def update_shuttle(shuttle_id, data):
    lock_fleet_writes()
    shuttle = shuttle_repository.get_shuttle(shuttle_id)
    if shuttle is None:
        raise NotFound("Shuttle not found.")
    if "name" in data:
        shuttle.name = (data.get("name") or "").strip() or None
    if "capacity" in data:
        cap = data.get("capacity")
        if type(cap) is not int or cap <= 0:
            raise BadRequest("Capacity must be a positive integer.")
        if cap < shuttle.capacity:
            check_shuttle_capacity(shuttle_id, cap)
        shuttle.capacity = cap
    if "isActive" in data:
        if not isinstance(data["isActive"], bool):
            raise BadRequest("isActive must be a boolean.")
        shuttle.is_active = data["isActive"]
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


# Commit a driver GPS fix or manual admin position update and return the shuttle payload.
def update_shuttle_position(shuttle_id, data, actor):
    shuttle = gps_tracking.update_position(shuttle_id, data, actor)
    db.session.commit()
    return serialize_shuttle(shuttle)


# Delete a shuttle vehicle when it is not referenced by any routes.
def delete_shuttle(shuttle_id):
    lock_fleet_writes()
    shuttle = shuttle_repository.get_shuttle(shuttle_id)
    if shuttle is None:
        raise NotFound("Shuttle not found.")
    if shuttle.routes:
        raise Conflict("Cannot delete a shuttle assigned to existing routes; deactivate it instead.")
    db.session.delete(shuttle)
    db.session.commit()


# Return all pickup hubs and office locations formatted for admin views.
def list_locations():
    return [serialize_location(loc) for loc in location_repository.list_locations(active_only=False)]


# Validate inputs, resolve coordinates if needed, and create a new pickup location.
def create_location(data):
    lock_fleet_writes()
    loc_type = data.get("type", "BUS_STOP")
    if loc_type not in ("COMPANY", "BART", "BUS_STOP"):
        raise BadRequest("type must be COMPANY, BART, or BUS_STOP.")
    name = (data.get("name") or "").strip()
    address = (data.get("address") or "").strip()
    if not name or not address:
        raise BadRequest("Location name and address are required.")
    lat, lng = _resolve_coords(address, data.get("latitude"), data.get("longitude"), required=True)
    loc = location_repository.create_location(
        type=loc_type,
        name=name,
        address=address,
        latitude=lat,
        longitude=lng,
        parking_notes=(data.get("parkingNotes") or "").strip() or None,
        bike_parking_notes=(data.get("bikeParkingNotes") or "").strip() or None,
    )
    db.session.commit()
    return serialize_location(loc)


# Update pickup location fields, coordinates, parking notes, or active status.
def update_location(location_id, data):
    lock_fleet_writes()
    loc = location_repository.get_location(location_id)
    if loc is None:
        raise NotFound("Pickup location not found.")
    if "type" in data:
        if data["type"] not in ("COMPANY", "BART", "BUS_STOP"):
            raise BadRequest("type must be COMPANY, BART, or BUS_STOP.")
        loc.type = data["type"]
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            raise BadRequest("Location name cannot be blank.")
        loc.name = name
    if "address" in data:
        address = (data.get("address") or "").strip()
        if not address:
            raise BadRequest("Location address cannot be blank.")
        loc.address = address
    if "latitude" in data or "longitude" in data:
        lat, lng = _resolve_coords(loc.address, data.get("latitude"), data.get("longitude"), required=True)
        loc.latitude = lat
        loc.longitude = lng
    if "parkingNotes" in data:
        loc.parking_notes = (data.get("parkingNotes") or "").strip() or None
    if "bikeParkingNotes" in data:
        loc.bike_parking_notes = (data.get("bikeParkingNotes") or "").strip() or None
    if "isActive" in data:
        if not isinstance(data["isActive"], bool):
            raise BadRequest("isActive must be a boolean.")
        loc.is_active = data["isActive"]
    db.session.commit()
    return serialize_location(loc)


# Delete a pickup location when no routes or employees depend on it.
def delete_location(location_id):
    lock_fleet_writes()
    loc = location_repository.get_location(location_id)
    if loc is None:
        raise NotFound("Pickup location not found.")
    if loc.origin_routes or loc.destination_routes or loc.employees or loc.route_stops:
        raise Conflict("Pickup location is referenced by routes or employees; deactivate it instead.")
    db.session.delete(loc)
    db.session.commit()


# Validate and normalize route foreign keys, schedule times, and ordered stop definitions.
def _validate_route_fields(data, *, existing=None):
    shuttle_id = data.get("shuttleId", existing.shuttle_id if existing else None)
    shuttle = shuttle_repository.get_shuttle(shuttle_id) if shuttle_id is not None else None
    if shuttle is None or not shuttle.is_active:
        raise BadRequest("A valid active shuttle must be assigned.")

    driver_user_id = data.get("driverUserId", existing.driver_user_id if existing else None)
    if driver_user_id is not None:
        driver = db.session.get(User, driver_user_id)
        if driver is None or not driver.is_active or driver.role != "DRIVER":
            raise BadRequest("Assigned driver must be an active user with the DRIVER role.")

    pickup_id = data.get("pickupLocationId", existing.pickup_location_id if existing else None)
    pickup = location_repository.get_location(pickup_id) if pickup_id is not None else None
    if pickup is None or not pickup.is_active:
        raise BadRequest("A valid active starting pickup location is required.")

    dest_id = data.get("destinationLocationId", existing.destination_location_id if existing else None)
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
            loc_id = item.get("pickupLocationId")
            if loc_id is None:
                raise BadRequest("Each stop must reference an administrator-configured pickup location.")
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

    return {
        "name": (data.get("name") if "name" in data else (existing.name if existing else None)),
        "shuttle_id": shuttle.id,
        "driver_user_id": driver_user_id,
        "pickup_location_id": pickup.id,
        "destination_location_id": dest_id,
        "departure_time": dep,
        "arrival_time": arr,
        "route_type": route_type,
        "is_active": data.get("isActive", existing.is_active if existing else True),
        "stops": stops_payload,
    }


# Return all shuttle routes formatted for the admin portal.
def list_routes():
    return [serialize_route(r) for r in route_repository.list_routes(active_only=False)]


# Validate schedule overlaps, create a new shuttle route with stops, and persist it.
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


# Update route schedule, stops, shuttle, or driver and reset active tracking if altered.
def update_route(route_id, data):
    lock_fleet_writes()
    route = route_repository.get_route(route_id)
    if route is None:
        raise NotFound("Shuttle route not found.")
    parsed = _validate_route_fields(data, existing=route)
    check_route_schedule(parsed, route)
    if parsed["shuttle_id"] != route.shuttle_id:
        replacement = shuttle_repository.get_shuttle(parsed["shuttle_id"])
        if len(route.employees) > replacement.capacity:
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


# Delete an unassigned shuttle route by ID.
def delete_route(route_id):
    lock_fleet_writes()
    route = route_repository.get_route(route_id)
    if route is None:
        raise NotFound("Shuttle route not found.")
    if route.employees:
        raise Conflict("Route has assigned employees; unassign employees or deactivate it instead.")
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
