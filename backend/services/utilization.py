"""Daily scheduled seat utilization from persisted assignment and capacity changes."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from backend.database import db
from backend.repositories import route_repository
from backend.services.fleet_capacity import daily_intervals

PACIFIC = ZoneInfo("America/Los_Angeles")


def recorded_service_days(days, today):
    first = today - timedelta(days=days - 1)
    # Seed the period with the last known state of each vehicle. Changes on a
    # later date take effect on that date and carry forward until the next change.
    records = db.session.execute(text("""
        WITH prior AS (
            SELECT DISTINCT ON (shuttle_id) *
              FROM shuttle_utilization WHERE service_date < :first
             ORDER BY shuttle_id, service_date DESC
        )
        SELECT * FROM prior
        UNION ALL SELECT * FROM shuttle_utilization WHERE service_date BETWEEN :first AND :today
        ORDER BY service_date, shuttle_id
    """), {"first": first, "today": today}).mappings().all()
    since = db.session.scalar(text("SELECT min(service_date) FROM shuttle_utilization"))
    if since is None:
        return None, ()
    return since, daily_snapshots(records, max(first, since), today)


def daily_snapshots(records, day, end):
    states = {}
    index = 0
    while day <= end:
        while index < len(records) and records[index]["service_date"] <= day:
            row = records[index]
            states[row["shuttle_id"]] = row
            index += 1
        yield day, [row for row in states.values() if row["capacity"]]
        day += timedelta(days=1)


def export_rows(days, shuttle_id=None, today=None):
    today = today or datetime.now(PACIFIC).date()
    _, snapshots = recorded_service_days(days, today)
    rows = []
    for day, active in snapshots:
        for row in active:
            if shuttle_id is None or row["shuttle_id"] == shuttle_id:
                seats, assigned = row["capacity"], row["assigned"]
                rows.append((day.isoformat(), row["shuttle_id"], row["shuttle_name"], seats, assigned, seats - assigned))
    return rows


def history(days, shuttle_id=None, today=None):
    today = today or datetime.now(PACIFIC).date()
    since, snapshots = recorded_service_days(days, today)
    totals, trend = {}, []
    for day, active in snapshots:
        capacity = assigned = 0
        for row in active:
            vehicle = row["shuttle_id"]
            total = totals.setdefault(vehicle, {"id": vehicle, "days": 0, "capacity": 0, "assigned": 0})
            total["name"] = row["shuttle_name"]
            total["days"] += 1
            total["capacity"] += row["capacity"]
            total["assigned"] += row["assigned"]
            if shuttle_id is None or shuttle_id == vehicle:
                capacity += row["capacity"]
                assigned += row["assigned"]
        trend.append({"date": day.isoformat(), "capacity": capacity, "assigned": assigned})
    return {"since": since.isoformat() if since else None, "today": today.isoformat(),
            "trend": trend, "shuttles": list(totals.values())}


def scheduled_routes():
    return [route for route in route_repository.list_routes(active_only=True)
            if route.shuttle.is_active and route.pickup_location.is_active]


def schedule_profile(routes, date, shuttle_id=None):
    """Count distinct scheduled vehicles in each Pacific clock minute with service."""
    by_vehicle = defaultdict(list)
    micros_per_minute = 60_000_000
    for route in routes:
        if shuttle_id is not None and route.shuttle_id != shuttle_id:
            continue
        for start, end in daily_intervals(route.departure_time, route.arrival_time):
            by_vehicle[route.shuttle_id].append((
                start // micros_per_minute, (end + micros_per_minute - 1) // micros_per_minute,
            ))

    changes = Counter()
    for intervals in by_vehicle.values():
        # One physical shuttle contributes once, including adjacent or overlapping trips.
        merged = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        for start, end in merged:
            changes[start] += 1
            changes[end] -= 1

    points = []
    active = peak = 0
    if changes:
        for minute in sorted({0, 1440, *changes}):
            active += changes[minute]
            if minute in (0, 1440) or changes[minute]:
                points.append({"minute": minute, "shuttles": active})
                peak = max(peak, active)
    return {"date": date, "points": points, "peak": peak}
