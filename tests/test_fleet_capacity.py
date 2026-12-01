"""Concurrent admissions against the project's PostgreSQL schema and Flask API."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import time as clock_time
from threading import Barrier
from uuid import uuid4

from sqlalchemy import func, text

from backend.app import create_app
from backend.database import db
from backend.models import Employee, PickupLocation, Shuttle, ShuttleRoute, User
from backend.services.fleet_capacity import lock_fleet_writes
from fleet_postgres import fleet_database


class FleetCapacityIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.database = fleet_database()
        dsn = self.database.__enter__()
        self.addCleanup(self.database.__exit__, None, None, None)
        self.app_name = "capacity_test_" + uuid4().hex
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "capacity-fixture-only",
            "SQLALCHEMY_DATABASE_URI": dsn,
            "SQLALCHEMY_ENGINE_OPTIONS": {"connect_args": {"application_name": self.app_name}},
            "RATELIMIT_ENABLED": False,
        })
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            hub = PickupLocation(name="Station", address="1 Main", type="BART", latitude=37, longitude=-122)
            shuttle = Shuttle(name="Van", capacity=2, latitude=37, longitude=-122)
            small = Shuttle(name="One seat", capacity=1, latitude=37, longitude=-122)
            db.session.add_all([hub, shuttle, small])
            db.session.flush()
            self.hub = hub.id
            self.shuttle, self.small = shuttle.id, small.id
            self.routes = []
            for hour in (7, 10):
                route = ShuttleRoute(
                    name=f"Run {hour}", shuttle_id=shuttle.id, pickup_location_id=hub.id,
                    departure_time=clock_time(hour), arrival_time=clock_time(hour, 30), route_type="SHUTTLE",
                )
                db.session.add(route)
                db.session.flush()
                self.routes.append(route.id)
            self.admins, self.riders = [], []
            for role in ("ADMIN", "ADMIN", "EMPLOYEE", "EMPLOYEE", "EMPLOYEE"):
                user = User(name=role, address="Address", password_hash="test-fixture", role=role)
                db.session.add(user)
                db.session.flush()
                if role == "ADMIN":
                    self.admins.append(user.id)
                else:
                    self.riders.append(user.id)
                    db.session.add(Employee(user_id=user.id))
            db.session.commit()

    def request(self, method, path, body, admin_index=0):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = self.admins[admin_index]
            session["csrf_token"] = "fixture-csrf"
        return client.open("/api/admin/" + path, method=method, json=body, headers={"X-CSRF-Token": "fixture-csrf"})

    def patch(self, path, body, admin_index=0):
        return self.request("PATCH", path, body, admin_index)

    def assign(self, rider, route, admin_index=0):
        return self.patch(f"employees/{rider}", {"shuttleRouteId": route}, admin_index)

    def occupancy(self, route):
        with self.app.app_context():
            return db.session.scalar(db.select(func.count()).where(Employee.shuttle_route_id == route))

    def race(self, left, right):
        """Release two contending HTTP workers only once both are waiting in PostgreSQL."""
        barrier = Barrier(3)
        def run(operation):
            barrier.wait(timeout=10)
            return operation().status_code

        with ThreadPoolExecutor(2) as workers, self.app.app_context():
            lock_fleet_writes()
            futures = [workers.submit(run, op) for op in (left, right)]
            try:
                barrier.wait(timeout=10)
                deadline = time.monotonic() + 8
                while True:
                    # No pg_stat_activity snapshot dependency: pg_locks is current each read.
                    waiters = db.session.scalar(text("""
                        SELECT count(*) FROM pg_locks AS l
                        JOIN pg_stat_activity AS a USING (pid)
                        WHERE a.application_name = :name AND l.locktype = 'advisory'
                          AND NOT l.granted
                    """), {"name": self.app_name})
                    if waiters == 2:
                        break
                    if time.monotonic() >= deadline:
                        self.fail("Both HTTP writers did not reach database serialization")
                    db.session.execute(text("SELECT pg_stat_clear_snapshot()"))
                    time.sleep(0.01)
            finally:
                db.session.rollback()
            return sorted(f.result(timeout=10) for f in futures)

    def test_two_admins_cannot_claim_last_seat_twice(self):
        route = self.routes[0]
        self.assertEqual(self.assign(self.riders[0], route).status_code, 200)
        responses = self.race(lambda: self.assign(self.riders[1], route, 0),
                              lambda: self.assign(self.riders[2], route, 1))
        self.assertEqual(responses, [200, 409])
        self.assertEqual(self.occupancy(route), 2)
        self.assertEqual(self.assign(self.riders[0], route).status_code, 200)  # Idempotent on a full trip.

    def test_assignment_races_vehicle_capacity_reduction(self):
        route = self.routes[0]
        self.assertEqual(self.assign(self.riders[0], route).status_code, 200)
        responses = self.race(lambda: self.assign(self.riders[1], route, 0),
                              lambda: self.patch(f"shuttles/{self.shuttle}", {"capacity": 1}, 1))
        self.assertEqual(responses, [200, 409])
        with self.app.app_context():
            capacity = db.session.get(Shuttle, self.shuttle).capacity
        self.assertEqual(self.occupancy(route), capacity)

    def test_assignment_races_route_move_to_smaller_vehicle(self):
        route = self.routes[0]
        self.assertEqual(self.assign(self.riders[0], route).status_code, 200)
        responses = self.race(lambda: self.assign(self.riders[1], route, 0),
                              lambda: self.patch(f"routes/{route}", {"shuttleId": self.small}, 1))
        self.assertEqual(responses, [200, 409])
        with self.app.app_context():
            capacity = db.session.get(ShuttleRoute, route).shuttle.capacity
        self.assertEqual(self.occupancy(route), capacity)

    def test_capacity_is_per_trip_and_replacing_vehicle_is_checked(self):
        early, late = self.routes
        self.assertEqual(self.assign(self.riders[0], early).status_code, 200)
        self.assertEqual(self.assign(self.riders[1], early).status_code, 200)
        self.assertEqual(self.assign(self.riders[2], late).status_code, 200)
        self.assertEqual(self.patch(f"routes/{early}", {"shuttleId": self.small}).status_code, 409)
        self.assertEqual(self.patch(f"shuttles/{self.shuttle}", {"capacity": 1}).status_code, 409)
        self.assertEqual(self.assign(self.riders[0], None).status_code, 200)
        self.assertEqual(self.patch(f"shuttles/{self.shuttle}", {"capacity": 1}).status_code, 200)
        self.assertEqual(self.patch(f"routes/{early}", {"shuttleId": self.small}).status_code, 200)

    def test_published_limits_protect_seats_and_vehicle_schedule(self):
        with self.app.app_context():
            campus = PickupLocation(name="Office", address="Office", type="COMPANY", latitude=37.03, longitude=-122)
            db.session.add(campus)
            rider = db.session.get(User, self.riders[0])
            rider.latitude, rider.longitude = 37, -122
            db.session.commit()
            campus_id = campus.id
        cfg = {"employeeIds": self.riders[:1], "shuttleIds": [self.shuttle], "destinationId": campus_id,
               "earliestPickup": "08:00", "arriveBy": "09:00", "maxWalkMinutes": 20,
               "seatLimits": {str(self.shuttle): 1}}
        preview = self.request("POST", "fleet-plans/preview", cfg)
        self.assertEqual(preview.status_code, 200, preview.json)
        plan = preview.json["plans"][0]
        published = self.request("POST", "fleet-plans/publish", {**cfg, "planId": plan["id"]})
        self.assertEqual(published.status_code, 200, published.json)
        route_id = published.json["routeIds"][0]
        self.assertEqual(self.assign(self.riders[1], route_id).status_code, 409)
        with self.app.app_context():
            self.assertEqual(db.session.get(ShuttleRoute, route_id).seat_limit, 1)
        network = self.app.test_client().get("/api/map/network").json
        public_route = next(r for r in network["routes"] if r["id"] == str(route_id))
        self.assertEqual((public_route["capacity"], public_route["riders"]), (1, 1))
        trip = plan["routes"][0]
        duplicate = {"pickupLocationId": self.hub, "shuttleId": self.shuttle,
                     "departureTime": trip["departure"], "arrivalTime": trip["arrival"]}
        self.assertEqual(self.request("POST", "routes", duplicate).status_code, 409)
        self.assertEqual(self.patch(f"routes/{self.routes[1]}", duplicate).status_code, 409)
        inactive = self.request("POST", "routes", {**duplicate, "isActive": False})
        self.assertEqual(inactive.status_code, 201)
        self.assertEqual(self.patch(f'routes/{inactive.json["route"]["id"]}', {"isActive": True}).status_code, 409)

    def test_overnight_overlaps_and_exact_boundary(self):
        def add(start, end):
            return self.request("POST", "routes", {"pickupLocationId": self.hub, "shuttleId": self.small,
                                                   "departureTime": start, "arrivalTime": end})
        self.assertEqual(add("23:30", "00:10").status_code, 201)
        self.assertEqual(add("23:29", "23:31").status_code, 409)
        self.assertEqual(add("00:01", "00:02").status_code, 409)
        self.assertEqual(add("00:10", "00:20").status_code, 201)
        self.assertEqual(add("12:00", "12:00").status_code, 409)
