from datetime import timedelta
from math import ceil

from werkzeug.exceptions import BadRequest, NotFound

from backend.database import db
from backend.repositories import (
    company_repository,
    employee_repository,
    location_repository,
    route_repository,
)
from backend.services import google_maps
from backend.services.fleet_capacity import lock_fleet_writes, seat_summary
from backend.services.geo import distance_km
from backend.services.integrations.transit_adapter import estimate_segment
from backend.services.serializers import serialize_company
from backend.services.shuttle_tracking import get_pickup_eta, utc
from backend.services.validation import ADDRESS_MAX, clean_text

ALERT_WINDOW_MINUTES = 5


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
    for route in route_repository.list_routes(active_only=True):
        if _in_service(route):
            routes_by_hub.setdefault(route.pickup_location_id, []).append(_route_summary(route))

    nearby_hubs = []
    for loc in location_repository.list_locations(active_only=True):
        if loc.type == "COMPANY":
            continue
        pos = _coords(loc)
        nearby_hubs.append({
            "id": loc.id,
            "name": loc.name,
            "type": loc.type,
            "address": loc.address,
            "latitude": pos["lat"],
            "longitude": pos["lng"],
            "distanceKm": round(distance_km(home, pos), 2) if home else None,
            "parkingNotes": loc.parking_notes,
            "bikeParkingNotes": loc.bike_parking_notes,
            "routes": routes_by_hub.get(loc.id, []),
        })
    if home:
        nearby_hubs.sort(key=lambda item: item["distanceKm"])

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
        "home": {"address": user.address, "latitude": home["lat"] if home else None,
                 "longitude": home["lng"] if home else None},
        "company": serialize_company(company),
        "assignedHub": assigned_hub,
        "assignedRoute": assigned_route,
        "nearbyHubs": nearby_hubs,
    }


def update_home_address(user, data):
    """Save an employee home address with supplied or geocoded coordinates."""
    address = clean_text(data.get("address"), ADDRESS_MAX)
    if address is None:
        raise BadRequest(f"Enter a home address of {ADDRESS_MAX} characters or fewer.")
    try:
        lat, lng = google_maps.resolve_coordinates(address, data.get("latitude"), data.get("longitude"))
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc

    lock_fleet_writes()
    user.address = address
    # Never keep coordinates from a previous address: they would drive hub ranking and fleet plans.
    user.latitude = lat
    user.longitude = lng
    db.session.commit()

    payload = get_employee_dashboard_state(user)
    if lat is None:
        payload["warning"] = "Address saved, but coordinates could not be geocoded automatically."
    return payload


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
