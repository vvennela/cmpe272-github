from datetime import datetime, timezone

from flask import Blueprint, current_app, g, request
from sqlalchemy import text

from werkzeug.exceptions import BadGateway, BadRequest, HTTPException, NotFound, UnprocessableEntity

from backend.database import db
from backend.repositories.route_repository import route_rows
from backend.routes import json_body
from backend.routes.auth import login_required
from backend.routes.demo import demo_enabled
from backend.services import demo_motion, google_maps, shuttle_tracking
from backend.services.geo import distance_km, pickup_rank


maps_api = Blueprint("maps", __name__, url_prefix="/api/map")


# Execute a parameterized SQL statement and return mapping rows.
# A pickup hub is in service only while an active route on an active shuttle starts or stops there.
# Deactivating routes or shuttles therefore shrinks the rider-facing hub list.
SERVED_HUB = """
    h.is_active AND h.type <> 'COMPANY' AND EXISTS (
        SELECT 1 FROM shuttle_routes r JOIN shuttles s ON s.id = r.shuttle_id
         WHERE r.is_active AND s.is_active
           AND (r.pickup_location_id = h.id OR EXISTS (
                SELECT 1 FROM route_stops t WHERE t.shuttle_route_id = r.id AND t.pickup_location_id = h.id)))
"""


def rows(sql, **params):
    return db.session.execute(text(sql), params).mappings()


# Extract a {lat, lng} float coordinate dict from a mapping row.
def point(row):
    return {"lat": float(row["latitude"]), "lng": float(row["longitude"])}


@maps_api.get("/network")
def network():
    """Return active pickup hubs, scheduled shuttle routes, and ordered stops."""
    hubs = [
        {
            "id": str(row["id"]), "name": row["name"], "type": row["type"],
            "address": row["address"], "position": point(row),
            "parking": row["parking_notes"], "bikeParking": row["bike_parking_notes"],
        }
        for row in rows("""
            SELECT h.id, h.type, h.name, h.address, h.latitude, h.longitude, h.parking_notes, h.bike_parking_notes
            FROM pickup_locations h WHERE """ + SERVED_HUB + """ ORDER BY h.name, h.id
        """)
    ]
    routes = {}
    for row in route_rows("""
        SELECT r.id, r.shuttle_id, r.pickup_location_id, r.departure_time, r.arrival_time,
               -- Same rule as models.Route.effective_seats: a NULL seat_limit keeps full capacity.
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


# Return live and stale shuttle GPS positions for authenticated users only.
@maps_api.get("/shuttles")
@login_required
def shuttles():
    # Riders see only the shuttle on their own route and drivers only the ones they drive;
    # other vehicles' live positions are not theirs to watch.
    scope = {
        "EMPLOYEE": """ AND s.id IN (SELECT r2.shuttle_id FROM employees e
                                      JOIN shuttle_routes r2 ON r2.id = e.shuttle_route_id
                                     WHERE e.user_id = :uid)""",
        "DRIVER": " AND s.id IN (SELECT shuttle_id FROM shuttle_routes WHERE driver_user_id = :uid)",
    }.get(g.user.role, "")
    if demo_enabled(current_app.config):
        demo_motion.tick()  # demo builds: advance the simulated shuttle before reporting positions
    vehicles = rows("""
        SELECT s.id, s.latitude, s.longitude, s.last_updated_at, s.tracking_started_at,
               r.id AS tracking_route_id
          FROM shuttles s LEFT JOIN shuttle_routes r
            ON r.id = s.tracking_route_id AND r.shuttle_id = s.id AND r.is_active
         WHERE s.is_active""" + scope + " ORDER BY s.id", uid=g.user.id)
    now = datetime.now(timezone.utc)
    return {"shuttles": [shuttle_tracking.public_position(row, now) for row in vehicles]}, 200, {"Cache-Control": "no-store"}


# Validate and extract numeric {lat, lng} coordinates within geographic bounds.
def coordinates(value):
    if not isinstance(value, dict):
        raise BadRequest("Expected coordinates with lat and lng.")
    for name, limit in (("lat", 90), ("lng", 180)):
        number = value.get(name)
        if type(number) not in (int, float) or not -limit <= number <= limit:
            raise BadRequest(f"{name} must be a number between {-limit} and {limit}.")
    return {"lat": value["lat"], "lng": value["lng"]}


# Look up an active non-company pickup hub's {lat, lng} coordinates by ID.
def hub_position(hub_id):
    hub = rows("SELECT latitude, longitude FROM pickup_locations WHERE is_active AND type <> 'COMPANY' AND id = :id", id=hub_id).first()
    if hub is None:
        raise NotFound("Pickup hub not found.")
    return point(hub)


# Geocode an address if given and return the nearest active pickup hub.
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
    hubs = rows("SELECT h.id, h.name, h.address, h.latitude, h.longitude FROM pickup_locations h WHERE "
                + SERVED_HUB + " ORDER BY h.id")
    nearest = min(hubs, key=lambda hub: pickup_rank(hub["name"], distance_km(origin, point(hub))), default=None)
    if nearest is None:
        raise NotFound("No active pickup hubs are configured.")
    position = point(nearest)
    return {"hub": {"id": str(nearest["id"]), "name": nearest["name"], "address": nearest["address"],
                    "position": position}, "distanceKm": distance_km(origin, position),
            "origin": {"lat": origin["lat"], "lng": origin["lng"],
                       "formattedAddress": origin.get("formattedAddress") if "address" in body else None}}


# Compute Google Routes step-by-step directions from an address/point to a pickup hub.
@maps_api.get("/places")
def search_places():
    """Address lookup: saved locations match instantly; Google suggestions are optional and cached.

    ?q= is the search text. Pass remote=1 to also ask Google (signed-in users only, so the public
    page cannot spend the server key). Saved matches never wait on the network.
    """
    query = (request.args.get("q") or "").strip()
    if not 2 <= len(query) <= 200:
        return {"results": []}
    term = "%" + query.lower().replace("%", "").replace("_", "") + "%"
    saved = [
        {"label": row["name"], "detail": row["address"], "lat": float(row["latitude"]), "lng": float(row["longitude"]),
         "source": "company" if row["type"] == "COMPANY" else "hub"}
        for row in rows("""
            SELECT name, address, type, latitude, longitude FROM pickup_locations
             WHERE is_active AND (LOWER(name) LIKE :term OR LOWER(address) LIKE :term)
             ORDER BY type = 'COMPANY' DESC, name LIMIT 6
        """, term=term)
    ]
    company = rows("""SELECT name, address, latitude, longitude FROM company
                       WHERE latitude IS NOT NULL AND (LOWER(name) LIKE :term OR LOWER(address) LIKE :term)""",
                   term=term).first()
    if company:
        saved.insert(0, {"label": company["name"], "detail": company["address"], "lat": float(company["latitude"]),
                         "lng": float(company["longitude"]), "source": "company"})
    # The company record and a company-campus location often describe the same place.
    unique = {}
    for item in saved:
        unique.setdefault((item["label"].lower(), round(item["lat"], 4), round(item["lng"], 4)), item)
    saved = list(unique.values())
    results, remote = saved, "skipped"
    if request.args.get("remote") == "1" and getattr(g, "user", None) is not None and len(query) >= 4:
        try:
            matches = google_maps.search_places(query)
            remote = "ok"
        except HTTPException:
            matches, remote = [], "unavailable"
        known = {(round(item["lat"], 4), round(item["lng"], 4)) for item in saved}
        results = saved + [item for item in matches if (round(item["lat"], 4), round(item["lng"], 4)) not in known]
    db.session.remove()
    return {"results": results[:10], "remote": remote}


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


# Fetch nearby parking, transit, cafes, or restaurants around a pickup hub.
@maps_api.get("/hubs/<int:hub_id>/nearby")
def nearby(hub_id):
    category = request.args.get("category", "parking")
    if category not in google_maps.PLACE_TYPES:
        raise BadRequest("category must be parking, transit, cafe or restaurant.")
    position = hub_position(hub_id)
    db.session.remove()
    return {"places": google_maps.nearby_places(position, category)}


# Return the live pickup ETA of a shuttle route for a requested pickup hub.
@maps_api.get("/routes/<int:route_id>/eta")
def shuttle_eta(route_id):
    hub_id = request.args.get("hubId", type=int)
    if "hubId" in request.args and (hub_id is None or hub_id < 1):
        raise BadRequest("hubId must be a positive integer.")
    result = shuttle_tracking.get_pickup_eta(route_id, hub_id, datetime.now(timezone.utc))
    return result, 200, {"Cache-Control": "no-store"}


# Compute scheduled and waypoint-optimized road polylines for a multi-stop shuttle route.
# Compute scheduled and waypoint-optimized road polylines for a multi-stop shuttle route.
# A route's road geometry only changes when its stops change; reuse it for hours.
ROUTE_PATH_CACHE_SECONDS = 6 * 3600


@maps_api.get("/routes/<int:route_id>/path")
def route_path(route_id):
    """Driving path through a route's stops in scheduled order, as an encoded polyline.

    Returns {"path": null} when the provider is unavailable; the map then falls back to
    straight dashed segments between stops.
    """
    records = route_rows("""
        SELECT h.latitude AS hub_lat, h.longitude AS hub_lng, t.id, t.latitude, t.longitude
        FROM shuttle_routes r JOIN pickup_locations h ON h.id = r.pickup_location_id
        LEFT JOIN mapped_stops t ON t.shuttle_route_id = r.id
        WHERE r.id = :id AND r.is_active ORDER BY t.stop_order
    """, id=route_id).all()
    if not records:
        raise NotFound("Shuttle route not found.")
    db.session.remove()
    points = [{"lat": float(records[0]["hub_lat"]), "lng": float(records[0]["hub_lng"])}]
    points += [point(row) for row in records if row["id"] is not None]
    if not 2 <= len(points) <= 27:
        return {"path": None}, 200, {"Cache-Control": "max-age=300"}
    try:
        routes = google_maps.compute_routes(points[0], points[-1], intermediate=points[1:-1], timeout=6,
                                            cache_seconds=ROUTE_PATH_CACHE_SECONDS)
    except HTTPException:
        return {"path": None}, 200, {"Cache-Control": "no-store"}
    encoded = (routes[0].get("polyline") or {}).get("encodedPolyline") if routes else None
    return {"path": encoded}, 200, {"Cache-Control": "max-age=3600" if encoded else "no-store"}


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
