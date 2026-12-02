"""JSON shapes for domain objects, shared by the admin and rider APIs."""
from backend.services.fleet_capacity import seat_summary


def _float(value):
    return float(value) if value is not None else None


def _clock(value):
    return value.strftime("%H:%M") if value is not None else None


def serialize_company(company):
    if company is None:
        return None
    return {
        "id": company.id,
        "name": company.name,
        "address": company.address,
        "latitude": _float(company.latitude),
        "longitude": _float(company.longitude),
    }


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


def serialize_shuttle(shuttle):
    return {
        "id": shuttle.id,
        "name": shuttle.display_name,
        "capacity": shuttle.capacity,
        "latitude": float(shuttle.latitude),
        "longitude": float(shuttle.longitude),
        "isActive": bool(shuttle.is_active),
        "lastUpdatedAt": shuttle.last_updated_at.isoformat() if shuttle.last_updated_at else None,
        "routeIds": [route.id for route in shuttle.routes],
    }


def serialize_route(route):
    return {
        "id": route.id,
        "name": route.display_name,
        "shuttleId": route.shuttle_id,
        "shuttleName": route.shuttle.display_name if route.shuttle else None,
        **seat_summary(route),
        "driverUserId": route.driver_user_id,
        "driverName": route.driver.name if route.driver else None,
        "pickupLocationId": route.pickup_location_id,
        "pickupLocationName": route.pickup_location.name if route.pickup_location else None,
        "destinationLocationId": route.destination_location_id,
        "destinationLocationName": route.destination_location.name if route.destination_location else None,
        "departureTime": _clock(route.departure_time),
        "arrivalTime": _clock(route.arrival_time),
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
                "arrivalTime": _clock(stop.arrival_time),
                "departureTime": _clock(stop.departure_time),
            }
            for stop in route.stops
        ],
    }


def serialize_employee_user(user):
    emp = user.employee
    hub = emp.pickup_location if emp else None
    route = emp.shuttle_route if emp else None
    office = emp.office if emp else None
    return {
        "userId": user.id,
        "employeeId": emp.id if emp else None,
        "name": user.name,
        "email": user.email,
        "address": user.address,
        "latitude": _float(user.latitude),
        "longitude": _float(user.longitude),
        "role": user.role,
        "isActive": bool(user.is_active),
        "pickupLocationId": emp.pickup_location_id if emp else None,
        "pickupLocationName": hub.name if hub else None,
        "shuttleRouteId": emp.shuttle_route_id if emp else None,
        "shuttleRouteName": route.display_name if route else None,
        "officeLocationId": emp.office_location_id if emp else None,
        "officeName": office.name if office else None,
    }
