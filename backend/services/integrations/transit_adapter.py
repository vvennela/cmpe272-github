from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from math import ceil, isfinite
from typing import Optional

from flask import g, has_request_context
from werkzeug.exceptions import GatewayTimeout, HTTPException, ServiceUnavailable

from backend.services import google_maps
from backend.services.commute_planner.transfer_validator import PACIFIC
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
    departure_time: Optional[datetime] = None
    arrival_time: Optional[datetime] = None
    line_name: Optional[str] = None
    is_scheduled: bool = False
    source: str = "google_routes"
    warning: Optional[str] = None
    internal_transfers: int = 0


# Parse a Google Routes duration string into rounded-up whole minutes (>= 1).
def _parse_duration_minutes(duration_str):
    if not isinstance(duration_str, str) or not duration_str.endswith("s"):
        return None
    try:
        seconds = float(duration_str[:-1])
    except ValueError:
        return None
    if not isfinite(seconds) or seconds < 0:
        return None
    return max(1, ceil(seconds / 60))


def estimate_segment(mode, origin, destination, origin_name, destination_name):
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


# Parse a timezone-aware ISO-8601 transit timestamp and normalize to UTC.
def _stop_time(value):
    if not isinstance(value, str):
        return None
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return instant.astimezone(timezone.utc) if instant.tzinfo else None


# Extract bounded walking or access leg duration from a step's staticDuration string.
def _walk_duration(step):
    value = step.get("staticDuration")
    if not isinstance(value, str) or not value.endswith("s"):
        return None
    try:
        seconds = float(value[:-1])
    except ValueError:
        return None
    if not isfinite(seconds) or not 0 <= seconds < 86400:
        return None
    return timedelta(seconds=seconds)


def _transit_bounds(steps):
    """Anchor both door-to-door times to actual stop times, including access/egress walks."""
    start = end = None
    walking = timedelta()
    for step in steps:
        if step.get("travelMode") != "TRANSIT" and not step.get("transitDetails"):
            duration = _walk_duration(step)
            if duration is None:
                return None
            walking += duration
            continue
        stops = (step.get("transitDetails") or {}).get("stopDetails") or {}
        departs = _stop_time(stops.get("departureTime"))
        arrives = _stop_time(stops.get("arrivalTime"))
        if departs is None or arrives is None:
            return None
        if arrives < departs or (end is not None and end + walking > departs):
            raise ValueError("Inconsistent provider transit connections.")
        if start is None:
            start = departs - walking
        end = arrives
        walking = timedelta()
    return (start, end + walking) if end is not None else None


# Format a transit stop name paired with its localized Pacific departure/arrival clock.
def _stop_label(stop, instant):
    name = (stop or {}).get("name")
    at = _stop_time(instant)
    if at:
        return f"{name or 'stop'} at {at.astimezone(PACIFIC):%H:%M}"
    return name


def route_segment(mode, origin, destination, *, origin_name="Origin", destination_name="Destination",
                  allow_estimate=True, arrive_by=None):
    """Fetch a single normalized leg from Google Routes API, with optional distance fallback."""
    google_mode = "TRANSIT" if mode == "BUS" else mode
    try:
        if has_request_context() and g.get("routes_unavailable"):
            raise ServiceUnavailable(g.routes_unavailable)
        options = {}
        if google_mode == "TRANSIT":
            if arrive_by is not None:
                options["arrival_time"] = arrive_by
            if mode == "BUS":
                options["transit_modes"] = ("BUS",)
        routes = google_maps.compute_routes(origin, destination, google_mode, steps=True, **options)
    except (HTTPException, OSError) as exc:
        if has_request_context() and isinstance(exc, (OSError, ServiceUnavailable, GatewayTimeout)):
            g.routes_unavailable = getattr(exc, "description", None) or "Routing provider unavailable."
        if not allow_estimate:
            raise
        seg = estimate_segment(mode, origin, destination, origin_name, destination_name)
        desc = getattr(exc, "description", None) or "Routing provider unavailable."
        seg.warning = f"{desc} Using distance-based estimate."
        return seg

    if not routes:
        return None

    route = routes[0]
    duration_min = _parse_duration_minutes(route.get("duration"))
    distance_m = int(route.get("distanceMeters") or 0)
    polyline = (route.get("polyline") or {}).get("encodedPolyline")

    instructions = []
    line_names = []
    steps = [step for leg in route.get("legs") or [] for step in leg.get("steps") or []]
    for step in steps:
        transit = step.get("transitDetails")
        if transit:
            line = (transit.get("transitLine") or {}).get("nameShort") or (transit.get("transitLine") or {}).get("name")
            if line:
                line_names.append(line)
            stops = transit.get("stopDetails") or {}
            dep = _stop_label(stops.get("departureStop"), stops.get("departureTime"))
            arr = _stop_label(stops.get("arrivalStop"), stops.get("arrivalTime"))
            instructions.append(
                f"Take {line or 'transit'}{f' from {dep}' if dep else ''}{f' to {arr}' if arr else ''}."
            )
        elif (step.get("navigationInstruction") or {}).get("instructions"):
            instructions.append(step["navigationInstruction"]["instructions"])

    bounds = None
    transit_steps = [s for s in steps if s.get("travelMode") == "TRANSIT" or s.get("transitDetails")]
    warning = None
    if google_mode == "TRANSIT":
        if not transit_steps:
            return None  # Google can return an entirely pedestrian route for a transit request.
        try:
            bounds = _transit_bounds(steps)
        except ValueError:
            return None
        if bounds is None:
            warning = "Google Routes supplied a travel duration without a complete transit schedule. Times are estimated."
        else:
            duration_min = max(1, ceil((bounds[1] - bounds[0]).total_seconds() / 60))

    if duration_min is None:
        if not allow_estimate:
            return None
        segment = estimate_segment(mode, origin, destination, origin_name, destination_name)
        segment.warning = "Google Routes returned no travel duration. Using a distance-based estimate."
        return segment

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
        departure_time=bounds[0] if bounds else None,
        arrival_time=bounds[1] if bounds else None,
        is_scheduled=bounds is not None,
        source="google_transit_schedule" if bounds else "google_routes",
        warning=warning,
        internal_transfers=max(0, len(transit_steps) - 1),
    )


def geocode(address):
    """Normalize Google Places geocoding response into {lat, lng, formattedAddress} or None."""
    try:
        return google_maps.geocode_address(address)
    except (HTTPException, ValueError):
        return None
