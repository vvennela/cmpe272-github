from datetime import date, datetime, time, timedelta
import os
import re
import unittest
from unittest.mock import patch

from backend.app import create_app
from backend.database import db
from backend.models import User
from backend.repositories import company_repository, location_repository, route_repository, shuttle_repository
from backend.services import google_maps
from backend.services.geo import distance_km
from backend.services.commute_planner.transfer_validator import validate_transfer
from vta_timetable import tomorrow_morning_bus


class CommutePlannerTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "planner-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "RATELIMIT_ENABLED": False,
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            # Company in SF Financial District.
            company_repository.upsert_company(name="SF Office", address="100 Howard St, SF", latitude=37.7912, longitude=-122.3932)
            # Configured pickup hub next to Embarcadero BART (approx 0.25 km away) + distant hub.
            self.embarcadero_hub = location_repository.create_location(
                type="BUS_STOP", name="Embarcadero Shuttle Hub", address="Beale & Market, SF",
                latitude=37.7918, longitude=-122.3962,
            )
            self.office_stop = location_repository.create_location(
                type="COMPANY", name="SF Office Gate", address="100 Howard St, SF",
                latitude=37.7912, longitude=-122.3932,
            )
            shuttle = shuttle_repository.create_shuttle(name="Loop-1", capacity=18, latitude=37.7918, longitude=-122.3962)
            route_repository.create_route(
                name="Embarcadero to SF Office",
                shuttle_id=shuttle.id,
                pickup_location_id=self.embarcadero_hub.id,
                destination_location_id=self.office_stop.id,
                departure_time=time(8, 40),
                arrival_time=time(8, 52),
                route_type="SHUTTLE",
                stops=[{
                    "pickup_location_id": self.office_stop.id,
                    "name": self.office_stop.name,
                    "address": self.office_stop.address,
                    "latitude": self.office_stop.latitude,
                    "longitude": self.office_stop.longitude,
                }],
            )
            # Local employee near Embarcadero Hub AND Antioch employee near Antioch BART.
            local_emp = User(name="Local Commuter", address="200 Market St, SF", latitude=37.7925, longitude=-122.3980, email="local@example.com", role="EMPLOYEE")
            local_emp.set_password("Local long passphrase!")
            antioch_emp = User(name="Antioch Commuter", address="1600 Hillcrest Ave, Antioch, CA", latitude=37.9940, longitude=-121.7820, email="antioch@example.com", role="EMPLOYEE")
            antioch_emp.set_password("Antioch long passphrase!")
            db.session.add_all([local_emp, antioch_emp])
            db.session.commit()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def login_as(self, email, password):
        page = self.client.get("/login")
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        self.client.post("/login", data={"csrf_token": csrf, "email": email, "password": password})

    def test_transfer_validator_enforces_buffer_and_max_wait(self):
        self.assertEqual(validate_transfer(time(8, 30), time(8, 33)), (False, None))
        self.assertEqual(validate_transfer(time(8, 30), time(8, 36)), (True, 6))
        self.assertEqual(validate_transfer(time(7, 0), time(8, 30)), (False, None))

    def test_local_employee_walk_and_shuttle_itinerary(self):
        self.login_as("local@example.com", "Local long passphrase!")
        with patch("backend.services.google_maps.compute_routes", side_effect=OSError("offline")):
            resp = self.client.post("/api/commute/plan", json={
                "timeMode": "arrive_by",
                "targetTime": "09:00",
                "preference": "least_walking",
                "modes": ["WALK", "SHUTTLE"],
            })
        self.assertEqual(resp.status_code, 200)
        itineraries = resp.json["itineraries"]
        self.assertTrue(len(itineraries) >= 1)
        modes = [leg["mode"] for leg in itineraries[0]["legs"]]
        self.assertEqual(modes, ["WALK", "SHUTTLE"])
        self.assertEqual(itineraries[0]["legs"][1]["timeKind"], "scheduled")

    def plan_bus(self, **changes):
        payload = {
            "modes": ["BUS", "SHUTTLE"],
            "timeMode": "arrive_by", "targetTime": "09:00",
            "serviceDate": "2026-06-15",
        }
        return self.client.post("/api/commute/plan", json={**payload, **changes})

    @staticmethod
    def bus_route(last_arrival="2026-06-15T15:25:00Z"):
        def walk(seconds):
            return {"travelMode": "WALK", "staticDuration": f"{seconds}s"}

        def ride(line, start, departure, finish, arrival):
            return {"travelMode": "TRANSIT", "transitDetails": {
                "transitLine": {"nameShort": line},
                "stopDetails": {
                    "departureStop": {"name": start}, "departureTime": departure,
                    "arrivalStop": {"name": finish}, "arrivalTime": arrival,
                },
            }}

        return [{"duration": "2220s", "distanceMeters": 6000, "legs": [{"steps": [
            walk(120), ride("22", "A", "2026-06-15T15:00:00Z", "B", "2026-06-15T15:10:00Z"),
            walk(180), ride("5", "C", "2026-06-15T15:15:00Z", "D", last_arrival), walk(300),
        ]}]}]

    def test_provider_bus_times_include_walks_transfers_and_wait_at_hub(self):
        self.login_as("antioch@example.com", "Antioch long passphrase!")
        with patch("backend.services.google_maps.google_post", return_value=self.bus_route()) as google:
            result = self.plan_bus()
        self.assertEqual(result.status_code, 200)
        body, fields = google.call_args.args[2:4]
        self.assertEqual(body["arrivalTime"], "2026-06-15T15:36:00+00:00")
        self.assertEqual(body["transitPreferences"]["allowedTravelModes"], ["BUS"])
        self.assertIn("routes.legs.steps.staticDuration", fields)
        itinerary, = result.json["itineraries"]
        bus, shuttle = itinerary["legs"]
        self.assertEqual([bus["departureTime"], bus["arrivalTime"], shuttle["departureTime"]],
                         ["07:58", "08:30", "08:40"])
        self.assertEqual(bus["arrivalAt"], "2026-06-15T08:30:00-07:00")
        self.assertEqual([itinerary["waitingMinutes"], itinerary["totalDurationMinutes"]], [10, 54])
        self.assertEqual(itinerary["transferCount"], 2)
        self.assertEqual(bus["timeKind"], "scheduled")
        self.assertEqual(bus["source"], "google_transit_schedule")
        self.assertIn("C at 08:15", " ".join(bus["instructions"]))

    def test_no_transit_service_and_missed_connections_do_not_become_estimates(self):
        self.login_as("antioch@example.com", "Antioch long passphrase!")
        impossible_change = self.bus_route()
        impossible_change[0]["legs"][0]["steps"][2]["staticDuration"] = "600s"
        for routes in ([], self.bus_route("2026-06-15T15:31:01Z"), impossible_change,
                       self.bus_route("2026-06-16T15:25:00Z")):
            with self.subTest(routes=routes), patch("backend.services.google_maps.google_post", return_value=routes):
                result = self.plan_bus()
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json["itineraries"], [])

    def test_offline_or_incomplete_timetable_identifies_estimated_bus_times(self):
        self.login_as("antioch@example.com", "Antioch long passphrase!")
        with patch("backend.services.google_maps.compute_routes", side_effect=OSError("offline")):
            bus = self.plan_bus().json["itineraries"][0]["legs"][0]
        self.assertEqual((bus["source"], bus["timeKind"]), ("distance_estimate", "estimated"))
        self.assertTrue(bus["warning"])
        incomplete = self.bus_route()
        del incomplete[0]["legs"][0]["steps"][1]["transitDetails"]["stopDetails"]["departureTime"]
        with patch("backend.services.google_maps.google_post", return_value=incomplete):
            bus = self.plan_bus().json["itineraries"][0]["legs"][0]
        self.assertEqual((bus["source"], bus["timeKind"]), ("google_routes", "estimated"))
        self.assertIn("schedule", bus["warning"])

    def test_bus_to_early_shuttle_crosses_midnight_without_reusing_a_previous_day(self):
        self.login_as("antioch@example.com", "Antioch long passphrase!")
        with self.app.app_context():
            route, = route_repository.list_routes()
            route.departure_time, route.arrival_time = time(0, 10), time(0, 22)
            db.session.commit()
        previous_evening = self.bus_route()
        ride1, ride2 = [s["transitDetails"]["stopDetails"] for s in previous_evening[0]["legs"][0]["steps"]
                        if "transitDetails" in s]
        ride1.update(departureTime="2026-06-15T06:24:00Z", arrivalTime="2026-06-15T06:34:00Z")
        ride2.update(departureTime="2026-06-15T06:40:00Z", arrivalTime="2026-06-15T06:58:00Z")
        with patch("backend.services.google_maps.google_post", return_value=previous_evening):
            it, = self.plan_bus(targetTime="00:30").json["itineraries"]
            self.assertEqual(it["legs"][0]["departureAt"], "2026-06-14T23:22:00-07:00")
            self.assertEqual(it["legs"][0]["arrivalAt"], "2026-06-15T00:03:00-07:00")
            self.assertEqual(it["waitingMinutes"], 7)
            self.assertEqual(self.plan_bus(timeMode="depart_at", targetTime="00:00").json["itineraries"], [])

    def configure_vta_handoff(self, origin, hub, departure, arrival):
        shuttle_time = arrival + timedelta(minutes=9)
        with self.app.app_context():
            route, = route_repository.list_routes()
            route.pickup_location.name = hub["stop_name"]
            route.pickup_location.latitude = float(hub["stop_lat"])
            route.pickup_location.longitude = float(hub["stop_lon"])
            route.departure_time = shuttle_time.time()
            route.arrival_time = (shuttle_time + timedelta(minutes=12)).time()
            # Place the test office near Santana Row, just north of the hub.
            office = company_repository.get_company()
            for point in (office, route.destination_location, route.stops[-1]):
                point.latitude, point.longitude = 37.3196, -121.9484
            db.session.commit()
        self.login_as("local@example.com", "Local long passphrase!")
        return {
            "origin": {"lat": float(origin["stop_lat"]), "lng": float(origin["stop_lon"])},
            "targetTime": (shuttle_time + timedelta(minutes=20)).strftime("%H:%M"),
            "serviceDate": departure.date().isoformat(),
        }

    @unittest.skipUnless(os.getenv("RIDER_LIVE_VTA") == "1", "Set RIDER_LIVE_VTA=1 for VTA's current timetable")
    def test_published_vta_trip_transfers_to_configured_shuttle(self):
        # This integration supplies current agency stop times through a Routes response fixture.
        # It requires no Google key. The separate live Google test makes the real API call.
        origin, hub, departure, arrival = tomorrow_morning_bus()
        request = self.configure_vta_handoff(origin, hub, departure, arrival)
        stops = {"departureTime": departure.isoformat(), "arrivalTime": arrival.isoformat(),
                 "departureStop": {"name": origin["stop_name"]}, "arrivalStop": {"name": hub["stop_name"]}}
        routes = [{"legs": [{"steps": [{"travelMode": "TRANSIT", "transitDetails": {
            "transitLine": {"nameShort": "60"}, "stopDetails": stops,
        }}]}]}]
        with patch("backend.services.google_maps.google_post", return_value=routes):
            result = self.plan_bus(**request)
        self.assertEqual(result.status_code, 200)
        itinerary, = result.json["itineraries"]
        bus, shuttle = itinerary["legs"]
        self.assertEqual((bus["departureAt"], bus["arrivalAt"]), (departure.isoformat(), arrival.isoformat()))
        self.assertEqual(shuttle["origin"]["name"], hub["stop_name"])
        self.assertEqual(itinerary["waitingMinutes"], 9)

    @unittest.skipUnless(os.getenv("RIDER_LIVE_GOOGLE") == "1", "Set RIDER_LIVE_GOOGLE=1 for Google and VTA")
    def test_live_google_planner_matches_independent_vta_timetable_and_hub_wait(self):
        self.assertTrue(self.app.config["GOOGLE_MAPS_API_KEY"], "GOOGLE_MAPS_API_KEY is required")
        self.check_google_vta_handoff(*tomorrow_morning_bus())

    def test_dry_run_google_vta_handoff(self):
        # Route 60 timetable for December 1, 2026. Provider times are UTC.
        origin = {"stop_name": "Winchester Station (Bay 1)", "stop_lat": 37.279389, "stop_lon": -121.948747}
        hub = {"stop_name": "Winchester & Williams", "stop_lat": 37.309460, "stop_lon": -121.949890}
        stops = {
            "departureStop": {"name": "Winchester Station", "location": {"latLng": {"latitude": 37.2794, "longitude": -121.9487}}},
            "arrivalStop": {"name": "Winchester & Williams", "location": {"latLng": {"latitude": 37.3095, "longitude": -121.9499}}},
            "departureTime": "2026-12-01T15:09:00Z", "arrivalTime": "2026-12-01T15:18:00Z",
        }
        steps = [
            {"travelMode": "WALK", "staticDuration": "60s"},
            {"travelMode": "TRANSIT", "transitDetails": {"transitLine": {"nameShort": "60"}, "stopDetails": stops}},
            {"travelMode": "WALK", "staticDuration": "120s"},
        ]
        with patch.object(google_maps, "google_post", return_value=[{"legs": [{"steps": steps}]}]):
            self.check_google_vta_handoff(origin, hub, datetime.fromisoformat("2026-12-01T07:09:00-08:00"),
                                          datetime.fromisoformat("2026-12-01T07:18:00-08:00"))

    def check_google_vta_handoff(self, origin, hub, departure, arrival):
        request = self.configure_vta_handoff(origin, hub, departure, arrival)
        routes = []
        compute_routes = google_maps.compute_routes

        def read_routes(*args, **kwargs):
            result = compute_routes(*args, **kwargs)
            if args[2] == "TRANSIT":
                self.assertEqual(kwargs["arrival_time"], arrival + timedelta(minutes=5))
                routes.extend(result)
            return result

        with patch.object(google_maps, "compute_routes", side_effect=read_routes):
            result = self.plan_bus(**request)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(routes, "Google returned no trip for VTA's scheduled Route 60")
        steps = [step for leg in routes[0]["legs"] for step in leg["steps"]]
        transit_index, = [i for i, step in enumerate(steps) if step.get("transitDetails")]
        transit = steps[transit_index]["transitDetails"]
        self.assertEqual(transit["transitLine"]["nameShort"], "60")
        stops = transit["stopDetails"]
        for google_stop, agency_stop in ((stops["departureStop"], origin), (stops["arrivalStop"], hub)):
            location = google_stop["location"]["latLng"]
            meters = 1000 * distance_km({"lat": location["latitude"], "lng": location["longitude"]},
                                         {"lat": agency_stop["stop_lat"], "lng": agency_stop["stop_lon"]})
            self.assertLess(meters, 100, f"Google stop does not match {agency_stop['stop_name']}")
        boards = datetime.fromisoformat(stops["departureTime"])
        alights = datetime.fromisoformat(stops["arrivalTime"])
        self.assertLess(abs((departure - boards).total_seconds()), 60)
        self.assertLess(abs((arrival - alights).total_seconds()), 60)
        access = sum(float(s["staticDuration"][:-1]) for s in steps[:transit_index])
        egress = sum(float(s["staticDuration"][:-1]) for s in steps[transit_index + 1:])
        itinerary, = result.json["itineraries"]
        bus, shuttle = itinerary["legs"]
        self.assertEqual((bus["source"], bus["timeKind"]), ("google_transit_schedule", "scheduled"))
        self.assertEqual(datetime.fromisoformat(bus["departureAt"]), boards - timedelta(seconds=access))
        self.assertEqual(datetime.fromisoformat(bus["arrivalAt"]), alights + timedelta(seconds=egress))
        wait = datetime.fromisoformat(shuttle["departureAt"]) - datetime.fromisoformat(bus["arrivalAt"])
        self.assertEqual(itinerary["waitingMinutes"], int(wait.total_seconds() // 60))
        self.assertGreaterEqual(wait, timedelta(minutes=4))
        self.assertEqual(shuttle["origin"]["name"], hub["stop_name"])

    def test_missing_drive_duration_returns_labeled_estimate(self):
        self.login_as("local@example.com", "Local long passphrase!")
        with patch.object(google_maps, "google_post", return_value=[{}]):
            response = self.plan_bus(modes=["DRIVE"])
        self.assertEqual(response.status_code, 200)
        itinerary, = response.json["itineraries"]
        leg, = itinerary["legs"]
        self.assertEqual((leg["source"], leg["timeKind"]), ("distance_estimate", "estimated"))
        self.assertIn("no travel duration", leg["warning"])

    def test_invalid_service_day(self):
        self.login_as("local@example.com", "Local long passphrase!")
        for invalid in ("2026-02-30", "20260615", None, 25):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.plan_bus(serviceDate=invalid).status_code, 400)

    def test_bart_trip_is_matched_to_dated_shuttle_and_last_transfer_walk(self):
        self.login_as("antioch@example.com", "Antioch long passphrase!")

        def train(start, end, *, target_time, time_mode, service_date):
            self.assertEqual((service_date, time_mode), (date(2026, 6, 15), "arrive_by"))
            if (start.code, end.code) != ("ANTC", "EMBR"):
                return None
            self.assertLess(target_time, time(8, 36))
            return {
                "departureTime": time(7, 5), "arrivalTime": time(8, 25),
                "departureDate": service_date, "arrivalDate": service_date,
                "source": "bart_api", "isScheduled": True, "warning": None,
                "durationMinutes": 80, "distanceMeters": 70000,
            }

        with patch("backend.services.integrations.bart_adapter.get_bart_trip", side_effect=train), patch(
            "backend.services.google_maps.compute_routes", side_effect=OSError("offline")
        ):
            result = self.plan_bus(modes=["WALK", "BART", "SHUTTLE"])
        route, = [it for it in result.json["itineraries"] if any(leg["mode"] == "BART" for leg in it["legs"])]
        walk, bart, station_walk, shuttle = route["legs"]
        self.assertEqual(bart["departureAt"], "2026-06-15T07:05:00-07:00")
        self.assertEqual(bart["arrivalAt"], station_walk["departureAt"])
        self.assertEqual(walk["arrivalTime"], "07:01")
        self.assertGreater(shuttle["departureTime"], station_walk["arrivalTime"])
        self.assertEqual(bart["timeKind"], "scheduled")

    def test_antioch_employee_bart_plus_configured_hub_shuttle(self):
        self.login_as("antioch@example.com", "Antioch long passphrase!")
        with patch("backend.services.google_maps.compute_routes", side_effect=OSError("offline")) as provider:
            resp = self.client.post("/api/commute/plan", json={
                "timeMode": "arrive_by",
                "targetTime": "09:00",
                "preference": "fastest",
                "modes": ["WALK", "BUS", "BART", "SHUTTLE"],
            })
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(resp.status_code, 200)
        itineraries = resp.json["itineraries"]
        self.assertTrue(len(itineraries) >= 1)
        # Ensure BART transfers through Embarcadero Shuttle Hub before boarding SHUTTLE.
        bart_itineraries = [i for i in itineraries if any(l["mode"] == "BART" for l in i["legs"])]
        self.assertTrue(bart_itineraries)
        first_bart = bart_itineraries[0]
        self.assertEqual([l["mode"] for l in first_bart["legs"]], ["WALK", "BART", "WALK", "SHUTTLE"])
        self.assertEqual(first_bart["legs"][3]["origin"]["name"], "Embarcadero Shuttle Hub")

    def test_ranking_strategies_order_correctly(self):
        self.login_as("local@example.com", "Local long passphrase!")
        with patch("backend.services.google_maps.compute_routes", side_effect=OSError("offline")):
            fastest = self.client.post("/api/commute/plan", json={
                "timeMode": "arrive_by", "targetTime": "09:00", "preference": "fastest",
                "modes": ["WALK", "SHUTTLE", "DRIVE"],
            }).json["itineraries"]
            fewest = self.client.post("/api/commute/plan", json={
                "timeMode": "arrive_by", "targetTime": "09:00", "preference": "fewest_transfers",
                "modes": ["WALK", "SHUTTLE", "DRIVE"],
            }).json["itineraries"]
        self.assertTrue(len(fastest) >= 2)
        self.assertLessEqual(fastest[0]["totalDurationMinutes"], fastest[-1]["totalDurationMinutes"])
        self.assertLessEqual(fewest[0]["transferCount"], fewest[-1]["transferCount"])
