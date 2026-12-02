"""Demo-only: give every in-service route a driver and a plausible live GPS report.

Real reports come from drivers' phones through gps_tracking. This writes the same shuttle
tracking fields directly so a demo can show reports without anyone driving. Reports go stale
two minutes after they are written, like real ones; run it again to refresh them.
"""
import random
import secrets
from datetime import datetime, timedelta, timezone

from backend.database import db
from backend.models import User
from backend.repositories import route_repository, user_repository
from backend.services.fleet_capacity import lock_fleet_writes

MAX_DEMO_DRIVERS = 6
DEMO_DRIVER_EMAIL = "demo.driver{}@example.com"


def _drivers(needed):
    drivers = list(db.session.scalars(
        db.select(User).where(User.role == "DRIVER", User.is_active.is_(True)).order_by(User.id)))
    number = 1
    while len(drivers) < needed:
        email = DEMO_DRIVER_EMAIL.format(number)
        if user_repository.get_by_email(email) is None:
            drivers.append(user_repository.create_user(
                name=f"Demo Driver {number}", address="Shuttle yard", email=email,
                password=secrets.token_urlsafe(32), role="DRIVER"))
        number += 1
    return drivers


def simulate(now=None):
    now = now or datetime.now(timezone.utc)
    lock_fleet_writes()
    routes = [route for route in route_repository.list_routes(active_only=True)
              if route.shuttle.is_active and route.pickup_location.is_active]
    drivers = _drivers(min(len(routes), MAX_DEMO_DRIVERS)) if routes else []

    reported, used_shuttles = 0, set()
    for index, route in enumerate(routes):
        if route.driver is None or not route.driver.is_active or route.driver.role != "DRIVER":
            route.driver_user_id = drivers[index % len(drivers)].id
        if route.shuttle_id in used_shuttles:
            continue  # A vehicle reports for one trip at a time.
        used_shuttles.add(route.shuttle_id)

        rng = random.Random(route.id)  # stable per route, so repeated runs look consistent
        points = [(0, route.pickup_location)] + [(stop.stop_order, stop.pickup_location or stop) for stop in route.stops]
        leg = rng.randrange(len(points) - 1) if len(points) > 1 else 0
        start_order, start = points[leg]
        end = points[min(leg + 1, len(points) - 1)][1]
        share = rng.uniform(0.2, 0.8)

        shuttle = route.shuttle
        shuttle.tracking_route_id = route.id
        shuttle.tracking_started_at = now - timedelta(minutes=8 + 6 * leg)
        shuttle.last_stop_order = start_order
        shuttle.last_stop_at = now - timedelta(minutes=rng.randint(1, 5))
        shuttle.latitude = round(float(start.latitude) + (float(end.latitude) - float(start.latitude)) * share, 7)
        shuttle.longitude = round(float(start.longitude) + (float(end.longitude) - float(start.longitude)) * share, 7)
        # Every fifth trip shows what a stale report looks like.
        age = timedelta(minutes=6) if index % 5 == 4 else timedelta(seconds=rng.randint(4, 40))
        shuttle.last_updated_at = now - age
        reported += 1

    db.session.commit()
    return {"routes": reported, "drivers": len(drivers)}
