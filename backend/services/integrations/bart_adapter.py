from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import os
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode

from flask import g, has_request_context

from backend.services.commute_planner.transfer_validator import PACIFIC
from backend.services.geo import distance_km


@dataclass(frozen=True)
class BartStation:
    code: str
    name: str
    lat: float
    lng: float
    lines: tuple[str, ...]


# Representative Bay Area BART station catalog for candidate discovery & offline fallback.
BART_STATIONS = (
    BartStation("ANTC", "Antioch", 37.995388, -121.780420, ("YELLOW",)),
    BartStation("PCTR", "Pittsburg Center", 38.016941, -121.889457, ("YELLOW",)),
    BartStation("PITT", "Pittsburg / Bay Point", 38.018914, -121.945154, ("YELLOW",)),
    BartStation("NCON", "North Concord / Martinez", 38.003193, -122.024653, ("YELLOW",)),
    BartStation("CONC", "Concord", 37.973737, -122.029095, ("YELLOW",)),
    BartStation("PHIL", "Pleasant Hill / Contra Costa Centre", 37.928468, -122.056012, ("YELLOW",)),
    BartStation("WCRK", "Walnut Creek", 37.905522, -122.067527, ("YELLOW",)),
    BartStation("LFAY", "Lafayette", 37.893176, -122.124630, ("YELLOW",)),
    BartStation("ORIN", "Orinda", 37.878361, -122.183791, ("YELLOW",)),
    BartStation("ROCK", "Rockridge", 37.844702, -122.251371, ("YELLOW",)),
    BartStation("MCAR", "MacArthur", 37.829065, -122.267040, ("YELLOW", "ORANGE", "RED")),
    BartStation("19TH", "19th St / Oakland", 37.808350, -122.268602, ("YELLOW", "ORANGE", "RED")),
    BartStation("12TH", "12th St / Oakland City Center", 37.803768, -122.271450, ("YELLOW", "ORANGE", "RED")),
    BartStation("WOAK", "West Oakland", 37.804872, -122.295140, ("YELLOW", "RED", "BLUE", "GREEN")),
    BartStation("EMBR", "Embarcadero", 37.792874, -122.397020, ("YELLOW", "RED", "BLUE", "GREEN")),
    BartStation("MONT", "Montgomery St", 37.789405, -122.401066, ("YELLOW", "RED", "BLUE", "GREEN")),
    BartStation("POWL", "Powell St", 37.784471, -122.407974, ("YELLOW", "RED", "BLUE", "GREEN")),
    BartStation("CIVC", "Civic Center / UN Plaza", 37.779732, -122.414123, ("YELLOW", "RED", "BLUE", "GREEN")),
    BartStation("DALY", "Daly City", 37.706121, -122.469081, ("YELLOW", "RED", "BLUE", "GREEN")),
    BartStation("MLBR", "Millbrae", 37.600271, -122.386702, ("YELLOW", "RED")),
    BartStation("RICH", "Richmond", 37.936853, -122.353099, ("ORANGE", "RED")),
    BartStation("DBRK", "Downtown Berkeley", 37.870104, -122.268133, ("ORANGE", "RED")),
    BartStation("LAKE", "Lake Merritt", 37.797027, -122.265180, ("ORANGE", "BLUE", "GREEN")),
    BartStation("COLS", "Coliseum", 37.753661, -122.196869, ("ORANGE", "BLUE", "GREEN")),
    BartStation("DUBL", "Dublin / Pleasanton", 37.701687, -121.899179, ("BLUE",)),
    BartStation("HAYW", "Hayward", 37.669723, -122.087018, ("ORANGE", "GREEN")),
    BartStation("UCTY", "Union City", 37.590630, -122.017388, ("ORANGE", "GREEN")),
    BartStation("FRMT", "Fremont", 37.557465, -121.976608, ("ORANGE", "GREEN")),
    BartStation("WARM", "Warm Springs / South Fremont", 37.502171, -121.939313, ("ORANGE", "GREEN")),
    BartStation("MLPT", "Milpitas", 37.410277, -121.891081, ("ORANGE", "GREEN")),
    BartStation("BERY", "Berryessa / North San José", 37.368473, -121.874681, ("ORANGE", "GREEN")),
)


STATION_NAMES = {station.code: station.name for station in BART_STATIONS}


def nearest_stations(coords, *, max_distance_km=25.0, limit=3):
    """Return closest BART stations sorted by straight-line distance from coords."""
    ranked = []
    for station in BART_STATIONS:
        dist = distance_km(coords, {"lat": station.lat, "lng": station.lng})
        if dist <= max_distance_km:
            ranked.append((dist, station))
    ranked.sort(key=lambda pair: pair[0])
    return ranked[:limit]


# Fetch scheduled BART trip options from the BART JSON schedule API for a station pair.
def _query_bart_schedule_api(orig_code, dest_code, api_key, target, time_mode):
    if has_request_context() and g.get("bart_unavailable"):
        return None
    params = urlencode({
        "cmd": "arrive" if time_mode == "arrive_by" else "depart",
        "orig": orig_code, "dest": dest_code, "key": api_key, "json": "y",
        "date": target.strftime("%m/%d/%Y"), "time": target.strftime("%I:%M %p"),
    })
    conn = HTTPSConnection("api.bart.gov", timeout=6)
    try:
        conn.request("GET", f"/api/sched.aspx?{params}")
        resp = conn.getresponse()
        if resp.status != 200:
            if has_request_context() and (resp.status >= 500 or resp.status in (401, 403, 429)):
                g.bart_unavailable = True
            return None
        root = json.loads(resp.read())["root"]
        if root.get("error") or (root.get("message") or {}).get("error"):
            return None
        request = root["schedule"]["request"]
        if not isinstance(request, dict):
            return None
        trips = request.get("trip", [])
        if isinstance(trips, dict):
            return [trips]
        return trips if isinstance(trips, list) else None
    except (OSError, HTTPException):
        if has_request_context():
            g.bart_unavailable = True
        return None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    finally:
        conn.close()


# Parse BART API date/time fields into a naive local datetime.
def _bart_datetime(record, end):
    return datetime.strptime(record[f"@{end}TimeDate"] + " " + record[f"@{end}TimeMin"], "%m/%d/%Y %I:%M %p")


# Validate and normalize a BART schedule trip record into departure, arrival, and leg instructions.
def _read_trip(trip, origin, destination):
    if trip.get("@origin") != origin or trip.get("@destination") != destination:
        raise ValueError("Different station pair")
    departure, arrival = _bart_datetime(trip, "orig"), _bart_datetime(trip, "dest")
    if arrival <= departure:
        raise ValueError("Invalid BART times")
    legs = trip.get("leg") or []
    if isinstance(legs, dict):
        legs = [legs]
    instructions = []
    previous_time, previous_stop = departure, origin
    for leg in legs:
        start, end = _bart_datetime(leg, "orig"), _bart_datetime(leg, "dest")
        if leg["@origin"] != previous_stop or not previous_time <= start < end <= arrival:
            raise ValueError("Disconnected BART transfer")
        instructions.append(
            f"Board at {STATION_NAMES.get(previous_stop, previous_stop)} ({previous_stop}) at {start:%H:%M} "
            f"toward {leg.get('@trainHeadStation') or leg['@destination']}. "
            f"Get off at {STATION_NAMES.get(leg['@destination'], leg['@destination'])} ({leg['@destination']}) at {end:%H:%M}."
        )
        previous_time, previous_stop = end, leg["@destination"]
    if legs and (previous_stop != destination or previous_time != arrival or _bart_datetime(legs[0], "orig") != departure):
        raise ValueError("Incomplete BART trip")
    return departure, arrival, instructions


def get_bart_trip(origin_station, dest_station, *, target_time, time_mode="arrive_by", service_date=None):
    """Select an agency-timetabled trip or explicitly estimate when the provider is unavailable."""
    target = datetime.combine(service_date or datetime.now(PACIFIC).date(), target_time)
    api_key = os.getenv("BART_API_KEY", "").strip()
    direct_km = distance_km(
        {"lat": origin_station.lat, "lng": origin_station.lng},
        {"lat": dest_station.lat, "lng": dest_station.lng},
    )
    trips = _query_bart_schedule_api(origin_station.code, dest_station.code, api_key, target, time_mode) if api_key else None
    candidates = []
    if trips is not None:
        for trip in trips:
            try:
                candidates.append(_read_trip(trip, origin_station.code, dest_station.code))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
        if not trips:
            return None
    if candidates:
        if time_mode == "arrive_by":
            chosen = max((trip for trip in candidates if trip[1] <= target), key=lambda trip: trip[1], default=None)
        else:
            chosen = min((trip for trip in candidates if trip[0] >= target), key=lambda trip: trip[0], default=None)
        if chosen is None:
            return None
        dep_dt, arr_dt, instructions = chosen
        scheduled = True
    else:
        transfer_penalty = 0 if set(origin_station.lines).intersection(dest_station.lines) else 8
        duration = timedelta(minutes=max(4, round(direct_km * 1.15 / 52 * 60) + transfer_penalty))
        dep_dt = target - duration if time_mode == "arrive_by" else target
        arr_dt = dep_dt + duration
        scheduled, instructions = False, []
    return {
        "originStation": origin_station, "destinationStation": dest_station,
        "departureTime": dep_dt.time(), "arrivalTime": arr_dt.time(),
        "departureDate": dep_dt.date().isoformat(), "arrivalDate": arr_dt.date().isoformat(),
        "durationMinutes": int((arr_dt - dep_dt).total_seconds() // 60),
        "distanceMeters": round(direct_km * (1000 if scheduled else 1150)),
        "isScheduled": scheduled, "instructions": instructions, "transferCount": max(0, len(instructions) - 1),
        "source": "bart_api" if scheduled else "bart_estimated",
        "warning": None if scheduled else "BART timetable unavailable. Train and transfer times are estimates.",
    }
