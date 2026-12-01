from datetime import datetime, timedelta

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
    add_minutes,
    matches_time_constraint,
    subtract_minutes,
    validate_transfer,
)
from backend.services.geo import distance_km
from backend.services.integrations import bart_adapter, transit_adapter


MAX_WALK_LEG_KM = 2.5
MAX_WORK_LAST_MILE_KM = 2.5


def _fmt_time(t):
    return t.strftime("%H:%M") if t is not None else None


def _duration_min(start_t, end_t):
    s = datetime.combine(datetime.today(), start_t)
    e = datetime.combine(datetime.today(), end_t)
    if e < s:
        e += timedelta(days=1)
    return max(1, int((e - s).total_seconds() // 60))


def _build_shuttle_and_last_mile(route, boarding, alighting, ctx):
    """Build the company shuttle leg and optional last-mile walk to the company office."""
    capacity = route.shuttle.capacity if route.shuttle else 0
    riders = len(route.employees)
    available_seats = max(0, capacity - riders)

    shuttle_duration = _duration_min(boarding["departureTime"], alighting["arrivalTime"])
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
        departure_time=_fmt_time(boarding["departureTime"]),
        arrival_time=_fmt_time(alighting["arrivalTime"]),
        instructions=instructions,
        is_scheduled=boarding["isScheduled"],
        line_name=route.name or f"Route {route.id}",
        shuttle_id=route.shuttle_id,
        route_id=route.id,
        available_seats=available_seats,
        source="shuttle_schedule",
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

    work_arr = add_minutes(alighting["arrivalTime"], walk_seg.duration_minutes)
    last_leg = WalkLeg(
        origin={"name": alighting["name"], "address": alighting["address"], **alighting["coords"]},
        destination={"name": ctx.work_name, "address": ctx.work_address, **ctx.work_coords},
        duration_minutes=walk_seg.duration_minutes,
        distance_meters=walk_seg.distance_meters,
        departure_time=_fmt_time(alighting["arrivalTime"]),
        arrival_time=_fmt_time(work_arr),
        instructions=walk_seg.instructions or [f"Walk to {ctx.work_name}."],
        polyline=walk_seg.polyline,
        is_scheduled=False,
        source=walk_seg.source,
        warning=walk_seg.warning,
    )
    return [shuttle_leg, last_leg], work_arr


def _leg_from_segment(seg, dep_t, arr_t):
    cls = {"WALK": WalkLeg, "BUS": BusLeg, "DRIVE": DriveLeg}.get(seg.mode, BusLeg)
    return cls(
        origin={"name": seg.origin_name, **seg.origin_coords},
        destination={"name": seg.destination_name, **seg.destination_coords},
        duration_minutes=seg.duration_minutes,
        distance_meters=seg.distance_meters,
        departure_time=_fmt_time(dep_t),
        arrival_time=_fmt_time(arr_t),
        instructions=seg.instructions,
        polyline=seg.polyline,
        line_name=seg.line_name,
        is_scheduled=seg.is_scheduled,
        source=seg.source,
        warning=seg.warning,
    )


def generate_itineraries(ctx, *, target_time, time_mode, allowed_modes):
    """Compose feasible multimodal itineraries across core shuttle + transit scenarios."""
    itineraries = []
    seen_signatures = set()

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
                alighting = resolve_alighting_point(route, ctx.work_coords)
                if not alighting:
                    continue
                for boarding in find_boarding_options_for_hub(route, hub.id):
                    tail_legs, work_arr = _build_shuttle_and_last_mile(route, boarding, alighting, ctx)
                    if not tail_legs:
                        continue

                    for mode in ("WALK", "BUS", "DRIVE"):
                        if mode not in allowed_modes:
                            continue
                        if mode == "WALK" and home_to_hub_km > MAX_WALK_LEG_KM:
                            continue
                        if mode == "BUS" and home_to_hub_km < 0.4:
                            continue

                        seg = transit_adapter.route_segment(
                            mode,
                            ctx.home_coords,
                            hub_coords,
                            origin_name="Home",
                            destination_name=boarding["name"],
                        )
                        if seg is None:
                            continue

                        # Schedule first-mile departure with buffer so the employee catches the shuttle.
                        hub_arr = subtract_minutes(boarding["departureTime"], MIN_TRANSFER_BUFFER_MINUTES)
                        dep_t = subtract_minutes(hub_arr, seg.duration_minutes)
                        feasible, wait_min = validate_transfer(hub_arr, boarding["departureTime"])
                        if not feasible:
                            continue

                        first_leg = _leg_from_segment(seg, dep_t, hub_arr)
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
                    alighting = resolve_alighting_point(route, ctx.work_coords)
                    if not alighting:
                        continue
                    for boarding in find_boarding_options_for_hub(route, hub.id):
                        tail_legs, work_arr = _build_shuttle_and_last_mile(route, boarding, alighting, ctx)
                        if not tail_legs:
                            continue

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
                        latest_bart_arr = subtract_minutes(
                            boarding["departureTime"],
                            transfer_seg.duration_minutes + MIN_TRANSFER_BUFFER_MINUTES,
                        )
                        bart_trip = bart_adapter.get_bart_trip(
                            home_station,
                            dest_station,
                            target_time=latest_bart_arr,
                            time_mode="arrive_by",
                        )
                        if bart_trip is None:
                            continue

                        hub_arr = add_minutes(bart_trip["arrivalTime"], transfer_seg.duration_minutes)
                        feasible, shuttle_wait = validate_transfer(hub_arr, boarding["departureTime"])
                        if not feasible:
                            continue

                        bart_leg = BartLeg(
                            origin={"name": f"{home_station.name} BART", "code": home_station.code, **home_st_coords},
                            destination={"name": f"{dest_station.name} BART", "code": dest_station.code, **conn["stationCoords"]},
                            duration_minutes=bart_trip["durationMinutes"],
                            distance_meters=bart_trip["distanceMeters"],
                            departure_time=_fmt_time(bart_trip["departureTime"]),
                            arrival_time=_fmt_time(bart_trip["arrivalTime"]),
                            instructions=[f"Take BART from {home_station.name} to {dest_station.name}."],
                            is_scheduled=bart_trip["isScheduled"],
                            line_name="BART",
                            source=bart_trip["source"],
                            warning=bart_trip["warning"],
                        )
                        transfer_walk_leg = _leg_from_segment(transfer_seg, bart_trip["arrivalTime"], hub_arr)

                        for first_mode in ("WALK", "BUS"):
                            if first_mode not in allowed_modes:
                                continue
                            if first_mode == "WALK" and home_to_bart_km > MAX_WALK_LEG_KM:
                                continue
                            if first_mode == "BUS" and home_to_bart_km < 0.4:
                                continue
                            first_seg = transit_adapter.route_segment(
                                first_mode,
                                ctx.home_coords,
                                home_st_coords,
                                origin_name="Home",
                                destination_name=f"{home_station.name} BART",
                            )
                            if first_seg is None:
                                continue

                            st_arr = subtract_minutes(bart_trip["departureTime"], MIN_TRANSFER_BUFFER_MINUTES)
                            dep_t = subtract_minutes(st_arr, first_seg.duration_minutes)
                            bart_ok, bart_wait = validate_transfer(st_arr, bart_trip["departureTime"])
                            if not bart_ok:
                                continue

                            first_leg = _leg_from_segment(first_seg, dep_t, st_arr)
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
            anchor = target_time or datetime.strptime("09:00", "%H:%M").time()
            if time_mode == "arrive_by":
                arr_t = anchor
                dep_t = subtract_minutes(arr_t, drive_seg.duration_minutes)
            else:
                dep_t = anchor
                arr_t = add_minutes(dep_t, drive_seg.duration_minutes)
            add_if_valid(
                "Home -> Drive -> Work",
                [_leg_from_segment(drive_seg, dep_t, arr_t)],
                0,
                dep_t,
                arr_t,
            )

    return itineraries
