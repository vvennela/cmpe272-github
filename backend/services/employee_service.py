from datetime import timedelta
from math import ceil

from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import BadRequest, Conflict, Forbidden, NotFound

from backend.database import db
from backend.repositories import (
    company_repository,
    employee_repository,
    location_repository,
    route_repository,
    user_repository,
)
from backend.services import google_maps, gps_report
from backend.services.fleet_capacity import lock_fleet_writes, seat_summary
from backend.services.geo import distance_km, pickup_rank
from backend.services.integrations.transit_adapter import estimate_segment
from backend.services.serializers import serialize_company
from backend.services.shuttle_tracking import get_pickup_eta, utc
from backend.services.validation import (
    ADDRESS_MAX,
    NAME_MAX,
    PASSWORD_MAX,
    PASSWORD_MIN,
    clean_text,
    normalize_email,
    valid_password,
)

ALERT_WINDOW_MINUTES = 5


# Return float {lat, lng} coordinates from a model row, or None when unset.
def _coords(row):
    if row.latitude is None or row.longitude is None:
        return None
    return {"lat": float(row.latitude), "lng": float(row.longitude)}


def _in_service(route):
    """A route runs only while it and its vehicle are both active (same rule as the public map)."""
    return bool(route.is_active and route.shuttle and route.shuttle.is_active)


def _route_summary(route):
    return {
        "id": route.id,
        "name": route.display_name,
        "shuttleId": route.shuttle_id,
        "departureTime": route.departure_time.strftime("%H:%M"),
        "arrivalTime": route.arrival_time.strftime("%H:%M"),
        "routeType": route.route_type,
        **seat_summary(route),
    }


def _pickup_time(route, hub_id):
    if hub_id is None:
        return None
    if hub_id == route.pickup_location_id:
        return route.departure_time
    return next((stop.departure_time or stop.arrival_time for stop in route.stops
                 if stop.pickup_location_id == hub_id), None)


def get_employee_dashboard_state(user):
    """Return home address, company destination, assignment, and ranked nearby hubs."""
    company = company_repository.get_company()
    emp = employee_repository.get_employee_by_user_id(user.id)
    home = _coords(user)

    # Map in-service routes by their starting hub so nearby hubs include schedules and seat counts.
    routes_by_hub = {}
    served_hubs = set()  # same rule as the public map: hubs an in-service route starts or stops at
    for route in route_repository.list_routes(active_only=True):
        if _in_service(route):
            routes_by_hub.setdefault(route.pickup_location_id, []).append(_route_summary(route))
            served_hubs.add(route.pickup_location_id)
            served_hubs.update(stop.pickup_location_id for stop in route.stops if stop.pickup_location_id)

    nearby_hubs = []
    for loc in location_repository.list_locations(active_only=True):
        if loc.type == "COMPANY" or loc.id not in served_hubs:
            continue
        pos = _coords(loc)
        nearby_hubs.append({
            "id": loc.id,
            "name": loc.name,
            "type": loc.type,
            "address": loc.address,
            "latitude": pos["lat"],
            "longitude": pos["lng"],
            "distanceKm": distance_km(home, pos) if home else None,
            "parkingNotes": loc.parking_notes,
            "bikeParkingNotes": loc.bike_parking_notes,
            "routes": routes_by_hub.get(loc.id, []),
        })
    if home:
        nearby_hubs.sort(key=lambda item: pickup_rank(item["name"], item["distanceKm"]))
        for item in nearby_hubs:
            item["distanceKm"] = round(item["distanceKm"], 2)

    hub = emp.pickup_location if emp else None
    route = emp.shuttle_route if emp else None
    assigned_hub = None
    if hub:
        assigned_hub = {"id": hub.id, "name": hub.name, "address": hub.address, "type": hub.type,
                        "isActive": bool(hub.is_active)}
    assigned_route = None
    if route:
        pickup_time = _pickup_time(route, emp.pickup_location_id)
        destination = route.destination_location or (route.stops[-1] if route.stops else company)
        assigned_route = {
            **_route_summary(route),
            "shuttleName": route.shuttle.display_name,
            "pickupDepartureTime": pickup_time.strftime("%H:%M") if pickup_time else None,
            "destinationName": destination.name if destination else None,
            "isActive": _in_service(route),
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
            "latitude": home["lat"] if home else None,
            "longitude": home["lng"] if home else None,
        },
        "company": serialize_company(company),
        # The rider's own campus when assigned; otherwise the company address is their destination.
        "office": ({"id": emp.office.id, "name": emp.office.name, "address": emp.office.address}
                   if emp and emp.office else None),
        # Closest in-service hub to the saved home address (None until home has coordinates).
        "nearestHub": nearby_hubs[0] if home and nearby_hubs else None,
        "assignedHub": assigned_hub,
        "assignedRoute": assigned_route,
        "nearbyHubs": nearby_hubs,
    }


# Validate, resolve coordinates, and apply a home address/coordinate update onto user.
def _apply_home_address(user, data):
    raw_address = data.get("address") if "address" in data else user.address
    address = clean_text(raw_address, ADDRESS_MAX)
    if address is None:
        raise BadRequest(f"Enter a home address of {ADDRESS_MAX} characters or fewer.")
    try:
        lat, lng = google_maps.resolve_coordinates(address, data.get("latitude"), data.get("longitude"))
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc

    user.address = address
    # Never keep coordinates from a previous address: they would drive hub ranking and fleet plans.
    user.latitude = lat
    user.longitude = lng
    return "Address saved, but coordinates could not be geocoded automatically." if lat is None else None


# Save an employee home address with supplied or geocoded coordinates.
def update_home_address(user, data):
    """Save an employee home address and geocode or validate its coordinates."""
    lock_fleet_writes()
    geocode_warning = _apply_home_address(user, {**data, "address": data.get("address")})
    db.session.commit()

    payload = get_employee_dashboard_state(user)
    if geocode_warning:
        payload["warning"] = geocode_warning
    return payload


# Alert only for the signed-in rider's own in-service route and active pickup hub.
def arrival_alert(user, now):
    """Alert only for the signed-in rider's own in-service route and active pickup hub."""
    emp = employee_repository.get_employee_by_user_id(user.id)
    route = emp.shuttle_route if emp else None
    hub = emp.pickup_location if emp else None
    if not route or not _in_service(route) or not hub or not hub.is_active:
        return None
    shuttle = route.shuttle
    # Read names first: get_pickup_eta releases the database session.
    alert = {"shuttle": shuttle.display_name, "hub": hub.name}
    reported = utc(shuttle.last_updated_at)
    if not reported or reported > now:
        return None
    if shuttle.tracking_route_id is None:
        # Position-only devices do not report a trip or stop progress.
        if now - reported >= timedelta(minutes=ALERT_WINDOW_MINUTES):
            return None
        minutes = estimate_segment(
            "DRIVE", {"lat": shuttle.latitude, "lng": shuttle.longitude},
            {"lat": hub.latitude, "lng": hub.longitude}, shuttle.name, hub.name,
        ).duration_minutes
    else:
        try:
            eta = get_pickup_eta(route.id, hub.id, now)
        except NotFound:
            return None
        if eta["status"] == "arrived":
            minutes = 0
        elif eta["status"] == "live":
            minutes = ceil((utc(eta["arrivalAt"]) - now).total_seconds() / 60)
        else:
            return None
        reported = utc(eta["updatedAt"])
    if minutes > ALERT_WINDOW_MINUTES:
        return None
    return {**alert, "minutes": minutes, "reportedAt": reported.isoformat()}


# Validate and save self-service updates to the signed-in user's name, email, password, or home address.
def update_profile(user, data):
    lock_fleet_writes()
    if "name" in data:
        name = clean_text(data.get("name"), NAME_MAX)
        if name is None:
            raise BadRequest(f"Enter a name using {NAME_MAX} characters or fewer.")
        user.name = name

    if "email" in data:
        try:
            email = normalize_email(data.get("email", ""))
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
        if not valid_password(new_password):
            raise BadRequest(f"Password must be between {PASSWORD_MIN} and {PASSWORD_MAX} characters.")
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


def my_shuttle(user, now):
    """The rider's own shuttle: where it is, how far along its trip, and when it reaches their stop."""
    emp = employee_repository.get_employee_by_user_id(user.id)
    route = emp.shuttle_route if emp else None
    if route is None:
        return {"assigned": False}
    hub_id = emp.pickup_location_id
    hub_name = emp.pickup_location.name if emp.pickup_location else None
    scheduled = _pickup_time(route, hub_id)
    report = gps_report.route_report(route.id, now)
    for stop in report["stops"]:
        stop["yours"] = stop["hubId"] == hub_id
    pickup = {"name": hub_name, "scheduled": scheduled.strftime("%H:%M") if scheduled else None,
              "status": None, "arrivalAt": None}
    if hub_id is not None and report["status"] == "live":
        try:
            eta = get_pickup_eta(route.id, hub_id, now)  # releases the session; nothing ORM is used after
            pickup.update(status=eta["status"], arrivalAt=eta["arrivalAt"])
        except NotFound:
            pass
    return {"assigned": True, **report, "pickup": pickup}
