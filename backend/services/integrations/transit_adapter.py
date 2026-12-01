from dataclasses import dataclass, field
from typing import Optional

from werkzeug.exceptions import HTTPException

from backend.services import google_maps
from backend.services.geo import distance_km


@dataclass
class NormalizedSegment:
    """Provider-agnostic representation of a routed travel segment."""

    mode: str
    origin_name: str
    destination_name: str
    origin_coords: dict
    destination_coords: dict
    duration_minutes: int
    distance_meters: int
    instructions: list[str] = field(default_factory=list)
    polyline: Optional[str] = None
    departure_time: Optional[str] = None
    arrival_time: Optional[str] = None
    line_name: Optional[str] = None
    is_scheduled: bool = False
    source: str = "google_routes"
    warning: Optional[str] = None


def _parse_duration_minutes(duration_str):
    if not isinstance(duration_str, str) or not duration_str.endswith("s"):
        return None
    try:
        seconds = float(duration_str[:-1])
        return max(1, int(round(seconds / 60)))
    except ValueError:
        return None


def _estimate_segment(mode, origin, destination, origin_name, destination_name):
    """Fallback straight-line estimate when external routing API is unavailable."""
    km = distance_km(origin, destination)
    # Conservative urban speeds: walk 4.5 km/h, bus/transit 22 km/h, drive 40 km/h.
    speeds_kmh = {"WALK": 4.5, "BICYCLE": 14.0, "BUS": 20.0, "TRANSIT": 24.0, "DRIVE": 38.0}
    speed = speeds_kmh.get(mode, 4.5)
    # Apply 1.25 road/sidewalk detour multiplier over straight-line distance.
    routed_km = km * 1.25
    minutes = max(1, int(round((routed_km / speed) * 60)))
    return NormalizedSegment(
        mode=mode,
        origin_name=origin_name,
        destination_name=destination_name,
        origin_coords=origin,
        destination_coords=destination,
        duration_minutes=minutes,
        distance_meters=int(round(routed_km * 1000)),
        instructions=[f"Estimated {mode.lower()} connection from {origin_name} to {destination_name}."],
        is_scheduled=False,
        source="distance_estimate",
        warning="Estimated travel time (live transit/routing provider unavailable).",
    )


def route_segment(mode, origin, destination, *, origin_name="Origin", destination_name="Destination", allow_estimate=True):
    """Fetch a single normalized leg from Google Routes API, with optional distance fallback."""
    google_mode = "TRANSIT" if mode == "BUS" else mode
    try:
        routes = google_maps.compute_routes(origin, destination, google_mode, steps=True)
    except (HTTPException, OSError) as exc:
        if not allow_estimate:
            raise
        seg = _estimate_segment(mode, origin, destination, origin_name, destination_name)
        desc = getattr(exc, "description", None) or "Routing provider unavailable."
        seg.warning = f"{desc} Using distance-based estimate."
        return seg

    if not routes:
        return None

    route = routes[0]
    duration_min = _parse_duration_minutes(route.get("duration")) or 1
    distance_m = int(route.get("distanceMeters") or 0)
    polyline = (route.get("polyline") or {}).get("encodedPolyline")

    instructions = []
    line_names = []
    for leg in route.get("legs") or []:
        for step in leg.get("steps") or []:
            transit = step.get("transitDetails")
            if transit:
                line = (transit.get("transitLine") or {}).get("nameShort") or (transit.get("transitLine") or {}).get("name")
                if line:
                    line_names.append(line)
                dep = ((transit.get("stopDetails") or {}).get("departureStop") or {}).get("name")
                arr = ((transit.get("stopDetails") or {}).get("arrivalStop") or {}).get("name")
                instructions.append(
                    f"Take {line or 'transit'}{f' from {dep}' if dep else ''}{f' to {arr}' if arr else ''}."
                )
            elif (step.get("navigationInstruction") or {}).get("instructions"):
                instructions.append(step["navigationInstruction"]["instructions"])

    return NormalizedSegment(
        mode=mode,
        origin_name=origin_name,
        destination_name=destination_name,
        origin_coords=origin,
        destination_coords=destination,
        duration_minutes=duration_min,
        distance_meters=distance_m,
        instructions=instructions,
        polyline=polyline,
        line_name=", ".join(dict.fromkeys(line_names)) if line_names else None,
        is_scheduled=False,
        source="google_routes",
    )


def geocode(address):
    """Normalize Google Places geocoding response into {lat, lng, formattedAddress} or None."""
    try:
        return google_maps.geocode_address(address)
    except (HTTPException, ValueError):
        return None
