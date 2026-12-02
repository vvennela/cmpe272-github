"""Admin GPS report for one route: latest fix, progress through stops, and the next-stop ETA."""
from datetime import datetime, timezone

from werkzeug.exceptions import HTTPException, NotFound

from backend.repositories import route_repository
from backend.repositories.route_repository import tracking_snapshot
from backend.services.shuttle_tracking import STALE_AFTER, pickup_eta, utc


def _clock(value):
    return value.strftime("%H:%M") if value else None


def _iso(value):
    value = utc(value)
    return value.isoformat() if value else None


def report_fix(route, now):
    shuttle = route.shuttle
    in_service = bool(route.is_active and shuttle.is_active and route.pickup_location.is_active)
    tracking = in_service and shuttle.tracking_route_id == route.id
    reported = utc(shuttle.last_updated_at) if tracking else None

    if not in_service:
        status = "out_of_service"
    elif reported is None:
        status = "not_reporting"
    else:
        status = "stale" if now - reported >= STALE_AFTER else "live"

    return {"status": status, "reportedAt": _iso(reported)}


def route_report(route_id, now=None):
    now = now or datetime.now(timezone.utc)
    route = route_repository.get_route(route_id)
    if route is None:
        raise NotFound("Shuttle route not found.")
    shuttle = route.shuttle
    fix = report_fix(route, now)
    status = fix["status"]
    tracking = status != "out_of_service" and shuttle.tracking_route_id == route.id

    # Stop 0 is the starting hub; later stops keep their configured order.
    stops = [{"order": 0, "name": route.pickup_location.name, "hubId": route.pickup_location_id,
              "arrival": None, "departure": _clock(route.departure_time)}]
    stops += [{"order": stop.stop_order, "name": stop.pickup_location.name if stop.pickup_location else stop.name,
               "hubId": stop.pickup_location_id, "arrival": _clock(stop.arrival_time),
               "departure": _clock(stop.departure_time)} for stop in route.stops]
    progress = shuttle.last_stop_order if tracking else None
    next_stop = None
    for stop in stops:
        if progress is not None and stop["order"] <= progress:
            stop["state"] = "reached"
            if stop["order"] == progress:
                stop["reachedAt"] = _iso(shuttle.last_stop_at)
        elif tracking and next_stop is None:
            stop["state"] = "next"
            next_stop = stop
        else:
            stop["state"] = "upcoming"

    eta = None
    if status == "live" and next_stop and next_stop["hubId"] is not None:
        rows = tracking_snapshot(route.id)
        if rows:
            try:
                result = pickup_eta(rows[0], [row for row in rows if row["stop_order"] is not None],
                                    next_stop["hubId"], now)
                if result["arrivalAt"]:
                    eta = {"stop": next_stop["name"], "arrivalAt": result["arrivalAt"], "source": result["source"]}
            except (NotFound, HTTPException):
                eta = None

    return {
        "route": {
            "id": route.id, "name": route.display_name, "shuttle": shuttle.display_name,
            "driver": route.driver.name if route.driver else None,
            "departure": _clock(route.departure_time), "arrival": _clock(route.arrival_time),
            "riders": len(route.employees), "capacity": route.effective_capacity,
        },
        "status": status,
        "trip": {
            "startedAt": _iso(shuttle.tracking_started_at) if tracking else None,
            "reportedAt": fix["reportedAt"],
            "position": {"lat": float(shuttle.latitude), "lng": float(shuttle.longitude)} if fix["reportedAt"] else None,
        },
        "stops": stops,
        "eta": eta,
    }
