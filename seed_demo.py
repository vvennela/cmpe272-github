"""Populate only the local Compose demonstration database."""

from pathlib import Path

from sqlalchemy import text

from backend.database import db
from backend.models import Company, PickupLocation, Shuttle, ShuttleRoute
from backend.repositories import user_repository
from backend.services.demo_motion import assign_demo_rider
from backend.services.demo_offices import seed_offices
from backend.routes.demo import DEMO_RIDER_HOME, set_default_rider_home

DEMO_PASSWORD = "ShuttleScope-Demo-272"
ADMIN_EMAIL = "demo.admin@example.com"
RIDER_EMAIL = "demo.rider@example.com"
DRIVER_EMAIL = "demo.driver@example.com"
OFFICE = "4th St and San Fernando St, San Jose, CA"


def seed(app):
    with app.app_context():
        url = db.engine.url
        if (url.host, url.database, url.username) != ("demo-db", "shuttlescope_demo", "shuttlescope_demo"):
            raise SystemExit("Run this script through docker-compose.demo.yml.")

        db.session.execute(text("SELECT pg_advisory_xact_lock(272)"))
        # Compose only runs schema.sql on first boot. Upgrade existing class-demo volumes too.
        migration = Path(__file__).parent / "database/migrations/008_employee_office.sql"
        db.session.execute(text(migration.read_text()))
        if not db.session.scalar(text("SELECT to_regclass('shuttle_utilization')")):
            db.session.connection().exec_driver_sql((migration.parent / "009_shuttle_utilization.sql").read_text())
        for email, name, role in ((ADMIN_EMAIL, "Demo Admin", "ADMIN"), (DRIVER_EMAIL, "Demo Driver", "DRIVER")):
            if not user_repository.get_by_email(email):
                user_repository.create_user(name=name, address=OFFICE, email=email, password=DEMO_PASSWORD, role=role)

        route = db.session.scalar(
            db.select(ShuttleRoute)
            .join(PickupLocation, ShuttleRoute.pickup_location_id == PickupLocation.id)
            .where(PickupLocation.name == "Sunnyvale Transit Center")
            .order_by(ShuttleRoute.id)
            .limit(1)
        )
        if route and not route.name:
            route.name = "Sunnyvale Campus Shuttle"
            route.shuttle.name = "Peninsula Sprinter"
            route.route_type = "SHUTTLE"
        if route and not route.driver_user_id:
            route.driver_user_id = user_repository.get_by_email(DRIVER_EMAIL).id

        rider = user_repository.get_by_email(RIDER_EMAIL)
        if rider is None:
            address, lat, lng = DEMO_RIDER_HOME
            rider = user_repository.create_employee_account(
                name="Demo Rider", address=address, email=RIDER_EMAIL,
                password=DEMO_PASSWORD, latitude=lat, longitude=lng,
            )
        else:
            set_default_rider_home(rider)

        east_email = "demo.east@example.com"
        if not user_repository.get_by_email(east_email):
            user_repository.create_employee_account(
                name="East Bay Demo Rider", address="Sample residence near Berryessa", email=east_email,
                password=DEMO_PASSWORD, latitude=37.371, longitude=-121.878,
            )
        if db.session.scalar(db.select(Shuttle.id).filter_by(name="East Bay Sprinter")) is None:
            db.session.add(Shuttle(name="East Bay Sprinter", capacity=12, latitude=37.3684, longitude=-121.8746))
        if not db.session.get(Company, 1):
            db.session.add(Company(
                id=1, name="San José Demo Office", address=OFFICE, latitude=37.3361, longitude=-121.8856,
            ))
        seed_offices()
        db.session.commit()
        assign_demo_rider(rider)
