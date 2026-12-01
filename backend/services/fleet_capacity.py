"""Capacity checks for fleet writers. Seat limits apply per scheduled route."""

from sqlalchemy import func, text
from werkzeug.exceptions import Conflict

from backend.database import db
from backend.models import Employee, ShuttleRoute


def lock_fleet_writes(*, shared=False):
    """Dispatch edits hold the exclusive lock; GPS updates share it and lock their shuttle row."""
    dialect = db.session.get_bind().dialect.name
    if dialect == "postgresql":
        if shared:
            db.session.execute(text("SELECT pg_advisory_xact_lock_shared(272, 1)"))
        else:
            db.session.execute(text("SELECT pg_advisory_xact_lock(272, 1)"))
    elif dialect == "sqlite":
        # Reserve the database writer before checking capacity. No rows change.
        db.session.execute(text("UPDATE shuttles SET capacity = capacity WHERE 0"))


def seat_summary(route):
    """Capacity fields every route payload reports, computed one way everywhere."""
    capacity = route.effective_capacity
    riders = len(route.employees)
    return {"capacity": capacity, "assignedRiders": riders, "availableSeats": max(0, capacity - riders)}


def check_assignment_capacity(route, employee):
    """A repeat assignment to the same route doesn't consume another seat."""
    if employee.shuttle_route_id == route.id:
        return
    occupied = db.session.scalar(
        db.select(func.count()).select_from(Employee).where(Employee.shuttle_route_id == route.id)
    )
    if occupied >= route.effective_capacity:
        raise Conflict("This route has no remaining seats.")


# Ensure a lower shuttle capacity never falls below riders already assigned to its routes.
def check_shuttle_capacity(shuttle_id, capacity):
    over_limit = (
        db.select(Employee.shuttle_route_id)
        .join(ShuttleRoute, ShuttleRoute.id == Employee.shuttle_route_id)
        .where(ShuttleRoute.shuttle_id == shuttle_id)
        .group_by(Employee.shuttle_route_id)
        .having(func.count() > capacity)
        .limit(1)
    )
    if db.session.scalar(over_limit) is not None:
        raise Conflict("The new shuttle capacity is below the assigned riders on an existing route.")


def daily_intervals(departure, arrival):
    """Return occupied half-open intervals, in microseconds since local midnight."""
    # Convert a datetime.time value to integer microseconds since midnight.
    def micros(value):
        return ((value.hour * 60 + value.minute) * 60 + value.second) * 1_000_000 + value.microsecond

    start, end = micros(departure), micros(arrival)
    day = 86_400_000_000
    if start == end:
        return [(0, day)]  # The service returns at the same clock time the next day.
    if start < end:
        return [(start, end)]
    return [(start, day), (0, end)] if end else [(start, day)]


# Reject active route schedules that overlap any existing active route for the same shuttle.
def check_route_schedule(parsed, existing=None):
    if not parsed["is_active"]:
        return
    shuttle_id = parsed["shuttle_id"]
    start, end = parsed["departure_time"], parsed["arrival_time"]
    if existing and existing.is_active:
        previous = (existing.shuttle_id, existing.departure_time, existing.arrival_time)
        if previous == (shuttle_id, start, end):
            # A label or stop edit introduces no new time conflict.
            return
    trips = db.select(ShuttleRoute.id, ShuttleRoute.departure_time, ShuttleRoute.arrival_time).where(
        ShuttleRoute.shuttle_id == shuttle_id, ShuttleRoute.is_active.is_(True),
    )
    if existing:
        trips = trips.where(ShuttleRoute.id != existing.id)
    requested = daily_intervals(start, end)
    for route_id, departure, arrival in db.session.execute(trips):
        busy = daily_intervals(departure, arrival)
        if any(a < d and c < b for a, b in requested for c, d in busy):
            raise Conflict(f"This shuttle is already scheduled on route {route_id} during this time.")
