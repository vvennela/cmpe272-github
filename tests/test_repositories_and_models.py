from datetime import time
import unittest

from sqlalchemy import event

from backend.app import create_app
from backend.database import db
from backend.models import Company, Employee, PickupLocation, RouteStop, Shuttle, ShuttleRoute, User
from backend.repositories import (
    company_repository,
    employee_repository,
    location_repository,
    route_repository,
    shuttle_repository,
    user_repository,
)


class RepositoryAndRelationshipTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "repo-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "RATELIMIT_ENABLED": False,
        })
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        db.session.remove()
        db.engine.dispose()
        self.ctx.pop()

    def test_singleton_company_and_driver_user_role(self):
        c1 = company_repository.upsert_company(name="Acme Corp", address="100 Howard St, SF", latitude=37.791, longitude=-122.393)
        c2 = company_repository.upsert_company(name="Acme SF", address="101 Howard St, SF", latitude=37.792, longitude=-122.394)
        db.session.commit()
        self.assertEqual(c1.id, 1)
        self.assertEqual(c2.id, 1)
        self.assertEqual(db.session.query(Company).count(), 1)

        driver = user_repository.create_user(name="Alex Driver", address="10 Depot Way", email="driver@example.com", password="A long driver passphrase!", role="DRIVER")
        db.session.commit()
        drivers = user_repository.list_drivers()
        self.assertEqual([d.id for d in drivers], [driver.id])

    def test_route_eager_loading_with_selectinload_and_joinedload(self):
        driver = user_repository.create_user(name="Dana Driver", address="1 Depot", email="dana@example.com", password="A long driver passphrase!", role="DRIVER")
        emp_user = user_repository.create_user(name="Eli Employee", address="20 Oak St", email="eli@example.com", password="A long employee passphrase!", role="EMPLOYEE")
        hub = location_repository.create_location(type="BART", name="Montgomery Hub", address="598 Market St", latitude=37.7894, longitude=-122.4011)
        dest = location_repository.create_location(type="COMPANY", name="HQ", address="100 Howard St", latitude=37.791, longitude=-122.393)
        shuttle = shuttle_repository.create_shuttle(name="Shuttle A", capacity=20, latitude=37.789, longitude=-122.401)
        route = route_repository.create_route(
            name="SF Loop",
            shuttle_id=shuttle.id,
            driver_user_id=driver.id,
            pickup_location_id=hub.id,
            destination_location_id=dest.id,
            departure_time=time(8, 0),
            arrival_time=time(8, 25),
            route_type="SHUTTLE",
            stops=[{"pickup_location_id": dest.id, "name": dest.name, "address": dest.address, "latitude": dest.latitude, "longitude": dest.longitude}],
        )
        employee_repository.assign_employee(emp_user.id, pickup_location_id=hub.id, shuttle_route_id=route.id)
        db.session.commit()
        db.session.expire_all()

        queries = []
        event.listen(db.engine, "before_cursor_execute", lambda conn, cur, stmt, params, ctx, execmany: queries.append(stmt))

        loaded_routes = route_repository.list_routes(include_employees=True)
        self.assertEqual(len(loaded_routes), 1)
        loaded = loaded_routes[0]
        # Verify related shuttle, driver, hubs, stops, and employees are already loaded.
        query_count_after_load = len(queries)
        self.assertEqual(loaded.shuttle.name, "Shuttle A")
        self.assertEqual(loaded.driver.name, "Dana Driver")
        self.assertEqual(loaded.pickup_location.name, "Montgomery Hub")
        self.assertEqual(loaded.destination_location.name, "HQ")
        self.assertEqual(len(loaded.stops), 1)
        self.assertEqual(loaded.employees[0].user.name, "Eli Employee")
        self.assertEqual(len(queries), query_count_after_load)
