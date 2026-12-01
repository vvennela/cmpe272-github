from datetime import date, time, timedelta

from backend.services.commute_planner.itinerary import (
    BartLeg,
    BusLeg,
    DriveLeg,
    Itinerary,
    ShuttleLeg,
    WalkLeg,
)
from backend.services.commute_planner.schedule_matcher import (
    find_boarding_options_for_hub,
    resolve_alighting_point,
)
from backend.services.commute_planner.transfer_validator import (
    MIN_TRANSFER_BUFFER_MINUTES,
    PACIFIC,
    matches_time_constraint,
    service_instant,
    validate_transfer,
)
from backend.services.geo import distance_km
from backend.services.integrations import bart_adapter, transit_adapter


MAX_WALK_LEG_KM = 2.5
MAX_WORK_LAST_MILE_KM = 2.5


# Format a timezone-aware datetime as a Pacific HH:MM clock string.
def _fmt_time(instant):
    return instant.astimezone(PACIFIC).strftime("%H:%M")


# Build Pacific display clocks and ISO timestamps for a leg's start and end instants.
def _leg_times(departure, arrival):
    return {
        "departure_time": _fmt_time(departure),
        "arrival_time": _fmt_time(arrival),
        "departure_at": departure.astimezone(PACIFIC).isoformat(),
        "arrival_at": arrival.astimezone(PACIFIC).isoformat(),
    }


# Yield feasible (boarding, shuttle+walk tail legs, office arrival) tuples for route at hub_id.
def _connections(route, hub_id, ctx, service_date):
    terminal = resolve_alighting_point(route, ctx.work_coords)
    if terminal is None:
        return
    # The service day is the day the shuttle starts its route. Clock times earlier
    # than the route origin belong to the next calendar day on overnight routes.
    # Resolve a route stop's local clock onto the departure service day or next day.
    def stop_instant(clock):
        day = service_date + timedelta(days=int(clock < route.departure_time))
        return service_instant(day, clock)

    for stop in find_boarding_options_for_hub(route, hub_id):
        boarding = dict(stop, departureTime=stop_instant(stop["departureTime"]))
        alighting = dict(terminal, arrivalTime=stop_instant(terminal["arrivalTime"]))
        if alighting["arrivalTime"] < boarding["departureTime"]:
            continue
        tail, work_arrival = _build_shuttle_and_last_mile(route, boarding, alighting, ctx)
        if tail:
            yield boarding, tail, work_arrival


# Route a first-mile access leg and validate transfer slack before the connecting departure.
def _first_mile(mode, origin, destination, destination_name, next_departure):
    deadline = next_departure - timedelta(minutes=MIN_TRANSFER_BUFFER_MINUTES)
    segment = transit_adapter.route_segment(
        mode, origin, destination, origin_name="Home", destination_name=destination_name,
        arrive_by=deadline if mode == "BUS" else None,
    )
    if segment is None:
        return None
    arrival = segment.arrival_time or deadline
    departure = segment.departure_time or arrival - timedelta(minutes=segment.duration_minutes)
    feasible, wait = validate_transfer(arrival, next_departure)
    if not feasible:
        return None
    return _leg_from_segment(segment, departure, arrival), wait, departure


# Convert a parsed BART departure or arrival event into a UTC service instant.
def _bart_instant(trip, event):
    day = trip[event + "Date"]
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return service_instant(day, trip[event + "Time"])


def _build_shuttle_and_last_mile(route, boarding, alighting, ctx):
    """Build the company shuttle leg and optional last-mile walk to the company office."""
    capacity = route.effective_capacity
    riders = len(route.employees)
    available_seats = max(0, capacity - riders)

    shuttle_duration = int((alighting["arrivalTime"] - boarding["departureTime"]).total_seconds() // 60)
    shuttle_dist_m = int(round(distance_km(boarding["coords"], alighting["coords"]) * 1000))
    stop_names = [boarding["name"]] + [s.name for s in route.stops if s.name != boarding["name"]]
    instructions = [
        f"Board {route.name or f'Route {route.id}'} (Shuttle {route.shuttle_id}) at {boarding['name']} at {_fmt_time(boarding['departureTime'])}.",
        f"Ride to {alighting['name']} (arrives {_fmt_time(alighting['arrivalTime'])}).",
    ]
    if len(stop_names) > 1:
        instructions.append(f"Route stops: {' -> '.join(stop_names)}.")

    shuttle_leg = ShuttleLeg(
        origin={"name": boarding["name"], "address": boarding["address"], **boarding["coords"]},
        destination={"name": alighting["name"], "address": alighting["address"], **alighting["coords"]},
        duration_minutes=shuttle_duration,
        distance_meters=shuttle_dist_m,
        **_leg_times(boarding["departureTime"], alighting["arrivalTime"]),
        instructions=instructions,
        is_scheduled=boarding["isScheduled"],
        line_name=route.name or f"Route {route.id}",
        shuttle_id=route.shuttle_id,
        route_id=route.id,
        available_seats=available_seats,
        source="shuttle_schedule" if boarding["isScheduled"] else "shuttle_estimate",
        warning="Shuttle currently at full assigned capacity." if available_seats == 0 else None,
    )

    last_mile_km = distance_km(alighting["coords"], ctx.work_coords)
    if last_mile_km <= 0.08:
        return [shuttle_leg], alighting["arrivalTime"]
    if last_mile_km > MAX_WORK_LAST_MILE_KM:
        return None, None

    walk_seg = transit_adapter.route_segment(
        "WALK",
        alighting["coords"],
        ctx.work_coords,
        origin_name=alighting["name"],
        destination_name=ctx.work_name,
    )
    if walk_seg is None:
        return None, None

    work_arr = alighting["arrivalTime"] + timedelta(minutes=walk_seg.duration_minutes)
    last_leg = WalkLeg(
        origin={"name": alighting["name"], "address": alighting["address"], **alighting["coords"]},
        destination={"name": ctx.work_name, "address": ctx.work_address, **ctx.work_coords},
        duration_minutes=walk_seg.duration_minutes,
        distance_meters=walk_seg.distance_meters,
        **_leg_times(alighting["arrivalTime"], work_arr),
        instructions=walk_seg.instructions or [f"Walk to {ctx.work_name}."],
        polyline=walk_seg.polyline,
        is_scheduled=False,
        source=walk_seg.source,
        warning=walk_seg.warning,
    )
    return [shuttle_leg, last_leg], work_arr


# Convert a normalized external or fallback routing segment into a typed CommuteLeg.
def _leg_from_segment(seg, dep_t, arr_t):
    cls = {"WALK": WalkLeg, "BUS": BusLeg, "DRIVE": DriveLeg}.get(seg.mode, BusLeg)
    return cls(
        origin={"name": seg.origin_name, **seg.origin_coords},
        destination={"name": seg.destination_name, **seg.destination_coords},
        duration_minutes=seg.duration_minutes,
        distance_meters=seg.distance_meters,
        **_leg_times(dep_t, arr_t),
        instructions=seg.instructions,
        polyline=seg.polyline,
        line_name=seg.line_name,
        is_scheduled=seg.is_scheduled,
        source=seg.source,
        warning=seg.warning,
        internal_transfers=seg.internal_transfers,
    )


def generate_itineraries(ctx, *, target_time, time_mode, allowed_modes, service_date):
    """Compose feasible multimodal itineraries across core shuttle + transit scenarios."""
    if target_time is not None:
        target_time = service_instant(service_date, target_time)
    itineraries = []
    seen_signatures = set()

    # Keep candidate itineraries that meet the time filter and have not been generated yet.
    def add_if_valid(scenario, legs, wait_min, dep_t, arr_t):
        if not matches_time_constraint(dep_t, arr_t, target_time=target_time, time_mode=time_mode):
            return
        sig = (scenario, tuple((l.mode, l.origin.get("name"), l.destination.get("name"), l.departure_time) for l in legs))
        if sig in seen_signatures:
            return
        seen_signatures.add(sig)
        itineraries.append(Itinerary(scenario=scenario, legs=legs, waiting_minutes=wait_min))

    # 1 & 2. Direct first-mile (Walk / Bus / Drive) -> Configured Hub -> Company Shuttle -> Work.
    if "SHUTTLE" in allowed_modes:
        for hub in ctx.configured_hubs[:4]:
            hub_coords = {"lat": float(hub.latitude), "lng": float(hub.longitude)}
            home_to_hub_km = distance_km(ctx.home_coords, hub_coords)

            for route in ctx.active_routes:
                for boarding, tail_legs, work_arr in _connections(route, hub.id, ctx, service_date):
                    for mode in ("WALK", "BUS", "DRIVE"):
                        if mode not in allowed_modes:
                            continue
                        if mode == "WALK" and home_to_hub_km > MAX_WALK_LEG_KM:
                            continue
                        if mode == "BUS" and home_to_hub_km < 0.4:
                            continue

                        first = _first_mile(mode, ctx.home_coords, hub_coords, boarding["name"], boarding["departureTime"])
                        if first is None:
                            continue
                        first_leg, wait_min, dep_t = first
                        scenario = f"Home -> {mode.title()} -> Company Shuttle -> Work"
                        add_if_valid(scenario, [first_leg, *tail_legs], wait_min, dep_t, work_arr)

    # 3 & 4. First-mile (Walk / Bus) -> BART -> Transfer Walk -> Configured Hub -> Company Shuttle -> Work.
    if "SHUTTLE" in allowed_modes and "BART" in allowed_modes and ctx.home_bart_stations and ctx.hub_bart_connections:
        for _, home_station in ctx.home_bart_stations[:2]:
            home_st_coords = {"lat": home_station.lat, "lng": home_station.lng}
            home_to_bart_km = distance_km(ctx.home_coords, home_st_coords)

            for conn in ctx.hub_bart_connections:
                dest_station = conn["station"]
                if dest_station.code == home_station.code:
                    continue
                hub = conn["hub"]

                for route in ctx.active_routes:
                    for boarding, tail_legs, work_arr in _connections(route, hub.id, ctx, service_date):
                        # Validate walking transfer from BART exit station to configured pickup hub.
                        if conn["stationToHubKm"] > MAX_WALK_LEG_KM:
                            continue
                        transfer_seg = transit_adapter.route_segment(
                            "WALK",
                            conn["stationCoords"],
                            boarding["coords"],
                            origin_name=f"{dest_station.name} BART",
                            destination_name=boarding["name"],
                        )
                        if transfer_seg is None:
                            continue

                        # Must arrive at BART exit early enough to walk + buffer before shuttle departs.
                        latest_bart_arr = boarding["departureTime"] - timedelta(
                            minutes=transfer_seg.duration_minutes + MIN_TRANSFER_BUFFER_MINUTES,
                        )
                        target_local = latest_bart_arr.astimezone(PACIFIC)
                        bart_trip = bart_adapter.get_bart_trip(
                            home_station, dest_station, target_time=target_local.time(),
                            time_mode="arrive_by", service_date=target_local.date(),
                        )
                        if bart_trip is None:
                            continue

                        bart_dep = _bart_instant(bart_trip, "departure")
                        bart_arr = _bart_instant(bart_trip, "arrival")
                        if bart_arr < bart_dep:
                            continue
                        hub_arr = bart_arr + timedelta(minutes=transfer_seg.duration_minutes)
                        feasible, shuttle_wait = validate_transfer(hub_arr, boarding["departureTime"])
                        if not feasible:
                            continue

                        bart_leg = BartLeg(
                            origin={"name": f"{home_station.name} BART", "code": home_station.code, **home_st_coords},
                            destination={"name": f"{dest_station.name} BART", "code": dest_station.code, **conn["stationCoords"]},
                            duration_minutes=bart_trip["durationMinutes"],
                            distance_meters=bart_trip["distanceMeters"],
                            **_leg_times(bart_dep, bart_arr),
                            instructions=bart_trip.get("instructions") or [f"Take BART from {home_station.name} to {dest_station.name}."],
                            is_scheduled=bart_trip["isScheduled"],
                            line_name="BART",
                            internal_transfers=bart_trip.get("transferCount", 0),
                            source=bart_trip["source"],
                            warning=bart_trip["warning"],
                        )
                        transfer_walk_leg = _leg_from_segment(transfer_seg, bart_arr, hub_arr)

                        for first_mode in ("WALK", "BUS"):
                            if first_mode not in allowed_modes:
                                continue
                            if first_mode == "WALK" and home_to_bart_km > MAX_WALK_LEG_KM:
                                continue
                            if first_mode == "BUS" and home_to_bart_km < 0.4:
                                continue
                            first = _first_mile(
                                first_mode, ctx.home_coords, home_st_coords, f"{home_station.name} BART", bart_dep,
                            )
                            if first is None:
                                continue
                            first_leg, bart_wait, dep_t = first
                            scenario = f"Home -> {first_mode.title()} -> BART -> {boarding['name']} -> Company Shuttle -> Work"
                            add_if_valid(
                                scenario,
                                [first_leg, bart_leg, transfer_walk_leg, *tail_legs],
                                bart_wait + shuttle_wait,
                                dep_t,
                                work_arr,
                            )

    # 5. Optional direct driving baseline if DRIVE is enabled.
    if "DRIVE" in allowed_modes:
        drive_seg = transit_adapter.route_segment(
            "DRIVE",
            ctx.home_coords,
            ctx.work_coords,
            origin_name="Home",
            destination_name=ctx.work_name,
        )
        if drive_seg is not None:
            anchor = target_time or service_instant(service_date, time(9))
            if time_mode == "arrive_by":
                arr_t = anchor
                dep_t = arr_t - timedelta(minutes=drive_seg.duration_minutes)
            else:
                dep_t = anchor
                arr_t = dep_t + timedelta(minutes=drive_seg.duration_minutes)
            add_if_valid(
                "Home -> Drive -> Work",
                [_leg_from_segment(drive_seg, dep_t, arr_t)],
                0,
                dep_t,
                arr_t,
            )

    return itineraries
