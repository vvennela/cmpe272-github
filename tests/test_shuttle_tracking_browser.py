"""GPS acceptance on Chromium, Flask and an isolated PostgreSQL schema.

Set FLEET_TEST_DATABASE_URL and install Playwright with Chromium. An existing
browser can be selected with FLEET_CHROMIUM_EXECUTABLE. From the project root:
    python tests/test_shuttle_tracking_browser.py

To also check a deployment, set TRACKING_DEPLOY_BASE_URL to its base URL. The
deployment check verifies public schedules, pickup ETA, and signed-out fleet access.
Set TRACKING_DEPLOY_DEMO_RIDER=1 for the assigned vehicle check on a local demo.
"""
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import secrets
import sys
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, build_opener
from zoneinfo import ZoneInfo

from werkzeug.serving import make_server

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app import create_app
from backend.database import db
from backend.models import Employee, PickupLocation, Shuttle, User
from backend.repositories import route_repository
from backend.services import demo_motion
from fleet_postgres import fleet_database


ORIGIN = (37.35, -122.02)
TRANSFER = (37.38, -122.02)
TARGET = (37.38, -121.99)
OFFICE = (37.39, -121.97)


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def gps(point):
    return {"latitude": point[0], "longitude": point[1], "accuracy": 5}


def seed_trip(app, password):
    # This shuttle is already late, so its ETA must change with progress.
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    with app.app_context():
        driver = User(name="Test Driver", email="driver@example.com", role="DRIVER", address="Test office")
        driver.set_password(password)
        shuttle = Shuttle(name="Tracking test shuttle", capacity=12, latitude=ORIGIN[0], longitude=ORIGIN[1])
        db.session.add_all([driver, shuttle])
        stops = []
        for name, coords, kind in (("Origin", ORIGIN, "BUS_STOP"), ("Transfer", TRANSFER, "BUS_STOP"),
                                   ("Rider pickup", TARGET, "BUS_STOP"), ("Office", OFFICE, "COMPANY")):
            stop = PickupLocation(name=name, address=name, type=kind, latitude=coords[0], longitude=coords[1])
            stops.append(stop)
            db.session.add(stop)
        db.session.flush()
        scheduled = now - timedelta(minutes=10)
        route = route_repository.create_route(
            name="Office loop", shuttle_id=shuttle.id, driver_user_id=driver.id,
            pickup_location_id=stops[0].id, destination_location_id=stops[-1].id,
            departure_time=(now - timedelta(minutes=25)).time(), arrival_time=(now + timedelta(minutes=10)).time(),
            stops=[{"pickup_location_id": stop.id, "name": stop.name, "address": stop.address,
                    "latitude": stop.latitude, "longitude": stop.longitude,
                    "arrival_time": when.time(), "departure_time": (when + timedelta(minutes=1)).time()}
                   for stop, when in zip(stops[1:], (now - timedelta(minutes=18), scheduled, now + timedelta(minutes=10)))],
        )
        db.session.commit()
        return shuttle.id, route.id, stops[2].id, scheduled


@unittest.skipUnless(find_spec("playwright"), "Install Playwright and Chromium")
class TrackingBrowserTest(unittest.TestCase):
    def setUp(self):
        from playwright.sync_api import sync_playwright
        url = self.enterContext(fleet_database())
        self.password = secrets.token_urlsafe()
        self.app = create_app({"SQLALCHEMY_DATABASE_URI": url, "SECRET_KEY": secrets.token_hex(32),
                               "GOOGLE_MAPS_API_KEY": "", "GOOGLE_MAPS_BROWSER_API_KEY": "fixture",
                               "SESSION_COOKIE_SECURE": False})
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
        self.shuttle, self.route, self.hub, self.scheduled = seed_trip(self.app, self.password)
        self.position_path = f"/api/admin/shuttles/{self.shuttle}/position"
        self.eta_path = f"/api/map/routes/{self.route}/eta"

        server = make_server("127.0.0.1", 0, self.app, threaded=True)
        self.base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)

        playwright = self.enterContext(sync_playwright())
        browser = playwright.chromium.launch(executable_path=os.environ.get("FLEET_CHROMIUM_EXECUTABLE"))
        self.addCleanup(browser.close)
        self.device = browser.new_context(permissions=["geolocation"], geolocation=gps(ORIGIN))
        self.addCleanup(self.device.close)
        self.device.route("https://**/*", lambda route: route.abort())
        self.driver = self.device.new_page()
        passenger = browser.new_context()
        self.addCleanup(passenger.close)
        passenger.route("https://**/*", lambda route: route.abort())
        sdk = Path(__file__).with_name("rider_maps_fixture.js").read_text()
        passenger.add_init_script(script=sdk + """
            window.testMarkers = [];
            google.maps.marker.AdvancedMarkerElement = class {
              constructor(options) {
                const marker = Object.assign(document.createElement('span'), options);
                window.testMarkers.push(marker);
                return marker;
              }
            };
        """)
        self.rider = passenger.new_page()
        self.rider.clock.install()
        self.row = self.rider.locator(f'#shuttle-tracking [data-route-id="{self.route}"]')

    def sign_in(self, page, email):
        page.goto(self.base + "/login")
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password", exact=True).fill(self.password)
        page.locator("#account-submit").click()
        page.wait_for_url(self.base + "/")

    def sign_in_rider(self):
        with self.app.app_context():
            existing = db.session.scalar(db.select(User).where(User.email == "rider@example.com"))
            if existing is None:
                rider = User(name="Test Rider", email="rider@example.com", role="EMPLOYEE", address="Home")
                rider.set_password(self.password)
                db.session.add(rider)
                db.session.flush()
                db.session.add(Employee(user_id=rider.id, shuttle_route_id=self.route, pickup_location_id=self.hub))
                db.session.commit()
        self.sign_in(self.rider, "rider@example.com")
        self.rider.goto(f"{self.base}/?hub={self.hub}")

    def sign_in_driver(self):
        self.sign_in(self.driver, "driver@example.com")
        self.driver.goto(self.base + "/driver/tracking")
        self.driver.locator("#tracking-route").select_option(str(self.route))

    def send_fix(self, coords, start=False):
        def matches(response):
            if urlsplit(response.url).path != self.position_path:
                return False
            body = response.request.post_data_json or {}
            return body.get("latitude") == coords[0] and body.get("longitude") == coords[1]
        if start:
            self.driver.locator("#tracking-start").click()
            self.driver.locator("#tracking-stop:enabled").wait_for()
        with self.driver.expect_response(matches) as posted:
            self.device.set_geolocation(gps(coords))
        self.assertEqual(posted.value.status, 200, posted.value.text())

    def poll(self, eta=False):
        # Advance the rider's timer, leaving device GPS and the server clock real.
        path = self.eta_path if eta else "/api/map/shuttles"
        with self.rider.expect_response(lambda r: urlsplit(r.url).path == path) as response:
            self.rider.clock.fast_forward(11000)
        self.assertTrue(response.value.ok, response.value.text())
        return response.value.json()

    def check_marker(self, coords):
        self.rider.wait_for_function("""([id, expected]) => {
          const markers = window.testMarkers.filter(m => m.map && m.title.startsWith('Shuttle ' + id));
          if (!expected) return markers.length === 0;
          return markers.length === 1 && markers[0].position.lat === expected[0]
                 && markers[0].position.lng === expected[1];
        }""", arg=[self.shuttle, coords])

    def check_live_eta(self):
        from playwright.sync_api import expect
        estimate = self.poll(eta=True)
        self.assertEqual(str(estimate["hubId"]), str(self.hub))
        self.assertEqual(estimate["source"], "distance_estimate")
        self.assertEqual(estimate["status"], "live")
        stamp = self.row.locator(".tracking-position time")
        expect(stamp).to_be_visible()
        self.assertEqual(parse_time(stamp.get_attribute("datetime")), parse_time(estimate["updatedAt"]))
        arrival = self.row.locator(".tracking-eta time")
        expect(arrival).to_be_visible()
        expect(arrival).to_have_attribute("datetime", estimate["arrivalAt"])
        return estimate

    def test_demo_rider_sees_first_stop_approach(self):
        from playwright.sync_api import expect

        now = datetime.now(timezone.utc)
        self.app.config["DEMO_MODE"] = True
        self.app.config["DEMO_ACCOUNTS"] = {"rider": "approach@example.com"}
        self.app.test_client().get("/demo/rider")
        with self.app.app_context():
            employee = db.session.scalar(db.select(Employee).join(User).where(User.email == "approach@example.com"))
            route = route_repository.get_route(self.route)
            employee.pickup_location_id = route.pickup_location_id
            employee.shuttle_route_id = route.id
            db.session.commit()

        tick = demo_motion.tick
        with patch.object(demo_motion, "tick", side_effect=lambda: tick(now)):
            self.rider.goto(self.base + "/demo/rider")
            self.rider.get_by_role("tab", name="My shuttle").click()
            headline = self.rider.locator(".my-shuttle-eta")
            expect(headline).to_contain_text(re.compile(r"Arrives at Origin in [78] min"))
            first = headline.inner_text()
            before = self.rider.request.get(self.base + "/api/map/shuttles").json()["shuttles"][0]
            now += timedelta(minutes=1)
            with self.rider.expect_response(lambda r: r.url.endswith("/my-shuttle")):
                self.rider.clock.fast_forward(60000)
            expect(headline).not_to_have_text(first)
            later = headline.inner_text()
            minutes = lambda message: int(re.search(r"in (\d+) min", message)[1])
            self.assertEqual(minutes(first) - minutes(later), 1)
            self.assertEqual(first.split(" · ")[-1], later.split(" · ")[-1])
            after = self.rider.request.get(self.base + "/api/map/shuttles").json()["shuttles"][0]
            self.assertNotEqual(before["position"], after["position"])

    def test_route_path_recovers_without_reloading(self):
        from werkzeug.exceptions import GatewayTimeout

        available = False
        encoded = "{sfcF~}ahVzOcdCzuA_uC"

        def maps_fixture(path, body):
            if not available:
                raise GatewayTimeout()
            return [{"polyline": {"encodedPolyline": encoded}}]

        self.app.config["MAPS_REQUEST_FIXTURE"] = maps_fixture
        self.sign_in_rider()
        self.rider.wait_for_load_state("networkidle")
        self.assertEqual(self.rider.evaluate("window.testDirectionsPaths"), [])
        available = True
        with self.rider.expect_response(lambda r: urlsplit(r.url).path.endswith("/path")) as retry:
            self.rider.clock.fast_forward(21000)
        self.assertEqual(retry.value.json()["path"], encoded)
        self.rider.wait_for_function("p => window.testDirectionsPaths.includes(p)", arg=encoded)

    def test_assigned_rider_alert_clears_after_pickup(self):
        from playwright.sync_api import expect
        with self.app.app_context():
            rider = User(name="Test Rider", email="rider@example.com", role="EMPLOYEE", address="Home")
            rider.set_password(self.password)
            db.session.add(rider)
            db.session.flush()
            db.session.add(Employee(user_id=rider.id, shuttle_route_id=self.route, pickup_location_id=self.hub))
            db.session.commit()
        self.sign_in(self.rider, "rider@example.com")
        self.rider.goto(f"{self.base}/?hub={self.hub}")
        alert = self.rider.locator("#arrival-alert")
        self.sign_in_driver()
        self.send_fix(ORIGIN, start=True)

        near_hub = (TARGET[0], TARGET[1] - 0.002)
        self.send_fix(near_hub)
        detour = self.check_live_eta()
        self.assertEqual(detour["remainingStops"][0]["name"], "Transfer")
        expect(alert).to_be_hidden()

        self.send_fix(TRANSFER)
        self.send_fix(near_hub)
        self.check_live_eta()
        expect(alert).to_contain_text("Estimated arrival in 1 min")
        self.send_fix(TARGET)
        self.poll()
        expect(self.row).to_contain_text("At this pickup hub")
        expect(alert).to_contain_text("is at Rider pickup")
        self.send_fix((TARGET[0] + 0.002, TARGET[1]))
        self.poll()
        expect(self.row).to_contain_text("Already passed this pickup hub")
        expect(alert).to_be_hidden()

    def test_driver_retries_after_losing_the_start_response(self):
        from playwright.sync_api import expect
        self.sign_in_rider()
        self.sign_in_driver()
        self.device.set_geolocation(gps(TRANSFER))
        starts = []

        def lose_response(route):
            response = route.fetch()
            starts.append((route.request.post_data_json, response.status))
            route.abort()

        self.driver.route("**" + self.position_path, lose_response, times=1)
        start = self.driver.locator("#tracking-start")
        start.click()
        expect(self.driver.locator("#tracking-status")).to_contain_text("Start sharing to retry")
        expect(self.driver.locator("#tracking-stop")).to_be_enabled()
        expect(self.driver.locator("#tracking-route")).to_be_disabled()
        self.assertEqual(starts[0][1], 200)
        with self.driver.expect_response(lambda r: urlsplit(r.url).path == self.position_path
                                         and r.request.post_data_json.get("action") == "start") as retry:
            start.click()
        self.assertTrue(retry.value.ok)
        self.assertEqual(retry.value.request.post_data_json, starts[0][0])
        self.send_fix(TRANSFER)
        self.poll()
        self.check_marker(TRANSFER)
        self.send_fix((37.38, -122.005))  # Between the transfer stop and the selected pickup.
        self.send_fix(TARGET)
        self.poll()
        expect(self.row).to_contain_text(re.compile("at this pickup hub", re.I))
        self.check_marker(TARGET)

    def test_driver_gps_updates_selected_hub_eta_and_marker(self):
        from playwright.sync_api import expect
        self.sign_in_rider()
        expect(self.row).to_contain_text(re.compile("position unavailable", re.I))
        self.check_marker(None)
        self.sign_in_driver()
        self.send_fix(ORIGIN, start=True)
        initial = self.check_live_eta()
        self.check_marker(ORIGIN)
        self.assertEqual([stop["name"] for stop in initial["remainingStops"]], ["Transfer", "Rider pickup"])
        self.assertGreater(parse_time(initial["arrivalAt"]), self.scheduled)

        self.send_fix(TRANSFER)
        closer = self.check_live_eta()
        self.check_marker(TRANSFER)
        self.assertEqual([stop["name"] for stop in closer["remainingStops"]], ["Rider pickup"])
        self.assertLess(parse_time(closer["arrivalAt"]), parse_time(initial["arrivalAt"]))

        # Advance read-side time while the vehicle stays at Transfer past its boarding dwell.
        fix_time = parse_time(closer["updatedAt"])
        with patch("backend.routes.maps.datetime", wraps=datetime) as clock:
            clock.now.return_value = fix_time + timedelta(seconds=90)
            delayed = self.check_live_eta()
            self.check_marker(TRANSFER)
            self.assertEqual(delayed["updatedAt"], closer["updatedAt"])
            self.assertGreater(parse_time(delayed["arrivalAt"]) - parse_time(closer["arrivalAt"]), timedelta(seconds=20))

            clock.now.return_value = fix_time + timedelta(minutes=3)
            self.poll()
            expect(self.row).to_contain_text(re.compile("stale", re.I))
            expect(self.row.locator(".tracking-eta time")).to_have_count(0)

        self.send_fix(TARGET)
        self.poll()
        expect(self.row).to_contain_text(re.compile("at this pickup hub", re.I))
        self.check_marker(TARGET)
        self.send_fix(OFFICE)
        self.poll()
        expect(self.row).to_contain_text(re.compile("passed this pickup hub", re.I))
        with self.driver.expect_response(lambda r: urlsplit(r.url).path == self.position_path
                                         and r.request.post_data_json.get("action") == "stop") as stopped:
            self.driver.locator("#tracking-stop").click()
        self.assertTrue(stopped.value.ok)
        self.poll()
        expect(self.row).to_contain_text(re.compile("position unavailable", re.I))
        self.check_marker(None)


@unittest.skipUnless(os.environ.get("TRACKING_DEPLOY_BASE_URL"), "Set TRACKING_DEPLOY_BASE_URL for deployment smoke")
class TrackingDeploymentTest(unittest.TestCase):
    def test_tracking_reads_on_deployed_network(self):
        base = os.environ["TRACKING_DEPLOY_BASE_URL"].rstrip("/")
        local = urlsplit(base).hostname in ("localhost", "127.0.0.1", "::1")
        cookies = HTTPCookieProcessor(CookieJar())
        opener = build_opener(ProxyHandler({}), cookies) if local else build_opener(cookies)

        def read(path):
            with opener.open(base + path, timeout=15) as response:
                return json.load(response)

        self.assertEqual(read("/healthz")["status"], "ok")
        routes = read("/api/map/network")["routes"]
        self.assertTrue(routes, "Use a deployment with an active route to check tracking")
        route = routes[0]
        with self.assertRaises(HTTPError) as denied:
            read("/api/map/shuttles")
        self.assertEqual(denied.exception.code, 401)
        denied.exception.close()
        if local and os.environ.get("TRACKING_DEPLOY_DEMO_RIDER") == "1":
            with opener.open(base + "/demo/rider", timeout=15) as signed_in:
                self.assertEqual(signed_in.status, 200)
            assigned = read("/api/employee/my-shuttle")
            self.assertTrue(assigned["assigned"])
            route = next(r for r in routes if r["id"] == str(assigned["route"]["id"]))
            vehicles = read("/api/map/shuttles")["shuttles"]
            self.assertEqual([v["id"] for v in vehicles], [route["shuttleId"]])
            vehicle = vehicles[0]
            self.assertIn(vehicle["status"], ("live", "stale", "unavailable"))
            if vehicle["status"] != "unavailable":
                self.assertIsNotNone(parse_time(vehicle["updatedAt"]).utcoffset())
                self.assertTrue(-90 <= vehicle["position"]["lat"] <= 90)
                self.assertTrue(-180 <= vehicle["position"]["lng"] <= 180)
        eta = read(f"/api/map/routes/{route['id']}/eta?hubId={route['hubId']}")
        self.assertEqual(str(eta["hubId"]), route["hubId"])
        self.assertIn(eta["status"], ("live", "stale", "unavailable", "arrived", "passed"))
        if eta["status"] == "live":
            self.assertIsNotNone(parse_time(eta["arrivalAt"]).utcoffset())


if __name__ == "__main__":
    classes = [TrackingBrowserTest]
    if os.environ.get("TRACKING_DEPLOY_BASE_URL"):
        classes.append(TrackingDeploymentTest)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case) for case in classes)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and not result.skipped else 1)
