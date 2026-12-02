"""BART schedule contract and optional Chromium acceptance against two official BART sources."""
import csv
from datetime import date, datetime, time, timedelta
from io import BytesIO, TextIOWrapper
import json
import os
import re
import secrets
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

from werkzeug.serving import make_server

from backend.app import create_app
from backend.database import db
from backend.models import Company, PickupLocation, Shuttle, User
from backend.repositories import route_repository
from backend.services.commute_planner.transfer_validator import PACIFIC
from backend.services.integrations import bart_adapter as bart
from fleet_postgres import fleet_database
from test_rider_directions_browser import BrowserJourney


class BartScheduleTest(unittest.TestCase):
    def test_arrival_date_and_midnight_cutoff(self):
        trip = {"@origin": "ROCK", "@destination": "BERY", "@origTimeDate": "10/05/2026",
                "@origTimeMin": "11:12 PM", "@destTimeDate": "10/06/2026", "@destTimeMin": "12:16 AM"}
        stations = [next(s for s in bart.BART_STATIONS if s.code == code) for code in ("ROCK", "BERY")]
        with patch.dict(os.environ, BART_API_KEY="fixture"), patch.object(bart, "HTTPSConnection") as https:
            connection = https.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({"root": {"schedule": {"request": {"trip": trip}}}})
            def search(clock, mode="arrive_by"):
                return bart.get_bart_trip(*stations, target_time=clock, time_mode=mode, service_date=date(2026, 10, 6))
            result = search(time(0, 20))
            self.assertTrue(result["isScheduled"])
            self.assertEqual((result["departureDate"], result["arrivalDate"], result["durationMinutes"]),
                             ("2026-10-05", "2026-10-06", 64))
            query = parse_qs(urlsplit(connection.request.call_args.args[1]).query)
            self.assertEqual((query["cmd"], query["date"], query["time"]), (["arrive"], ["10/06/2026"], ["12:20 AM"]))
            self.assertIsNone(search(time(0, 10)))
            self.assertIsNone(search(time(0, 10), "depart_at"))
            self.assertIn("cmd=depart", connection.request.call_args.args[1])
            response.read.return_value = '{"root":{"schedule":{"request":{"trip":[]}}}}'
            self.assertIsNone(search(time(0, 20)))
            response.status = 503
            estimate = search(time(0, 20))
            self.assertFalse(estimate["isScheduled"])
            self.assertIn("estimates", estimate["warning"])


def check_gtfs(test, service_day, train_legs):
    """Independently match each train to a single active GTFS trip, in station order."""
    req = Request("https://www.bart.gov/dev/schedules/google_transit.zip", headers={"User-Agent": "ShuttleScope schedule test"})
    with urlopen(req, timeout=30) as resp, ZipFile(BytesIO(resp.read())) as feed:
        def rows(name):
            with feed.open(name + ".txt") as stream:
                yield from csv.DictReader(TextIOWrapper(stream, encoding="utf-8-sig"))
        ymd = service_day.strftime("%Y%m%d")
        weekday = service_day.strftime("%A").lower()
        services = {r["service_id"] for r in rows("calendar") if r[weekday] == "1" and r["start_date"] <= ymd <= r["end_date"]}
        for row in rows("calendar_dates"):
            if row["date"] == ymd:
                (services.add if row["exception_type"] == "1" else services.discard)(row["service_id"])
        trips = {r["trip_id"] for r in rows("trips") if r["service_id"] in services}
        parents = {r["stop_id"]: r["parent_station"] or r["stop_id"] for r in rows("stops")}
        origins = [set() for _ in train_legs]
        matched = set()
        for row in rows("stop_times"):
            trip = row["trip_id"]
            if trip not in trips:
                continue
            stop = parents.get(row["stop_id"])
            seq = int(row["stop_sequence"])
            for i, (start, depart, end, arrive) in enumerate(train_legs):
                if stop == start and row["departure_time"][:-3].zfill(5) == depart:
                    origins[i].add((trip, seq))
                if stop == end and row["arrival_time"][:-3].zfill(5) == arrive:
                    if any(t == trip and n < seq for t, n in origins[i]):
                        matched.add(i)
        test.assertEqual(matched, set(range(len(train_legs))), f"Unmatched BART timetable legs: {train_legs}")


@unittest.skipUnless(os.getenv("RIDER_LIVE_BART") == "1", "Set RIDER_LIVE_BART=1 for the public BART timetable check")
class LiveBartBrowserTest(BrowserJourney, unittest.TestCase):
    def test_rockridge_to_berryessa_shuttle(self):
        """Check a train change and the final walk to a configured shuttle using current agency data."""
        from playwright.sync_api import expect

        # BART publishes this example key for testing at api.bart.gov/docs/overview/examples.aspx.
        self.enterContext(patch.dict(os.environ, BART_API_KEY=os.getenv("BART_API_KEY") or "MW9S-E7SL-26DU-VV8V"))
        url = self.enterContext(fleet_database())
        app = create_app({"SQLALCHEMY_DATABASE_URI": url, "GOOGLE_MAPS_API_KEY": "", "GOOGLE_MAPS_BROWSER_API_KEY": "",
                          "SECRET_KEY": secrets.token_urlsafe(), "SESSION_COOKIE_SECURE": False})
        password = secrets.token_urlsafe()
        with app.app_context():
            self.addCleanup(db.engine.dispose)
            hub = PickupLocation(type="BART", name="Berryessa shuttle bay", address="Berryessa Station",
                                 latitude=37.3680, longitude=-121.8744)
            office = PickupLocation(type="COMPANY", name="Office", address="San Jose", latitude=37.34, longitude=-121.89)
            bus = Shuttle(name="Test shuttle", capacity=10, latitude=hub.latitude, longitude=hub.longitude)
            rider = User(name="Test rider", email="bart@example.com", role="EMPLOYEE", address="Rockridge Station",
                         latitude=37.8447, longitude=-122.2513)
            rider.set_password(password)
            db.session.add_all([hub, office, rider, bus, Company(id=1, name=office.name, address=office.address,
                                                                 latitude=office.latitude, longitude=office.longitude)])
            db.session.flush()
            route_repository.create_route(name="Office shuttle", shuttle_id=bus.id, pickup_location_id=hub.id,
                                          destination_location_id=office.id, departure_time=time(8, 40),
                                          arrival_time=time(8, 58), stops=[{"pickup_location_id": office.id,
                                              "name": office.name, "address": office.address, "latitude": office.latitude,
                                              "longitude": office.longitude}])
            db.session.commit()

        server = make_server("127.0.0.1", 0, app, threaded=True)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        page = self.launch_page()
        page.goto(base + "/login")
        page.get_by_label("Email").fill("bart@example.com")
        page.get_by_label("Password", exact=True).fill(password)
        page.locator("#account-submit").click()
        page.wait_for_url(base + "/")
        day = datetime.now(PACIFIC).date()
        while day.weekday() >= 5:
            day += timedelta(days=1)
        page.get_by_role("tab", name="My shuttle").click()
        page.get_by_text("Plan a multimodal trip").click()
        page.locator("#commute-service-date").fill(day.isoformat())
        page.locator('input[value="BUS"]').uncheck()
        with page.expect_response(lambda r: r.url.endswith("/api/commute/plan"), timeout=60000) as response:
            page.get_by_role("button", name="Plan my commute").click()
        self.assertTrue(response.value.ok)
        plans = response.value.json()["itineraries"]
        legs = next(it["legs"] for it in plans if any(l["mode"] == "BART" and l["origin"]["code"] == "ROCK" for l in it["legs"]))
        rail, walk, shuttle = legs[-3:]
        self.assertEqual((rail["source"], rail["timeKind"], walk["destination"]["name"], shuttle["departureTime"]),
                         ("bart_api", "scheduled", "Berryessa shuttle bay", "08:40"))
        self.assertEqual(walk["departureAt"], rail["arrivalAt"])
        hub_arrival = datetime.fromisoformat(walk["arrivalAt"])
        self.assertEqual((hub_arrival - datetime.fromisoformat(walk["departureAt"])).total_seconds(), walk["durationMinutes"] * 60)
        self.assertGreaterEqual((datetime.fromisoformat(shuttle["departureAt"]) - hub_arrival).total_seconds(), 4 * 60)
        transfers = []
        for step in rail["instructions"]:
            (origin, depart), (destination, arrive) = re.findall(r"\(([A-Z0-9]+)\) at (\d\d:\d\d)", step)
            transfers.append((origin, depart, destination, arrive))
        self.assertGreaterEqual(len(transfers), 2)
        self.assertEqual((transfers[0][1], transfers[-1][-1]), (rail["departureTime"], rail["arrivalTime"]))
        for previous, following in zip(transfers, transfers[1:]):
            self.assertEqual(previous[2], following[0])
            self.assertLessEqual(previous[3], following[1])
        check_gtfs(self, day, transfers)
        results = page.locator("#commute-results")
        expect(results).to_contain_text("BART timetable")
        expect(results).to_contain_text("Berryessa shuttle bay")
