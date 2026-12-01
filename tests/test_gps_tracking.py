from datetime import datetime, time, timedelta, timezone
import os
import unittest

from sqlalchemy import event, text

from fleet_postgres import fleet_database
from backend.services import admin_service, gps_tracking

from backend.app import create_app
from backend.database import db
from backend.models import PickupLocation, RouteStop, Shuttle, ShuttleRoute, User


class DriverGPSTest(unittest.TestCase):
    def setUp(self):
        url = self.enterContext(fleet_database()) if os.environ.get("FLEET_TEST_DATABASE_URL") else "sqlite://"
        self.app = create_app({"TESTING": True, "SECRET_KEY": "driver-test", "GOOGLE_MAPS_API_KEY": "",
                               "SQLALCHEMY_DATABASE_URI": url, "RATELIMIT_ENABLED": False})
        self.client = self.app.test_client()
        self.start = datetime.now(timezone.utc) - timedelta(seconds=45)
        with self.app.app_context():
            db.create_all()
            self.addCleanup(db.engine.dispose)
            driver = User(name="Driver", role="DRIVER", address="Yard", password_hash="fixture")
            rider = User(name="Rider", role="EMPLOYEE", address="Home", password_hash="fixture")
            shuttle = Shuttle(capacity=8, latitude=37.0, longitude=-122)
            origin = PickupLocation(type="BART", name="Origin", address="Bay", latitude=37, longitude=-122)
            db.session.add_all([driver, rider, shuttle, origin])
            db.session.flush()
            route = ShuttleRoute(shuttle_id=shuttle.id, driver_user_id=driver.id, pickup_location_id=origin.id,
                                 departure_time=time(7), arrival_time=time(8), route_type="SHUTTLE")
            other = ShuttleRoute(shuttle_id=shuttle.id, name="Unassigned route", pickup_location_id=origin.id,
                                 departure_time=time(11), arrival_time=time(12), route_type="SHUTTLE")
            db.session.add_all([route, other])
            db.session.flush()
            for order, lat in [(2, 37.01), (5, 37.02)]:
                db.session.add(RouteStop(shuttle_route_id=route.id, name=str(order), address="Road",
                                         latitude=lat, longitude=-122, stop_order=order))
            db.session.commit()
            self.driver, self.rider = driver.id, rider.id
            self.shuttle, self.route, self.other = shuttle.id, route.id, other.id
        self.sign_in(self.driver)

    def sign_in(self, user_id):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
            session["csrf_token"] = "fixture"

    def post(self, **data):
        payload = {"routeId": self.route, "tripStartedAt": self.start.isoformat(), **data}
        return self.client.post(f"/api/admin/shuttles/{self.shuttle}/position", json=payload,
                                headers={"X-CSRF-Token": "fixture"})

    def fix(self, seconds, lat):
        when = self.start + timedelta(seconds=seconds)
        return self.post(latitude=lat, longitude=-122, observedAt=when.isoformat())

    def state(self):
        with self.app.app_context():
            s = db.session.get(Shuttle, self.shuttle)
            return s.tracking_route_id, s.last_stop_order, s.last_stop_at, s.last_updated_at, float(s.latitude)

    def test_progress_follows_the_next_stop_and_preserves_original_arrival(self):
        self.assertEqual(self.post(action="start").status_code, 200)
        self.assertEqual(self.fix(1, 37.02).status_code, 200)
        self.assertIsNone(self.state()[1])  # Final stop is not the next stop.
        self.fix(2, 37)
        self.assertEqual(self.state()[1], 0)
        self.fix(3, 37.01)
        arrived = self.state()
        self.assertEqual(arrived[1], 2)
        self.fix(4, 37.01)
        self.assertEqual(self.state()[2], arrived[2])
        self.assertGreater(self.state()[3], arrived[3])
        self.fix(5, 37.02)
        self.assertEqual(self.state()[1], 5)

    def test_recovers_at_unique_later_station_after_missed_gps(self):
        self.post(action="start")
        self.fix(1, 37)
        self.fix(5, 37.02)
        self.assertEqual(self.state()[1], 5)

    def add_hub(self, latitude):
        with self.app.app_context():
            hub = PickupLocation(type="BUS_STOP", name="Transfer", address="Road", latitude=latitude, longitude=-122)
            db.session.add(hub)
            db.session.commit()
            return hub.id

    def test_rider_eta_recovers_when_driver_starts_sharing_after_origin(self):
        last_id = self.add_hub(37.02)
        with self.app.app_context():
            route = db.session.get(ShuttleRoute, self.route)
            route.stops[-1].pickup_location_id = last_id
            db.session.commit()
        eta = f"/api/map/routes/{self.route}/eta"
        self.post(action="start")
        self.fix(1, 37.005)
        self.fix(2, 37.01)
        self.assertEqual(self.client.get(eta).json["status"], "passed")
        destination = self.client.get(eta, query_string={"hubId": last_id}).json
        self.assertEqual(destination["status"], "live")
        self.assertEqual([stop["hubId"] for stop in destination["remainingStops"]], [str(last_id)])
        self.fix(3, 37.02)
        self.assertEqual(self.client.get(eta, query_string={"hubId": last_id}).json["status"], "arrived")

    def test_midroute_start_recognizes_first_hub_and_advances_after_road_fixes(self):
        self.post(action="start")
        self.fix(1, 37.01)
        self.assertEqual(self.state()[1], 2)
        self.fix(2, 37.011)
        self.fix(3, 37.018)
        self.fix(4, 37.02)
        self.assertEqual(self.state()[1], 5)

    def test_gps_and_rider_map_follow_a_relocated_hub(self):
        hub_id = self.add_hub(37.01)
        with self.app.app_context():
            admin_service.update_route(self.route, {"stops": [{"pickupLocationId": hub_id}]})
            admin_service.update_location(hub_id, {"name": "New platform", "latitude": 37.025, "longitude": -122})
        route = next(r for r in self.client.get("/api/map/network").json["routes"] if r["id"] == str(self.route))
        self.assertEqual(route["stops"][0]["position"], {"lat": 37.025, "lng": -122})
        eta = f"/api/map/routes/{self.route}/eta?hubId={hub_id}"
        self.post(action="start")
        self.fix(1, 37)
        self.fix(2, 37.01)
        self.assertEqual(self.client.get(eta).json["remainingStops"], [{"hubId": str(hub_id), "name": "New platform"}])
        self.fix(3, 37.025)
        self.assertEqual(self.client.get(eta).json["status"], "arrived")

    @unittest.skipUnless(os.getenv("FLEET_TEST_DATABASE_URL"), "Requires separate PostgreSQL transactions")
    def test_eta_does_not_mix_stop_edits_with_an_earlier_trips_gps(self):
        hub_id = self.add_hub(37.01)
        self.post(action="start")
        self.fix(1, 37)
        eta = f"/api/map/routes/{self.route}/eta?hubId={hub_id}"
        with self.app.app_context():
            engine = db.engine

        def edit_after_vehicle_read(conn, cursor, statement, parameters, context, executemany):
            columns = {column[0] for column in cursor.description or ()}
            if {"route_id", "tracking_route_id"}.issubset(columns):
                with self.app.app_context():
                    admin_service.update_route(self.route, {"stops": [{"pickupLocationId": hub_id}]})

        event.listen(engine, "after_cursor_execute", edit_after_vehicle_read)
        try:
            self.assertEqual(self.client.get(eta).status_code, 404)
        finally:
            event.remove(engine, "after_cursor_execute", edit_after_vehicle_read)
        self.assertEqual(self.client.get(eta).json["status"], "unavailable")

    def test_late_start_at_a_repeated_station_is_ambiguous(self):
        with self.app.app_context():
            route = db.session.get(ShuttleRoute, self.route)
            route.stops[1].latitude = route.stops[0].latitude
            db.session.commit()
        self.post(action="start")
        self.fix(1, 37.005)
        self.fix(2, 37.01)
        self.assertIsNone(self.state()[1])

    def test_colocated_stops_require_a_new_visit(self):
        with self.app.app_context():
            route = db.session.get(ShuttleRoute, self.route)
            route.stops[0].latitude = 37
            db.session.commit()
        self.post(action="start")
        self.fix(1, 37)
        self.fix(2, 37)
        self.assertEqual(self.state()[1], 0)
        self.fix(3, 37.003)
        self.fix(4, 37)
        self.assertEqual(self.state()[1], 2)

    def test_retries_and_old_trip_cannot_move_or_restore_shuttle(self):
        self.post(action="start")
        self.fix(5, 37)
        recorded = self.state()
        self.post(action="start")
        self.fix(4, 37.02)
        self.fix(5, 37.02)
        self.assertEqual(self.state(), recorded)
        self.assertEqual(self.post(action="stop").status_code, 200)
        self.assertEqual(self.post(action="stop").status_code, 200)
        self.assertEqual(self.state()[:4], (None, None, None, None))
        self.assertEqual(self.post(action="start").status_code, 409)
        self.assertEqual(self.fix(6, 37.02).status_code, 409)
        new_start = (self.start + timedelta(seconds=15)).isoformat()
        self.assertEqual(self.post(action="start", tripStartedAt=new_start).status_code, 200)
        self.assertEqual(self.post(action="stop").status_code, 409)
        self.assertEqual(self.state()[:4], (self.route, None, None, None))

    def test_permissions_and_timestamp_validation(self):
        page = self.client.get("/driver/tracking")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b"Unassigned route", page.data)
        self.assertEqual(self.post(action="start", routeId=self.other).status_code, 403)
        path = f"/api/admin/shuttles/{self.shuttle}/position"
        self.assertEqual(self.client.post(path, json={"action": "start"}).status_code, 403)
        self.assertEqual(self.post(action="start", tripStartedAt="yesterday").status_code, 400)
        self.post(action="start")
        self.assertEqual(self.fix(1000, 37).status_code, 400)
        self.assertEqual(self.fix(-1, 37).status_code, 409)
        self.assertEqual(self.state()[:4], (self.route, None, None, None))
        self.assertEqual(self.client.post(path, json={"latitude": 37, "longitude": -121},
                                          headers={"X-CSRF-Token": "fixture"}).status_code, 409)
        self.sign_in(self.rider)
        self.assertEqual(self.post(action="start").status_code, 403)
        self.assertEqual(self.client.get("/driver/tracking").status_code, 403)

    @unittest.skipUnless(os.getenv("FLEET_TEST_DATABASE_URL"), "Requires PostgreSQL transaction locks")
    def test_trip_start_excludes_admin_edits_until_commit(self):
        body = {"routeId": self.route, "tripStartedAt": self.start.isoformat(), "action": "start"}
        with self.app.app_context():
            gps_tracking.update_position(self.shuttle, body, db.session.get(User, self.driver))
            with db.engine.connect() as other:
                # Other GPS writers can proceed, but dispatch cannot read its edit snapshot yet.
                self.assertTrue(other.scalar(text("SELECT pg_try_advisory_xact_lock_shared(272, 1)")))
                self.assertFalse(other.scalar(text("SELECT pg_try_advisory_xact_lock(272, 1)")))
                db.session.commit()
                self.assertTrue(other.scalar(text("SELECT pg_try_advisory_xact_lock(272, 1)")))

    def test_admin_changing_driver_ends_old_trip(self):
        self.post(action="start")
        self.fix(1, 37)
        with self.app.app_context():
            admin = User(name="Admin", role="ADMIN", address="Office", password_hash="fixture")
            db.session.add(admin)
            db.session.commit()
            self.sign_in(admin.id)
        response = self.client.patch(f"/api/admin/routes/{self.route}", json={"driverUserId": None},
                                     headers={"X-CSRF-Token": "fixture"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.state()[:4], (None, None, None, None))
        self.sign_in(self.driver)
        self.assertEqual(self.fix(2, 37.01).status_code, 403)

    def test_one_active_trip_per_shuttle(self):
        self.post(action="start")
        next_start = (self.start + timedelta(seconds=1)).isoformat()
        self.assertEqual(self.post(action="start", tripStartedAt=next_start).status_code, 409)
        self.assertEqual(self.fix(2, 37).status_code, 200)

    def test_stop_delivered_before_start_cancels_only_that_trip(self):
        self.assertEqual(self.post(action="stop").status_code, 200)
        self.assertEqual(self.post(action="start").status_code, 409)
        self.assertEqual(self.fix(1, 37).status_code, 409)
        self.assertEqual(self.state()[:4], (None, None, None, None))

        self.start += timedelta(seconds=5)
        self.assertEqual(self.post(action="start").status_code, 200)
        self.assertEqual(self.fix(1, 37).status_code, 200)
        recorded = self.state()
        other = (self.start + timedelta(seconds=1)).isoformat()
        self.assertEqual(self.post(action="stop", tripStartedAt=other).status_code, 409)
        self.assertEqual(self.state(), recorded)
