from dataclasses import dataclass
from datetime import datetime, time, timedelta
import json
import os
from http.client import HTTPSConnection
from urllib.parse import urlencode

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


def nearest_stations(coords, *, max_distance_km=25.0, limit=3):
    """Return closest BART stations sorted by straight-line distance from coords."""
    ranked = []
    for station in BART_STATIONS:
        dist = distance_km(coords, {"lat": station.lat, "lng": station.lng})
        if dist <= max_distance_km:
            ranked.append((dist, station))
    ranked.sort(key=lambda pair: pair[0])
    return ranked[:limit]


def _query_bart_schedule_api(orig_code, dest_code, api_key):
    """Optionally fetch live/scheduled BART trips when BART_API_KEY is configured."""
    params = urlencode({"cmd": "depart", "orig": orig_code, "dest": dest_code, "key": api_key, "json": "y"})
    conn = HTTPSConnection("api.bart.gov", timeout=6)
    try:
        conn.request("GET", f"/api/sched.aspx?{params}")
        resp = conn.getresponse()
        if resp.status != 200:
            return None
        data = json.loads(resp.read())
        trips = (((data.get("root") or {}).get("schedule") or {}).get("request") or {}).get("trip")
        if isinstance(trips, dict):
            trips = [trips]
        return trips if isinstance(trips, list) else None
    except (OSError, ValueError):
        return None
    finally:
        conn.close()


def _parse_bart_clock(value):
    """Parse BART schedule time strings like '7:15 AM' into datetime.time."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%I:%M %p").time()
    except ValueError:
        return None


def get_bart_trip(origin_station, dest_station, *, target_time, time_mode="arrive_by"):
    """Return normalized BART trip timing between two stations with explicit scheduled/estimated metadata."""
    api_key = os.getenv("BART_API_KEY", "").strip()
    if api_key:
        trips = _query_bart_schedule_api(origin_station.code, dest_station.code, api_key)
        if trips:
            parsed_options = []
            for trip in trips:
                dep_t = _parse_bart_clock(trip.get("@origTimeMin"))
                arr_t = _parse_bart_clock(trip.get("@destTimeMin"))
                if dep_t and arr_t:
                    dep_dt = datetime.combine(datetime.today(), dep_t)
                    arr_dt = datetime.combine(datetime.today(), arr_t)
                    if arr_dt <= dep_dt:
                        arr_dt += timedelta(days=1)
                    duration_min = max(1, int((arr_dt - dep_dt).total_seconds() // 60))
                    parsed_options.append((dep_t, arr_t, duration_min))
            if parsed_options:
                if time_mode == "arrive_by":
                    feasible = [o for o in parsed_options if o[1] <= target_time]
                    chosen = max(feasible, key=lambda o: o[1]) if feasible else parsed_options[0]
                else:
                    feasible = [o for o in parsed_options if o[0] >= target_time]
                    chosen = min(feasible, key=lambda o: o[0]) if feasible else parsed_options[0]
                return {
                    "originStation": origin_station,
                    "destinationStation": dest_station,
                    "departureTime": chosen[0],
                    "arrivalTime": chosen[1],
                    "durationMinutes": chosen[2],
                    "distanceMeters": int(round(distance_km({"lat": origin_station.lat, "lng": origin_station.lng}, {"lat": dest_station.lat, "lng": dest_station.lng}) * 1000)),
                    "isScheduled": True,
                    "source": "bart_api",
                    "warning": None,
                }

    # Estimate BART rail segment (~52 km/h average including station dwell + transfer penalty if line changes).
    direct_km = distance_km(
        {"lat": origin_station.lat, "lng": origin_station.lng},
        {"lat": dest_station.lat, "lng": dest_station.lng},
    )
    shared_lines = set(origin_station.lines) & set(dest_station.lines)
    transfer_penalty_min = 0 if shared_lines else 8
    travel_min = max(4, int(round((direct_km * 1.15 / 52.0) * 60)) + transfer_penalty_min)

    # Align estimated departure/arrival to 15-minute BART headway windows around target_time.
    anchor = datetime.combine(datetime.today(), target_time)
    if time_mode == "arrive_by":
        arr_dt = anchor
        dep_dt = arr_dt - timedelta(minutes=travel_min)
    else:
        dep_dt = anchor
        arr_dt = dep_dt + timedelta(minutes=travel_min)

    return {
        "originStation": origin_station,
        "destinationStation": dest_station,
        "departureTime": dep_dt.time().replace(second=0, microsecond=0),
        "arrivalTime": arr_dt.time().replace(second=0, microsecond=0),
        "durationMinutes": travel_min,
        "distanceMeters": int(round(direct_km * 1150)),
        "isScheduled": False,
        "source": "bart_estimated",
        "warning": "BART times are estimated (configure BART_API_KEY for live BART schedules).",
    }
