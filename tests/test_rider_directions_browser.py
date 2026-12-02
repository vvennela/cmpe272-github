"""Chromium acceptance checks for rider directions, with separate offline and live runs.

Install backend/requirements.txt, playwright, and its Chromium binary. From the project root:
  python -m unittest discover -s tests -p test_rider_directions_browser.py -v

FLEET_TEST_DATABASE_URL runs the isolated PostgreSQL/Flask/browser test. The only
test doubles are Google services and the browser Maps SDK. FLEET_CHROMIUM_EXECUTABLE
can select an installed browser. RIDER_DEPLOY_BASE_URL runs read-only deployment smoke
checks against an existing network. Also set RIDER_LIVE_GOOGLE=1 to run the real Google
browser journey (server Places + Routes keys and browser Maps JavaScript access on the
deployment are required). Live tests do not seed or change the deployed database.

The default fixture uses database/example_network.sql and Mountain View Station
(https://www.caltrain.com/station/mountainview). For a different deployed network set
RIDER_STREET_ADDRESS, RIDER_ORIGIN_LAT, RIDER_ORIGIN_LNG and RIDER_EXPECTED_HUB to a
known public street address and an active pickup hub reachable by all four modes.
"""
from datetime import datetime, time, timedelta
from importlib.util import find_spec
import json
import math
import os
import re
import secrets
from pathlib import Path
from threading import Thread
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from werkzeug.serving import make_server

from backend.app import create_app
from backend.database import db
from backend.models import Company, PickupLocation, Shuttle, ShuttleRoute, User
from backend.repositories import route_repository
from fleet_postgres import fleet_database


ADDRESS = "600 W Evelyn Ave, Mountain View, CA 94041"
ORIGIN = {"lat": 37.3947, "lng": -122.0760}
HUB = "Sunnyvale Transit Center"
HUB_POSITION = {"lat": 37.3781, "lng": -122.0307}
MODES = {
    "WALK": ("Walking", "walking"), "BICYCLE": ("Cycling", "bicycling"),
    "TRANSIT": ("Transit", "transit"), "DRIVE": ("Driving", "driving"),
}


def separation_meters(first, second):
    lat1, lat2 = map(math.radians, (first["lat"], second["lat"]))
    dlon = math.radians(first["lng"] - second["lng"])
    a = math.sin((lat1 - lat2) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 12_742_000 * math.asin(math.sqrt(a))


def fixture_route(mode):
    distances = {"WALK": 5410, "BICYCLE": 5725, "TRANSIT": 6060, "DRIVE": 5910}
    polylines = {"WALK": "{sfcF~}ahVzh@k{Bz|@w}C", "BICYCLE": "{sfcF~}ahVr]gbCbhA{vC",
                 "TRANSIT": "{sfcF~}ahV~k@oaDvy@swB", "DRIVE": "{sfcF~}ahVzOcdCzuA_uC"}
    seconds = {"WALK": 4048, "BICYCLE": 1215, "TRANSIT": 601, "DRIVE": 712}
    step = {"travelMode": mode, "navigationInstruction": {"instructions": f"Follow the {MODES[mode][0]} route along Evelyn Avenue."}}
    if mode == "TRANSIT":
        step["transitDetails"] = {
            "transitLine": {"name": "Caltrain"}, "stopDetails": {
                "departureStop": {"name": "Mountain View"}, "arrivalStop": {"name": "Sunnyvale"},
                "departureTime": "2026-10-05T16:00:00Z", "arrivalTime": "2026-10-05T16:10:00Z",
            },
        }
    return {"duration": f"{seconds[mode]}s", "distanceMeters": distances[mode],
            "polyline": {"encodedPolyline": polylines[mode]}, "legs": [{"steps": [step]}]}


class BrowserJourney:
    def launch_page(self):
        from playwright.sync_api import sync_playwright

        playwright = self.enterContext(sync_playwright())
        browser = playwright.chromium.launch(executable_path=os.getenv("FLEET_CHROMIUM_EXECUTABLE"))
        self.addCleanup(browser.close)
        context = browser.new_context(locale="en-US", timezone_id="America/Los_Angeles")
        self.addCleanup(context.close)
        return context.new_page()

    def check_rider_journey(self, page, address, origin, hub):
        from playwright.sync_api import expect

        expect(page.locator("#workspace")).to_have_attribute("aria-busy", "false")
        page.get_by_text("Use address or coordinates instead", exact=True).click()
        page.get_by_label("Street address", exact=True).fill(address)
        with page.expect_response(lambda r: r.url.endswith("/api/map/hubs/nearest")) as lookup:
            page.get_by_role("button", name="Find nearest hub by address").click()
        self.assertEqual(lookup.value.status, 200, lookup.value.text())
        nearest = lookup.value.json()
        self.assertLess(separation_meters(origin, nearest["origin"]), 350, "Geocoded address misses the known street location")
        self.assertTrue(nearest["origin"]["formattedAddress"])
        self.assertEqual(nearest["hub"]["name"], hub)
        self.assertAlmostEqual(nearest["distanceKm"] * 1000, separation_meters(nearest["origin"], nearest["hub"]["position"]), delta=20)
        expect(page.locator("#location-status")).to_contain_text(nearest["origin"]["formattedAddress"])
        expect(page.locator(".hub-card[aria-pressed=true]")).to_contain_text(hub)
        # Turn-by-turn directions hand off to Google Maps for the selected hub.
        link = urlsplit(page.get_by_role("link", name="Directions in Google Maps").get_attribute("href"))
        self.assertEqual(link.hostname, "www.google.com")
        lat, lng = map(float, parse_qs(link.query)["destination"][0].split(","))
        self.assertEqual({"lat": lat, "lng": lng}, nearest["hub"]["position"])


@unittest.skipUnless(find_spec("playwright"), "Install Playwright and Chromium")
class IsolatedRiderBrowserTest(BrowserJourney, unittest.TestCase):
    def setUp(self):
        url = self.enterContext(fleet_database())
        self.app = create_app({"SQLALCHEMY_DATABASE_URI": url, "GOOGLE_MAPS_API_KEY": "fixture",
                               "GOOGLE_MAPS_BROWSER_API_KEY": "fixture", "SECRET_KEY": secrets.token_hex(32),
                               "SESSION_COOKIE_SECURE": False})
        with self.app.app_context():
            self.addCleanup(db.engine.dispose)
        server = make_server("127.0.0.1", 0, self.app, threaded=True)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.page = self.launch_page()
        self.page.route("https://**/*", lambda route: route.abort())
        self.page.route("https://maps.googleapis.com/maps/api/js?**", self.serve_maps_sdk)

    def serve_maps_sdk(self, route):
        query = parse_qs(urlsplit(route.request.url).query)
        self.assertEqual(query["key"], ["fixture"])
        self.assertTrue({"geometry", "marker"} <= set(query["libraries"][0].split(",")))
        callback, = query["callback"]
        script = Path(__file__).with_name("rider_maps_fixture.js").read_text()
        route.fulfill(content_type="text/javascript", body=script + "\nwindow[" + json.dumps(callback) + "]();")

    def test_address_selection_finds_nearest_hub(self):
        from playwright.sync_api import expect

        password = secrets.token_urlsafe(20)
        with self.app.app_context():
            # Closer ineligible locations make choosing the nearest row without filtering fail.
            for name, position, kind, active in (
                ("Closed stop", ORIGIN, "BUS_STOP", False), ("Company office", ORIGIN, "COMPANY", True),
                (HUB, HUB_POSITION, "BUS_STOP", True), ("Berryessa", {"lat": 37.3684, "lng": -121.8746}, "BART", True),
            ):
                db.session.add(PickupLocation(name=name, address=name, type=kind, is_active=active,
                                              latitude=position["lat"], longitude=position["lng"]))
            # Riders only see hubs an active route serves, so both open hubs get a route.
            vehicle = Shuttle(capacity=12, latitude=HUB_POSITION["lat"], longitude=HUB_POSITION["lng"])
            db.session.add(vehicle)
            db.session.flush()
            for index, hub in enumerate(db.session.scalars(db.select(PickupLocation).where(
                    PickupLocation.is_active.is_(True), PickupLocation.type != "COMPANY"))):
                db.session.add(ShuttleRoute(shuttle_id=vehicle.id, pickup_location_id=hub.id, route_type="SHUTTLE",
                                            departure_time=time(6 + 2 * index), arrival_time=time(7 + 2 * index)))
            rider = User(name="Browser Rider", address=ADDRESS, email="browser-rider@example.com", role="EMPLOYEE")
            rider.set_password(password)
            db.session.add(rider)
            db.session.commit()

        def google_response(method, path, *, body, headers):
            self.assertEqual(method, "POST")
            self.assertEqual(headers["X-Goog-Api-Key"], "fixture")
            payload = json.loads(body)
            if path == "/v1/places:searchText":
                self.assertEqual(payload["textQuery"], ADDRESS)
                self.assertIn("places.location", headers["X-Goog-FieldMask"])
                return {"places": [{"formattedAddress": ADDRESS, "location": {"latitude": ORIGIN["lat"], "longitude": ORIGIN["lng"]}}]}
            self.assertEqual(path, "/directions/v2:computeRoutes")
            self.assertEqual(payload["origin"]["location"]["latLng"], {"latitude": ORIGIN["lat"], "longitude": ORIGIN["lng"]})
            self.assertEqual(payload["destination"]["location"]["latLng"], {"latitude": HUB_POSITION["lat"], "longitude": HUB_POSITION["lng"]})
            self.assertIn("routes.legs.steps.transitDetails", headers["X-Goog-FieldMask"])
            mode = payload["travelMode"]
            self.assertEqual("departureTime" in payload, mode == "TRANSIT")
            route = fixture_route(mode)
            if mode == "TRANSIT":
                start = datetime.fromisoformat(payload["departureTime"]) + timedelta(minutes=3)
                route["legs"][0]["steps"][0]["transitDetails"]["stopDetails"].update(
                    departureTime=start.isoformat(), arrivalTime=(start + timedelta(minutes=10)).isoformat())
            return {"routes": [route]}

        connection = self.enterContext(patch("backend.services.google_maps.HTTPSConnection"))
        def respond():
            args, kwargs = connection.return_value.request.call_args
            expected_host = "places.googleapis.com" if args[1] == "/v1/places:searchText" else "routes.googleapis.com"
            self.assertEqual(connection.call_args.args[0], expected_host)
            payload = google_response(*args, **kwargs)
            return Mock(status=200, read=lambda: json.dumps(payload).encode())
        connection.return_value.getresponse.side_effect = respond
        self.page.route("**/api/map/hubs/*/nearby?*", lambda route: route.fulfill(json={"places": []}))
        self.page.goto(self.base + "/")
        expect(self.page.locator("#splash-gate")).to_be_visible()
        expect(self.page.locator("#workspace")).to_have_count(0)
        self.page.get_by_role("link", name="Employee sign in").click()
        self.page.get_by_label("Email").fill("browser-rider@example.com")
        self.page.get_by_label("Password", exact=True).fill(password)
        self.page.locator("#account-submit").click()
        expect(self.page.locator("#workspace")).to_be_visible()
        self.check_rider_journey(self.page, ADDRESS, ORIGIN, HUB)

    def test_signed_in_rider_sees_scheduled_bus_connection_then_provider_outage(self):
        from playwright.sync_api import expect

        password = secrets.token_urlsafe(20)
        with self.app.app_context():
            office = PickupLocation(type="COMPANY", name="Office", address="Office Rd",
                                    latitude=37.368, longitude=-122.029)
            hub = PickupLocation(type="BUS_STOP", name=HUB, address="Evelyn Av",
                                 latitude=HUB_POSITION["lat"], longitude=HUB_POSITION["lng"])
            shuttle = Shuttle(name="Office shuttle", capacity=20, latitude=hub.latitude, longitude=hub.longitude)
            rider = User(name="Test Rider", address=ADDRESS, email="commuter@example.com", role="EMPLOYEE",
                         latitude=ORIGIN["lat"], longitude=ORIGIN["lng"])
            rider.set_password(password)
            db.session.add_all([rider, office, hub, shuttle, Company(id=1, name=office.name, address=office.address,
                                                                     latitude=office.latitude, longitude=office.longitude)])
            db.session.flush()
            route_repository.create_route(name="Office shuttle", shuttle_id=shuttle.id, pickup_location_id=hub.id,
                                          destination_location_id=office.id, departure_time=time(8, 40),
                                          arrival_time=time(8, 55), stops=[{
                                              "name": office.name, "address": office.address, "latitude": office.latitude,
                                              "longitude": office.longitude, "pickup_location_id": office.id}])
            db.session.commit()

        def provider_schedule(host, path, body, fields, result_key, **_options):
            self.assertEqual(body["travelMode"], "TRANSIT")
            self.assertEqual(body["transitPreferences"]["allowedTravelModes"], ["BUS"])
            deadline = datetime.fromisoformat(body["arrivalTime"])
            route = fixture_route("TRANSIT")
            details = route["legs"][0]["steps"][0]["transitDetails"]
            details["transitLine"] = {"name": "VTA 21"}
            details["stopDetails"].update(arrivalTime=(deadline - timedelta(minutes=5)).isoformat(),
                                         departureTime=(deadline - timedelta(minutes=17)).isoformat())
            return [route]

        page = self.page
        page.goto(self.base + "/login")
        page.get_by_label("Email").fill("commuter@example.com")
        page.get_by_label("Password", exact=True).fill(password)
        page.locator("#account-submit").click()
        page.wait_for_url(self.base + "/")
        page.get_by_role("tab", name="My shuttle").click()
        page.get_by_text("Plan a multimodal trip").click()
        for mode in ("WALK", "BART"):
            page.locator(f'input[name="commuteMode"][value="{mode}"]').uncheck()

        google = self.enterContext(patch("backend.services.google_maps.google_post", side_effect=provider_schedule))
        for time_kind, source in (("scheduled", "google_transit_schedule"), ("estimated", "distance_estimate")):
            with self.subTest(time_kind=time_kind):
                if time_kind == "estimated":
                    google.side_effect = OSError("fixture outage")
                with page.expect_response(lambda r: r.url.endswith("/api/commute/plan")) as response:
                    page.get_by_role("button", name="Plan my commute").click()
                self.assertEqual(response.value.status, 200, response.value.text())
                itinerary = response.value.json()["itineraries"][0]
                bus, shuttle = itinerary["legs"]
                self.assertEqual((bus["mode"], bus["timeKind"], bus["source"]), ("BUS", time_kind, source))
                self.assertEqual((bus["destination"]["name"], shuttle["origin"]["name"]), (HUB, HUB))
                wait = datetime.fromisoformat(shuttle["departureAt"]) - datetime.fromisoformat(bus["arrivalAt"])
                self.assertEqual(wait, timedelta(minutes=9 if time_kind == "scheduled" else 4))
                leg = page.locator("#commute-results li").filter(has_text="BUS").first
                expect(leg).to_contain_text("Google transit timetable" if time_kind == "scheduled" else "Distance-based estimate")
                expect(leg).to_contain_text(bus["arrivalTime"])
                expect(page.locator("#commute-results")).to_contain_text(shuttle["departureTime"])
                if time_kind == "scheduled":
                    leg.get_by_text("Directions and transfers").click()
                    expect(leg).to_contain_text("VTA 21 from Mountain View at 08:19 to Sunnyvale at 08:31")
                else:
                    expect(page.locator("#commute-results")).to_contain_text(re.compile("unavailable", re.I))


class DeployedRiderTest(BrowserJourney, unittest.TestCase):
    def setUp(self):
        self.base = os.getenv("RIDER_DEPLOY_BASE_URL", "").rstrip("/")
        if not self.base:
            if os.getenv("RIDER_LIVE_GOOGLE") == "1":
                self.fail("RIDER_LIVE_GOOGLE requires RIDER_DEPLOY_BASE_URL")
            self.skipTest("Set RIDER_DEPLOY_BASE_URL to run deployed checks")
        self.hub = os.getenv("RIDER_EXPECTED_HUB", HUB)
        self.origin = {"lat": float(os.getenv("RIDER_ORIGIN_LAT", ORIGIN["lat"])),
                       "lng": float(os.getenv("RIDER_ORIGIN_LNG", ORIGIN["lng"]))}

    def test_deployed_pickup_network_and_nearest_coordinates(self):
        # A system-wide proxy must not receive local deployment requests.
        local = urlsplit(self.base).hostname in ("127.0.0.1", "::1", "localhost")
        opener = build_opener(ProxyHandler({})) if local else build_opener()

        def read(path, body=None):
            request = Request(self.base + path, data=json.dumps(body).encode() if body else None,
                              headers={"Content-Type": "application/json"})
            with opener.open(request, timeout=15) as response:
                return json.load(response)

        self.assertEqual(read("/healthz")["status"], "ok")
        network = read("/api/map/network")
        expected = [hub for hub in network["hubs"] if hub["name"] == self.hub]
        self.assertEqual(len(expected), 1, "Set RIDER_EXPECTED_HUB to the unique expected deployed pickup hub")
        result = read("/api/map/hubs/nearest", self.origin)
        self.assertEqual(result["hub"]["id"], expected[0]["id"])
        self.assertAlmostEqual(result["distanceKm"] * 1000, separation_meters(self.origin, expected[0]["position"]), delta=20)

    @unittest.skipUnless(os.getenv("RIDER_LIVE_GOOGLE") == "1", "Set RIDER_LIVE_GOOGLE=1 to verify live Google services")
    def test_deployed_real_google_browser_rider_journey(self):
        from playwright.sync_api import expect

        page = self.launch_page()
        page.goto(self.base + "/", wait_until="domcontentloaded")
        self.check_rider_journey(page, os.getenv("RIDER_STREET_ADDRESS", ADDRESS), self.origin, self.hub)
        expect(page.locator("#map .gm-style").first).to_be_visible()
        expect(page.locator("#map-status")).not_to_contain_text("unavailable")
