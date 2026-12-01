import json
from http.client import HTTPException, HTTPSConnection

from flask import current_app
from werkzeug.exceptions import BadGateway, GatewayTimeout, ServiceUnavailable
from werkzeug.exceptions import HTTPException as UpstreamError

from backend.services.geo import parse_lat_lng


ROUTE_FIELDS = "routes.duration,routes.distanceMeters,routes.polyline,routes.viewport,routes.warnings"
PLACE_TYPES = {
    "parking": ["parking", "park_and_ride"],
    "transit": ["transit_station", "bus_stop", "train_station", "subway_station", "light_rail_station"],
    "cafe": ["cafe"],
    "restaurant": ["restaurant"],
}


def google_post(host, path, body, fields, result_key):
    """Send a field-masked POST request to Google Maps Platform and normalize error status codes."""
    fixture = current_app.config.get("MAPS_REQUEST_FIXTURE")
    if fixture is not None:
        return fixture(path, body)
    key = current_app.config["GOOGLE_MAPS_API_KEY"]
    if not key:
        raise ServiceUnavailable("Google Maps is not configured.")
    connection = HTTPSConnection(host, timeout=8)
    try:
        connection.request("POST", path, body=json.dumps(body), headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": key,
            "X-Goog-FieldMask": fields,
        })
        response = connection.getresponse()
        if response.status in (401, 403, 429):
            reason = None
            try:
                payload = json.loads(response.read())
                err = payload.get("error") if isinstance(payload, dict) else None
                if isinstance(err, dict):
                    reason = err.get("message") or err.get("status")
            except (ValueError, TypeError, AttributeError):
                reason = None
            current_app.logger.warning(
                "Google Maps %s on %s%s",
                response.status,
                path,
                f": {reason}" if reason else "",
            )
            raise ServiceUnavailable("Google Maps access or quota is unavailable.")
        if response.status >= 500:
            raise ServiceUnavailable("Google Maps is temporarily unavailable.")
        if response.status != 200:
            raise BadGateway("Google Maps could not complete the request.")
        data = json.loads(response.read())
    except TimeoutError:
        raise GatewayTimeout("Google Maps timed out.") from None
    except (OSError, HTTPException):
        raise ServiceUnavailable("Google Maps connection is unavailable.") from None
    except ValueError:
        raise BadGateway("Invalid or unavailable Google Maps response.") from None
    finally:
        connection.close()

    # Google omits empty repeated fields when no route or place matches.
    items = data.get(result_key, []) if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise BadGateway("Invalid Google Maps response.")
    return items


# Format an address string or {lat, lng} dict into a Google Routes waypoint object.
def waypoint(position):
    if isinstance(position, str):
        return {"address": position}
    return {"location": {"latLng": {"latitude": position["lat"], "longitude": position["lng"]}}}


# Call the Google Routes computeRoutes API for walking, cycling, transit, or driving.
def compute_routes(origin, destination, mode="DRIVE", *, intermediate=(), optimize=False,
                   alternatives=False, steps=False, arrival_time=None, transit_modes=(), departure_time=None,
                   leg_durations=False):
    body = {"origin": waypoint(origin), "destination": waypoint(destination), "travelMode": mode}
    fields = ROUTE_FIELDS
    if mode == "DRIVE":
        body["routingPreference"] = "TRAFFIC_AWARE"
    if mode == "TRANSIT":
        if departure_time is not None:
            body["departureTime"] = departure_time.isoformat()
        if arrival_time is not None:
            body["arrivalTime"] = arrival_time.isoformat()
        if transit_modes:
            body["transitPreferences"] = {"allowedTravelModes": list(transit_modes)}
    if intermediate:
        body["intermediates"] = [waypoint(stop) for stop in intermediate]
    if alternatives:
        body["computeAlternativeRoutes"] = True
    if optimize:
        body["optimizeWaypointOrder"] = True
        fields += ",routes.optimizedIntermediateWaypointIndex"
    if leg_durations:
        fields = "routes.legs.duration"
    if steps:
        body.update(languageCode="en-US", units="METRIC")
        fields += ",routes.legs.steps.navigationInstruction,routes.legs.steps.transitDetails,routes.legs.steps.travelMode,routes.legs.steps.staticDuration"
    return google_post("routes.googleapis.com", "/directions/v2:computeRoutes", body, fields, "routes")


# Resolve a street address via Google Places Text Search into coordinates and formatted address.
def geocode_address(address):
    if not isinstance(address, str) or not address.strip():
        raise ValueError("Address must be a non-empty string.")
    address = address.strip()
    body = {"textQuery": address, "maxResultCount": 1}
    fields = "places.location,places.formattedAddress"
    places = google_post("places.googleapis.com", "/v1/places:searchText", body, fields, "places")
    if not places:
        return None
    location = places[0].get("location")
    if not isinstance(location, dict):
        return None
    latitude, longitude = location.get("latitude"), location.get("longitude")
    if type(latitude) not in (int, float) or type(longitude) not in (int, float):
        return None
    if latitude is None or longitude is None:
        raise ValueError("Latitude and longitude are required.")

    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        return None
    return {
        "lat": latitude,
        "lng": longitude,
        "formattedAddress": places[0].get("formattedAddress") or address,
    }


def resolve_coordinates(address, lat_raw, lng_raw):
    """Prefer supplied coordinates; otherwise geocode when a server key is configured.

    Returns (lat, lng), or (None, None) when no location could be determined.
    Raises ValueError for malformed or out-of-range coordinates.
    """
    lat, lng = parse_lat_lng(lat_raw, lng_raw, required=False)
    if lat is not None:
        return lat, lng
    if not current_app.config.get("GOOGLE_MAPS_API_KEY"):
        return None, None
    try:
        geo = geocode_address(address)
    except (UpstreamError, ValueError):
        geo = None
    return (geo["lat"], geo["lng"]) if geo else (None, None)


# Query Google Places Nearby Search for parking, transit, cafes, or restaurants within 1 km.
def nearby_places(center, category):
    body = {
        "includedTypes": PLACE_TYPES[category],
        "maxResultCount": 8,
        "rankPreference": "DISTANCE",
        "locationRestriction": {"circle": {
            "center": {"latitude": center["lat"], "longitude": center["lng"]}, "radius": 1000,
        }},
    }
    fields = "places.id,places.displayName,places.location,places.formattedAddress,places.googleMapsUri,places.attributions,places.types"
    if category == "parking":
        fields += ",places.parkingOptions"
    return google_post("places.googleapis.com", "/v1/places:searchNearby", body, fields, "places")
