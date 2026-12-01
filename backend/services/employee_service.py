from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import BadRequest, Conflict, Forbidden, HTTPException

from backend.database import db
from backend.services.fleet_capacity import lock_fleet_writes
from backend.repositories import (
    company_repository,
    employee_repository,
    location_repository,
    route_repository,
    user_repository,
)
from backend.services import google_maps
from backend.services.geo import distance_km, parse_lat_lng


# Serialize the company destination details exposed on employee dashboards.
def _company_payload(company):
    if company is None:
        return None
    return {
        "name": company.name,
        "address": company.address,
        "latitude": float(company.latitude) if company.latitude is not None else None,
        "longitude": float(company.longitude) if company.longitude is not None else None,
    }


def get_employee_dashboard_state(user):
    """Return home address, company destination, assignment, and ranked nearby hubs."""
    company = company_repository.get_company()
    emp = employee_repository.get_employee_by_user_id(user.id)
    locations = location_repository.list_locations(active_only=True)
    routes = route_repository.list_routes(active_only=True)

    home_coords = None
    if user.latitude is not None and user.longitude is not None:
        home_coords = {"lat": float(user.latitude), "lng": float(user.longitude)}

    # Map active routes by their starting hub so nearby hubs include schedules and seat counts.
    routes_by_hub = {}
    for route in routes:
        riders = len(route.employees)
        capacity = route.effective_capacity
        routes_by_hub.setdefault(route.pickup_location_id, []).append({
            "id": route.id,
            "name": route.name or f"Route {route.id}",
            "shuttleId": route.shuttle_id,
            "departureTime": route.departure_time.strftime("%H:%M"),
            "arrivalTime": route.arrival_time.strftime("%H:%M"),
            "capacity": capacity,
            "assignedRiders": riders,
            "availableSeats": max(0, capacity - riders),
            "routeType": route.route_type,
        })

    nearby_hubs = []
    for loc in locations:
        if loc.type == "COMPANY":
            continue
        pos = {"lat": float(loc.latitude), "lng": float(loc.longitude)}
        dist = round(distance_km(home_coords, pos), 2) if home_coords else None
        nearby_hubs.append({
            "id": loc.id,
            "name": loc.name,
            "type": loc.type,
            "address": loc.address,
            "latitude": pos["lat"],
            "longitude": pos["lng"],
            "distanceKm": dist,
            "parkingNotes": loc.parking_notes,
            "bikeParkingNotes": loc.bike_parking_notes,
            "routes": routes_by_hub.get(loc.id, []),
        })

    if home_coords:
        nearby_hubs.sort(key=lambda item: (item["distanceKm"] is None, item["distanceKm"] or 0))

    assigned_hub = None
    assigned_route = None
    if emp and emp.pickup_location:
        assigned_hub = {
            "id": emp.pickup_location.id,
            "name": emp.pickup_location.name,
            "address": emp.pickup_location.address,
            "type": emp.pickup_location.type,
        }
    if emp and emp.shuttle_route:
        r = emp.shuttle_route
        cap = r.effective_capacity
        riders = len(r.employees)
        pickup_time = r.departure_time if emp.pickup_location_id == r.pickup_location_id else None
        if pickup_time is None and emp.pickup_location_id is not None:
            pickup_time = next((stop.departure_time or stop.arrival_time for stop in r.stops
                                if stop.pickup_location_id == emp.pickup_location_id), None)
        destination = r.destination_location or (r.stops[-1] if r.stops else company)
        assigned_route = {
            "shuttleId": r.shuttle_id,
            "shuttleName": (r.shuttle.name if r.shuttle else None) or f"Shuttle {r.shuttle_id}",
            "pickupDepartureTime": pickup_time.strftime("%H:%M") if pickup_time else None,
            "destinationName": destination.name if destination else None,
            "id": r.id,
            "name": r.name or f"Route {r.id}",
            "departureTime": r.departure_time.strftime("%H:%M"),
            "arrivalTime": r.arrival_time.strftime("%H:%M"),
            "capacity": cap,
            "assignedRiders": riders,
            "availableSeats": max(0, cap - riders),
        }

    return {
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "role": user.role,
        },
        "home": {
            "address": user.address,
            "latitude": float(user.latitude) if user.latitude is not None else None,
            "longitude": float(user.longitude) if user.longitude is not None else None,
        },
        "company": _company_payload(company),
        "assignedHub": assigned_hub,
        "assignedRoute": assigned_route,
        "nearbyHubs": nearby_hubs,
    }


# Validate, optionally geocode, and apply a home address/coordinate update onto user.
def _apply_home_address(user, data):
    address = (data.get("address") or "").strip() if "address" in data else user.address
    if not address or len(address) > 500:
        raise BadRequest("Enter a home address of 500 characters or fewer.")
    try:
        lat, lng = parse_lat_lng(data.get("latitude"), data.get("longitude"), required=False)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc

    geocode_warning = None
    if lat is None and lng is None and ("address" in data or (user.latitude is None and user.longitude is None)):
        try:
            geo = google_maps.geocode_address(address)
        except (HTTPException, ValueError):
            geo = None
        if geo:
            lat, lng = geo["lat"], geo["lng"]
        else:
            geocode_warning = "Address saved, but coordinates could not be geocoded automatically."

    user.address = address
    if lat is not None and lng is not None:
        user.latitude = lat
        user.longitude = lng
    return geocode_warning


def update_home_address(user, data):
    """Save an employee home address and geocode or validate its coordinates."""
    lock_fleet_writes()
    geocode_warning = _apply_home_address(user, {**data, "address": data.get("address")})
    db.session.commit()

    payload = get_employee_dashboard_state(user)
    if geocode_warning:
        payload["warning"] = geocode_warning
    return payload


# Validate and save self-service updates to the signed-in user's name, email, password, or home address.
def update_profile(user, data):
    lock_fleet_writes()
    if "name" in data:
        name = data.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
            raise BadRequest("Enter a name using 100 characters or fewer.")
        user.name = name.strip()

    if "email" in data:
        try:
            email = user_repository.normalize_email(data.get("email"))
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc
        existing = user_repository.get_by_email(email)
        if existing is not None and existing.id != user.id:
            raise Conflict("An account already uses this email address.")
        user.email = email

    new_password = data.get("newPassword")
    if new_password is not None and new_password != "":
        current_password = data.get("currentPassword")
        if not isinstance(current_password, str) or not user.check_password(current_password):
            raise Forbidden("Current password is incorrect.")
        if not isinstance(new_password, str) or not 15 <= len(new_password) <= 128:
            raise BadRequest("Password must be between 15 and 128 characters.")
        user.set_password(new_password)

    geocode_warning = None
    if any(field in data for field in ("address", "latitude", "longitude")):
        geocode_warning = _apply_home_address(user, data)

    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise Conflict("An account already uses this email address.") from exc

    payload = get_employee_dashboard_state(user)
    if geocode_warning:
        payload["warning"] = geocode_warning
    return payload
