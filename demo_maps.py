"""Local presentation data for the same request shapes used by Google Maps."""

from werkzeug.exceptions import BadRequest

from backend.routes.demo import DEMO_RIDER_HOME
from backend.services.integrations.transit_adapter import estimate_segment

SAMPLE_ADDRESS = "600 W Evelyn Ave, Mountain View, CA"
SAMPLE_ORIGIN = {"lat": 37.3947, "lng": -122.0760}
SAMPLE_WARNING = "Class demo estimate. This sample is not for navigation."


def geocode(address):
    text = address.casefold().strip()
    if text.startswith("1 washington sq"):
        return {"lat": DEMO_RIDER_HOME[1], "lng": DEMO_RIDER_HOME[2]}
    if text.startswith("600 w evelyn ave"):
        return SAMPLE_ORIGIN
    if text.startswith("121 w evelyn ave") or text == "sunnyvale transit center":
        return {"lat": 37.3781, "lng": -122.0307}
    if text.startswith("1620 berryessa rd") or text.startswith("berryessa /"):
        return {"lat": 37.3684, "lng": -121.8746}
    return None


def point(waypoint):
    if "address" in waypoint:
        position = geocode(waypoint["address"])
        if position is None:
            raise BadRequest(f"Use the demo starting address: {SAMPLE_ADDRESS}.")
        return position
    coords = waypoint["location"]["latLng"]
    return {"lat": coords["latitude"], "lng": coords["longitude"]}


def place_location(position):
    return {"latitude": position["lat"], "longitude": position["lng"]}


def routes(body):
    mode = body.get("travelMode", "DRIVE")
    waypoints = body.get("intermediates", [])
    points = [point(body["origin"]), *(point(wp) for wp in waypoints), point(body["destination"])]
    segments = [estimate_segment(mode, a, b, "starting point", "next stop") for a, b in zip(points, points[1:])]
    legs = [{
        "duration": f"{segment.duration_minutes * 60}s",
        "steps": [{"navigationInstruction": {"instructions": "Follow the sample connection shown on the network diagram."}}],
    } for segment in segments]
    route = {
        "duration": f"{sum(segment.duration_minutes for segment in segments) * 60}s",
        "distanceMeters": sum(segment.distance_meters for segment in segments),
        "legs": legs,
        "warnings": [SAMPLE_WARNING],
        "demoPath": points,
    }
    if body.get("optimizeWaypointOrder"):
        route["optimizedIntermediateWaypointIndex"] = list(range(len(waypoints)))
    return [route]


def nearby(body):
    category = body["includedTypes"][0]
    label, kind = {
        "parking": ("Sample Park & Ride", "park_and_ride"),
        "transit_station": ("Sample transit stop", "bus_stop"),
        "cafe": ("Sample Station Café", "cafe"),
        "restaurant": ("Sample Campus Kitchen", "restaurant"),
    }[category]
    center = body["locationRestriction"]["circle"]["center"]
    place = {
        "id": kind, "displayName": {"text": label},
        "location": {"latitude": center["latitude"] + 0.002, "longitude": center["longitude"]},
        "types": [kind], "demo": True,
    }
    if category == "parking":
        place["parkingOptions"] = {"freeParkingLot": True}
    return [place]


def sample_maps_request(path, body):
    if path == "/v1/places:searchText":
        address = body["textQuery"]
        position = geocode(address)
        return [{"formattedAddress": address, "location": place_location(position)}] if position else []
    if path == "/v1/places:searchNearby":
        return nearby(body)
    if path == "/directions/v2:computeRoutes":
        return routes(body)
    raise ValueError(f"Unknown demo Maps request: {path}")
