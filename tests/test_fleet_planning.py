"""Fleet planning acceptance checks at the Flask/PostgreSQL boundary."""
from concurrent.futures import ThreadPoolExecutor
from datetime import time
from threading import Barrier
import unittest

from sqlalchemy import func, text

from backend.app import create_app
from backend.database import db
from backend.models import Company, Employee, PickupLocation, Shuttle, ShuttleRoute, User
from backend.models.FleetPublication import FleetPublication
from fleet_postgres import fleet_database


class FleetPlanningIntegrationTest(unittest.TestCase):
    def setUp(self):
        url = self.enterContext(fleet_database())
        self.app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": url, "SECRET_KEY": "test-only",
                               "RATELIMIT_ENABLED": False, "GOOGLE_MAPS_API_KEY": ""})
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
            db.session.add(Company(name="Office", address="Office Ave", latitude=37.32, longitude=-122))
            west, east, campus = [
                PickupLocation(name=name, type=kind, address=name, latitude=lat, longitude=lng)
                for name, kind, lat, lng in (("West", "BART", 37.38, -122.04),
                                             ("East", "BUS_STOP", 37.38, -121.97),
                                             ("Other Campus", "COMPANY", 37.33, -122.00))
            ]
            bus = Shuttle(name="Green", capacity=3, latitude=37.38, longitude=-122.04)
            van = Shuttle(name="Blue", capacity=2, latitude=37.38, longitude=-121.97)
            db.session.add_all([west, east, campus, bus, van])
            db.session.flush()
            self.west, self.east, self.campus = west.id, east.id, campus.id
            self.bus, self.van = bus.id, van.id
            old = ShuttleRoute(name="Unrelated midday service", shuttle_id=bus.id,
                               pickup_location_id=west.id, departure_time=time(12), arrival_time=time(13),
                               route_type="SHUTTLE")
            db.session.add(old)
            db.session.flush()
            self.old = old.id
            self.ids = {}
            for name, role, lat, lng in [
                ("Admin", "ADMIN", None, None), ("West rider", "EMPLOYEE", 37.38, -122.04),
                ("East rider", "EMPLOYEE", 37.38, -121.97), ("Distant", "EMPLOYEE", 38, -122),
                ("Unknown", "EMPLOYEE", None, None), ("Excluded", "EMPLOYEE", 37.38, -121.97),
            ]:
                u = User(name=name, address=name, latitude=lat, longitude=lng,
                         password_hash="unused-in-api-fixture", role=role)
                db.session.add(u)
                db.session.flush()
                self.ids[name] = u.id
                if role == "EMPLOYEE":
                    e = Employee(user_id=u.id)
                    if name in ("Distant", "Excluded"):
                        e.pickup_location_id, e.shuttle_route_id = west.id, old.id
                    db.session.add(e)
            db.session.commit()
        self.payload = {
            "employeeIds": [self.ids[n] for n in ("West rider", "East rider", "Distant", "Unknown")],
            "shuttleIds": [self.bus, self.van], "earliestPickup": "07:00", "arriveBy": "09:00",
            "arrivalOverrides": {str(self.ids["West rider"]): "08:45"},
            "destinationId": self.campus, "maxWalkMinutes": 10, "seatLimits": {str(self.bus): 2},
        }

    def client(self, person="Admin"):
        client = self.app.test_client()
        if person:
            with client.session_transaction() as session:
                session["user_id"] = self.ids[person]
                session["csrf_token"] = "test-csrf"
        return client

    def post(self, endpoint, body, person="Admin"):
        return self.client(person).post("/api/admin/fleet-plans/" + endpoint, json=body,
                                       headers={"X-CSRF-Token": "test-csrf"})

    def preview(self):
        response = self.post("preview", self.payload)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_default_headquarters_and_registered_office_share_a_planning_roster(self):
        with self.app.app_context():
            hq = PickupLocation(name="Office", type="COMPANY", address="Office Ave", latitude=37.32, longitude=-122)
            db.session.add(hq)
            db.session.flush()
            hq_id = hq.id
            employee = db.session.scalar(db.select(Employee).where(Employee.user_id == self.ids["West rider"]))
            employee.office_location_id = hq_id
            db.session.commit()
        data = self.client().get("/api/admin/fleet-plans/inputs").json
        self.assertEqual(data["company"]["campusIds"], [hq_id])
        payload = {**self.payload, "destinationId": None}
        response = self.post("preview", payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["destination"]["name"], "Office")
        self.assertEqual(self.post("preview", self.payload).status_code, 400)
        with self.app.app_context():
            employee = db.session.scalar(db.select(Employee).where(Employee.user_id == self.ids["West rider"]))
            employee.office_location_id = self.campus
            db.session.commit()
        self.assertEqual(self.post("preview", payload).status_code, 400)
        self.assertEqual(self.post("preview", self.payload).status_code, 200)

    def count(self, model):
        with self.app.app_context():
            return db.session.scalar(db.select(func.count()).select_from(model))

    def test_preview_reconciles_demand_deadlines_metrics_and_capacity(self):
        preview = self.preview()
        self.assertEqual(self.count(ShuttleRoute), 1)
        self.assertEqual(preview["destination"]["name"], "Other Campus")
        self.assertEqual(sum(h["count"] for h in preview["demand"]["hubs"]), 3)
        self.assertEqual([r["name"] for r in preview["demand"]["underserved"]], ["Distant"])
        self.assertEqual([r["name"] for r in preview["demand"]["missingCoordinates"]], ["Unknown"])
        self.assertGreaterEqual(len(preview["plans"]), 2)
        self.assertEqual(preview, self.preview())
        for plan in preview["plans"]:
            riders = []
            for trip in plan["routes"]:
                aboard = [uid for s in trip["stops"] for uid in s["riderIds"]]
                riders.extend(aboard)
                self.assertLessEqual(len(aboard), trip["capacity"])
                self.assertGreaterEqual(trip["departure"], "07:00")
                self.assertLessEqual(trip["arrival"], "08:45" if self.ids["West rider"] in aboard else "09:00")
                self.assertLess(trip["departure"], trip["arrival"])
            metrics = plan["metrics"]
            self.assertEqual(len(set(riders)), len(riders))
            self.assertEqual(metrics["served"], len(riders))
            self.assertEqual(metrics["unassigned"] + len(riders), len(self.payload["employeeIds"]))
            self.assertEqual(set(riders) | {r["id"] for r in plan["unassigned"]}, set(self.payload["employeeIds"]))
            self.assertEqual(metrics["driveMinutes"], sum(t["driveMinutes"] for t in plan["routes"]))
            self.assertEqual(metrics["vehicles"], len(plan["routes"]))

    def test_local_sunnyvale_rider_is_assigned_to_transit_center(self):
        with self.app.app_context():
            west = db.session.get(PickupLocation, self.west)
            west.name = "Sunnyvale Transit Center"
            west.longitude = -122.035
            db.session.add(PickupLocation(name="Nearer local stop", type="BUS_STOP", address="West",
                                          latitude=37.38, longitude=-122.04))
            db.session.commit()
        for plan in self.preview()["plans"]:
            pickup = next(stop for trip in plan["routes"] for stop in trip["stops"]
                          if self.ids["West rider"] in stop["riderIds"])
            self.assertEqual(pickup["hubId"], self.west)

    def test_concurrent_publish_replay_and_roster_scope(self):
        compact = self.preview()["plans"][0]
        body = {**self.payload, "planId": compact["id"]}
        gate = Barrier(2)
        def publish():
            gate.wait(timeout=10)
            response = self.post("publish", body)
            self.assertEqual(response.status_code, 200, response.json)
            return response.json
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(publish) for _ in range(2)]
            receipts = [f.result(timeout=12) for f in futures]
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(len(receipts[0]["routeIds"]), len(compact["routes"]))
        self.assertEqual(self.count(FleetPublication), 1)
        self.assertEqual(self.count(ShuttleRoute), 1 + len(compact["routes"]))
        self.assertEqual(self.post("publish", {**body, "arriveBy": "09:15"}).status_code, 409)
        with self.app.app_context():
            distant = db.session.scalar(db.select(Employee).filter_by(user_id=self.ids["Distant"]))
            excluded = db.session.scalar(db.select(Employee).filter_by(user_id=self.ids["Excluded"]))
            self.assertEqual((distant.pickup_location_id, distant.shuttle_route_id), (None, None))
            self.assertEqual((excluded.pickup_location_id, excluded.shuttle_route_id), (self.west, self.old))
            for rid, trip in zip(receipts[0]["routeIds"], compact["routes"]):
                route = db.session.get(ShuttleRoute, rid)
                self.assertEqual(route.destination_location_id, self.campus)
                self.assertEqual(route.stops[-1].name, "Other Campus")
                self.assertEqual(route.effective_capacity, trip["capacity"])

    def test_stale_preview_rejected_before_any_writes(self):
        plan = self.preview()["plans"][0]
        with self.app.app_context(), db.engine.begin() as conn:
            conn.execute(text("UPDATE shuttles SET capacity=1 WHERE id=:id"), {"id": self.bus})
        response = self.post("publish", {**self.payload, "planId": plan["id"]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.count(ShuttleRoute), 1)
        self.assertEqual(self.count(FleetPublication), 0)

    def test_publish_failure_rolls_back_routes_stops_and_assignments(self):
        plan = self.preview()["plans"][0]
        with self.app.app_context(), db.engine.begin() as conn:
            # Force failure at the final insert after route creation and rider assignments.
            conn.execute(text("ALTER TABLE fleet_publications ADD CONSTRAINT fail_test CHECK (false)"))
        failed = self.post("publish", {**self.payload, "planId": plan["id"]})
        self.assertEqual(failed.status_code, 503)
        self.assertIn("error", failed.json)
        self.assertEqual(self.count(ShuttleRoute), 1)
        with self.app.app_context():
            self.assertEqual(db.session.scalar(text("SELECT count(*) FROM route_stops")), 0)
            self.assertEqual(db.session.scalar(text("SELECT count(*) FROM employees WHERE shuttle_route_id IS NOT NULL")), 2)

    def test_existing_service_and_tight_window(self):
        self.payload.update(shuttleIds=[self.bus], earliestPickup="12:00", arriveBy="12:30", arrivalOverrides={})
        plan = self.preview()["plans"][0]
        self.assertEqual(plan["metrics"]["served"], 0)
        self.assertEqual(self.post("publish", {**self.payload, "planId": plan["id"]}).status_code, 409)
        self.payload.update(earliestPickup="11:00", arriveBy="12:15")
        plan = self.preview()["plans"][0]
        self.assertGreater(plan["metrics"]["served"], 0)
        self.assertLessEqual(plan["routes"][0]["arrival"], "12:00")

    def test_reposition_from_previous_trip_consumes_available_time(self):
        # An incumbent trip finishes at our campus. The driver still needs time to
        # get from there to West before carrying that employee back to campus.
        with self.app.app_context(), db.engine.begin() as conn:
            conn.execute(text("""UPDATE shuttle_routes SET departure_time='06:00', arrival_time='08:30',
                                 destination_location_id=:office WHERE id=:id"""),
                         {"office": self.campus, "id": self.old})
        self.payload.update(shuttleIds=[self.bus], employeeIds=[self.ids["West rider"]],
                            earliestPickup="08:30", arriveBy="08:45", arrivalOverrides={})
        self.assertEqual(self.preview()["plans"][0]["metrics"]["served"], 0)
        self.payload["arriveBy"] = "09:30"
        self.assertEqual(self.preview()["plans"][0]["metrics"]["served"], 1)

    def test_reposition_across_midnight_on_repeating_services(self):
        with self.app.app_context(), db.engine.begin() as conn:
            conn.execute(text("""UPDATE shuttle_routes SET departure_time='23:30', arrival_time='23:59',
                                 destination_location_id=:office WHERE id=:id"""),
                         {"office": self.campus, "id": self.old})
        self.payload.update(shuttleIds=[self.bus], employeeIds=[self.ids["West rider"]],
                            earliestPickup="00:00", arriveBy="00:18", arrivalOverrides={})
        self.assertEqual(self.preview()["plans"][0]["metrics"]["served"], 0)
        self.payload["arriveBy"] = "00:50"
        self.assertEqual(self.preview()["plans"][0]["metrics"]["served"], 1)
        with self.app.app_context(), db.engine.begin() as conn:
            conn.execute(text("UPDATE shuttle_routes SET departure_time='00:01', arrival_time='00:30'"))
        self.payload.update(earliestPickup="23:42", arriveBy="23:59")
        self.assertEqual(self.preview()["plans"][0]["metrics"]["served"], 0)

    def test_access_and_invalid_inputs(self):
        url = "/api/admin/fleet-plans/inputs"
        self.assertEqual(self.client(None).get(url).status_code, 401)
        self.assertEqual(self.client("East rider").get(url).status_code, 403)
        self.assertEqual(self.post("publish", self.payload, "East rider").status_code, 403)
        self.assertEqual(self.client().post(url.replace("inputs", "preview"), json=self.payload).status_code, 403)
        for change in ({"employeeIds": []}, {"shuttleIds": [self.bus, self.bus]},
                       {"employeeIds": [self.ids["Admin"]]}, {"destinationId": self.west},
                       {"earliestPickup": "09:30"}, {"seatLimits": {str(self.bus): 4}},
                       {"arrivalOverrides": {"9999": "08:00"}}, {"arriveBy": "24:00"}):
            with self.subTest(change=change):
                self.assertEqual(self.post("preview", {**self.payload, **change}).status_code, 400)
