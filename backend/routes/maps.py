from datetime import datetime, timezone
from math import asin, cos, radians, sin, sqrt

from flask import Blueprint, current_app, request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from werkzeug.exceptions import BadGateway, BadRequest, HTTPException, NotFound, UnprocessableEntity

from backend.database import db
from backend.services import google_maps, shuttle_tracking


maps_api = Blueprint("maps", __name__, url_prefix="/api/map")


def rows(sql, **params):
    return db.session.execute(text(sql), params).mappings()


def route_rows(sql, **params):
    # Linked stops follow edits to their pickup hub. Older, unlinked stops
    # carry their own name and coordinates.
    return rows("""
        WITH mapped_stops AS (
            SELECT t.id, t.shuttle_route_id, t.pickup_location_id, t.stop_order, t.arrival_time, t.departure_time,
                   COALESCE(h.name, t.name) AS name, COALESCE(h.latitude, t.latitude) AS latitude,
                   COALESCE(h.longitude, t.longitude) AS longitude
              FROM route_stops t LEFT JOIN pickup_locations h ON h.id = t.pickup_location_id
        )
    """ + sql, **params)


def point(row):
    return {"lat": float(row["latitude"]), "lng": float(row["longitude"])}


@maps_api.errorhandler(SQLAlchemyError)
def data_unavailable(error):
    db.session.rollback()
    current_app.logger.error("Map database read failed (%s)", type(error).__name__)
    return {"error": "Shuttle data is unavailable. Check the database connection and schema."}, 503


@maps_api.get("/network")
def network():
    hubs = [
        {
            "id": str(row["id"]), "name": row["name"], "type": row["type"],
            "address": row["address"], "position": point(row),
            "parking": row["parking_notes"], "bikeParking": row["bike_parking_notes"],
        }
        for row in rows("""
            SELECT id, type, name, address, latitude, longitude, parking_notes, bike_parking_notes
            FROM pickup_locations WHERE is_active AND type <> 'COMPANY' ORDER BY name, id
        """)
    ]
    routes = {}
    for row in route_rows("""
        SELECT r.id, r.shuttle_id, r.pickup_location_id, r.departure_time, r.arrival_time,
               CASE WHEN r.seat_limit < s.capacity THEN r.seat_limit ELSE s.capacity END AS capacity,
               (SELECT COUNT(*) FROM employees e WHERE e.shuttle_route_id = r.id) AS riders,
               t.id AS stop_id, t.name, t.latitude, t.longitude, t.pickup_location_id AS stop_hub_id,
               t.arrival_time AS stop_arrival, t.departure_time AS stop_departure
        FROM shuttle_routes r
        JOIN shuttles s ON s.id = r.shuttle_id
        LEFT JOIN mapped_stops t ON t.shuttle_route_id = r.id
        JOIN pickup_locations h ON h.id = r.pickup_location_id
        WHERE r.is_active AND s.is_active AND h.is_active AND h.type <> 'COMPANY'
        ORDER BY r.departure_time, r.id, t.stop_order
    """):
        route_id = str(row["id"])
        if route_id not in routes:
            routes[route_id] = {
                "id": route_id, "hubId": str(row["pickup_location_id"]),
                "shuttleId": str(row["shuttle_id"]), "capacity": row["capacity"],
                "riders": row["riders"], "departure": str(row["departure_time"]),
                "arrival": str(row["arrival_time"]), "stops": [],
            }
        if row["stop_id"] is not None:
            routes[route_id]["stops"].append({
                "name": row["name"], "position": point(row),
                "hubId": str(row["stop_hub_id"]) if row["stop_hub_id"] is not None else None,
                "arrival": str(row["stop_arrival"]) if row["stop_arrival"] is not None else None,
                "departure": str(row["stop_departure"]) if row["stop_departure"] is not None else None,
            })
    return {"hubs": hubs, "routes": list(routes.values())}


@maps_api.get("/shuttles")
def shuttles():
    vehicles = rows("""
        SELECT s.id, s.latitude, s.longitude, s.last_updated_at, s.tracking_started_at,
               r.id AS tracking_route_id
          FROM shuttles s LEFT JOIN shuttle_routes r
            ON r.id = s.tracking_route_id AND r.shuttle_id = s.id AND r.is_active
         WHERE s.is_active ORDER BY s.id
    """)
    now = datetime.now(timezone.utc)
    return {"shuttles": [shuttle_tracking.public_position(row, now) for row in vehicles]}, 200, {"Cache-Control": "no-store"}


@maps_api.errorhandler(HTTPException)
def api_error(error):
    return {"error": error.description}, error.code


def json_body():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise BadRequest("Expected a JSON object.")
    return body


def coordinates(value):
    if not isinstance(value, dict):
        raise BadRequest("Expected coordinates with lat and lng.")
    for name, limit in (("lat", 90), ("lng", 180)):
        number = value.get(name)
        if type(number) not in (int, float) or not -limit <= number <= limit:
            raise BadRequest(f"{name} must be a number between {-limit} and {limit}.")
    return {"lat": value["lat"], "lng": value["lng"]}


def hub_position(hub_id):
    hub = rows("SELECT latitude, longitude FROM pickup_locations WHERE is_active AND type <> 'COMPANY' AND id = :id", id=hub_id).first()
    if hub is None:
        raise NotFound("Pickup hub not found.")
    return point(hub)


def distance_km(origin, target):
    lat1, lat2 = radians(origin["lat"]), radians(target["lat"])
    half_lng = radians(target["lng"] - origin["lng"]) / 2
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin(half_lng) ** 2
    return 12742 * asin(sqrt(min(1, h)))


@maps_api.post("/hubs/nearest")
def nearest_hub():
    body = json_body()
    if "address" in body:
        address = body["address"]
        if not isinstance(address, str) or not address.strip() or len(address.strip()) > 500:
            raise BadRequest("address must be a street address of 500 characters or fewer.")
        origin = google_maps.geocode_address(address.strip())
        if origin is None:
            raise UnprocessableEntity("No location was found for that street address.")
    else:
        origin = coordinates(body)
    hubs = rows("SELECT id, name, address, latitude, longitude FROM pickup_locations WHERE is_active AND type <> 'COMPANY' ORDER BY id")
    nearest = min(hubs, key=lambda hub: distance_km(origin, point(hub)), default=None)
    if nearest is None:
        raise NotFound("No active pickup hubs are configured.")
    position = point(nearest)
    return {"hub": {"id": str(nearest["id"]), "name": nearest["name"], "address": nearest["address"],
                    "position": position}, "distanceKm": distance_km(origin, position),
            "origin": {"lat": origin["lat"], "lng": origin["lng"],
                       "formattedAddress": origin.get("formattedAddress") if "address" in body else None}}


@maps_api.post("/hubs/<int:hub_id>/directions")
def pickup_directions(hub_id):
    body = json_body()
    mode = body.get("travelMode", "WALK")
    if mode not in ("WALK", "BICYCLE", "TRANSIT", "DRIVE"):
        raise BadRequest("travelMode must be WALK, BICYCLE, TRANSIT or DRIVE.")
    origin = body.get("origin")
    if isinstance(origin, str):
        origin = origin.strip()
        if not origin:
            raise BadRequest("Enter an origin address or coordinates.")
    else:
        origin = coordinates(origin)
    departure = body.get("departureTime")
    if departure is not None:
        try:
            departure = datetime.fromisoformat(departure)
        except (ValueError, TypeError):
            raise BadRequest("Enter a transit departure time with its time zone.") from None
        if mode != "TRANSIT" or departure.tzinfo is None:
            raise BadRequest("departureTime requires transit mode and a time zone.")
    destination = hub_position(hub_id)
    db.session.remove()
    return {"routes": google_maps.compute_routes(origin, destination, mode, steps=True, departure_time=departure)}


@maps_api.get("/hubs/<int:hub_id>/nearby")
def nearby(hub_id):
    category = request.args.get("category", "parking")
    if category not in google_maps.PLACE_TYPES:
        raise BadRequest("category must be parking, transit, cafe or restaurant.")
    position = hub_position(hub_id)
    db.session.remove()
    return {"places": google_maps.nearby_places(position, category)}


@maps_api.get("/routes/<int:route_id>/eta")
def shuttle_eta(route_id):
    hub_id = request.args.get("hubId", type=int)
    if "hubId" in request.args and (hub_id is None or hub_id < 1):
        raise BadRequest("hubId must be a positive integer.")
    records = route_rows("""
        SELECT r.id AS route_id, r.departure_time, r.pickup_location_id,
               s.id, s.latitude, s.longitude, s.last_updated_at, s.tracking_started_at,
               s.tracking_route_id, s.last_stop_order, s.last_stop_at,
               h.name, h.latitude AS hub_lat, h.longitude AS hub_lng,
               t.stop_order, t.pickup_location_id AS stop_hub_id, t.name AS stop_name,
               t.latitude AS stop_lat, t.longitude AS stop_lng, t.arrival_time, t.departure_time AS stop_departure
          FROM shuttle_routes r JOIN shuttles s ON s.id = r.shuttle_id
          JOIN pickup_locations h ON h.id = r.pickup_location_id
          LEFT JOIN mapped_stops t ON t.shuttle_route_id = r.id
         WHERE r.id = :id AND r.is_active AND s.is_active AND h.is_active
         ORDER BY t.stop_order
    """, id=route_id).all()
    if not records:
        raise NotFound("Shuttle route not found.")
    db.session.remove()
    stops = [row for row in records if row["stop_order"] is not None]
    result = shuttle_tracking.pickup_eta(records[0], stops, hub_id, datetime.now(timezone.utc))
    return result, 200, {"Cache-Control": "no-store"}


@maps_api.get("/routes/<int:route_id>/options")
def route_options(route_id):
    records = route_rows("""
        SELECT h.name AS hub_name, h.latitude AS hub_lat, h.longitude AS hub_lng,
               t.id, t.name, t.latitude, t.longitude
        FROM shuttle_routes r JOIN pickup_locations h ON h.id = r.pickup_location_id
        LEFT JOIN mapped_stops t ON t.shuttle_route_id = r.id
        WHERE r.id = :id ORDER BY t.stop_order
    """, id=route_id).all()
    if not records:
        raise NotFound("Shuttle route not found.")
    db.session.remove()
    hub = records[0]
    stops = [{"name": hub["hub_name"], "position": {"lat": float(hub["hub_lat"]), "lng": float(hub["hub_lng"])}}]
    stops.extend({"name": stop["name"], "position": point(stop)} for stop in records if stop["id"] is not None)
    if not 2 <= len(stops) <= 27:
        raise UnprocessableEntity("Route comparison needs 2 to 27 stops including endpoints.")

    origin, destination = stops[0]["position"], stops[-1]["position"]
    middle = [stop["position"] for stop in stops[1:-1]]
    options = []
    errors = {}
    variants = ["scheduled", "optimized"] if len(middle) >= 2 else ["scheduled"]
    for variant in variants:
        optimize = variant == "optimized"
        try:
            paths = google_maps.compute_routes(origin, destination, intermediate=middle,
                                               alternatives=not middle, optimize=optimize)
            for i, path in enumerate(paths):
                ordered = stops
                if optimize:
                    order = path.get("optimizedIntermediateWaypointIndex")
                    if (not isinstance(order, list) or not all(type(n) is int for n in order)
                            or sorted(order) != list(range(len(middle)))):
                        raise BadGateway("Google Maps returned an invalid stop order.")
                    ordered = [stops[0], *(stops[n + 1] for n in order), stops[-1]]
                options.append({"kind": "alternative" if i else variant, "stops": ordered, "route": path})
        except HTTPException as error:
            errors[variant] = error
    if not options and errors:
        raise next(iter(errors.values()))
    return {"options": options, "errors": {kind: err.description for kind, err in errors.items()}}
