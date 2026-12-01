from datetime import time
import re
import unittest
from unittest.mock import patch

from backend.app import create_app
from backend.database import db
from backend.models import User
from backend.repositories import company_repository, location_repository, route_repository, shuttle_repository
from backend.services.commute_planner.transfer_validator import validate_transfer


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

    def test_antioch_employee_bart_plus_configured_hub_shuttle(self):
        self.login_as("antioch@example.com", "Antioch long passphrase!")
        with patch("backend.services.google_maps.compute_routes", side_effect=OSError("offline")):
            resp = self.client.post("/api/commute/plan", json={
                "timeMode": "arrive_by",
                "targetTime": "09:00",
                "preference": "fastest",
                "modes": ["WALK", "BUS", "BART", "SHUTTLE"],
            })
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
