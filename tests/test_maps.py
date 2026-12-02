from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import Mock, patch

from sqlalchemy import text

from backend.app import create_app
from backend.database import db
from backend.models import Employee, User


class MapEndpointsTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "maps-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "GOOGLE_MAPS_API_KEY": "test-only",
        })
        self.client = self.app.test_client()
        with self.app.app_context(), db.engine.begin() as connection:
            self.addCleanup(db.engine.dispose)
            for statement in (
                "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, address TEXT, latitude REAL, longitude REAL, password_hash TEXT, email TEXT, role TEXT, is_active BOOLEAN DEFAULT TRUE)",
                "CREATE TABLE pickup_locations (id INTEGER, name TEXT, address TEXT, latitude REAL, longitude REAL, type TEXT DEFAULT 'BUS_STOP', is_active BOOLEAN DEFAULT TRUE)",
                "CREATE TABLE shuttles (id INTEGER, latitude REAL, longitude REAL, is_active BOOLEAN DEFAULT TRUE, tracking_route_id INTEGER, tracking_started_at TEXT, last_stop_order INTEGER, last_stop_at TEXT, last_updated_at TEXT)",
                "CREATE TABLE shuttle_routes (id INTEGER, shuttle_id INTEGER, pickup_location_id INTEGER, is_active BOOLEAN DEFAULT TRUE, departure_time TEXT DEFAULT '07:30:00')",
                "CREATE TABLE route_stops (id INTEGER, shuttle_route_id INTEGER, name TEXT, latitude REAL, longitude REAL, stop_order INTEGER, pickup_location_id INTEGER, arrival_time TEXT, departure_time TEXT)",
                "INSERT INTO users (id,name,address,password_hash,email,role,is_active) VALUES (1,'Rider','1 Main','hash','rider@example.com','EMPLOYEE',TRUE)",
                "INSERT INTO pickup_locations (id,name,address,latitude,longitude) VALUES (1,'Hub','Hub Rd',37,-122),(2,'Other','Main St',38,-120)",
                "INSERT INTO shuttles (id,latitude,longitude) VALUES (3,36,-121)",
                "INSERT INTO shuttle_routes (id,shuttle_id,pickup_location_id) VALUES (4,3,1),(5,3,2)",
                "INSERT INTO route_stops (id,shuttle_route_id,name,latitude,longitude,stop_order) VALUES (11,4,'B',37.2,-122,2),(10,4,'A',37.1,-122,1),(12,4,'Office',37.3,-122,3),(13,5,'Office',37.3,-122,1)",
            ):
                connection.execute(text(statement))
        patcher = patch("backend.services.google_maps.HTTPSConnection")
        self.https = patcher.start()
        self.addCleanup(patcher.stop)
        self.connection = self.https.return_value

    @staticmethod
    def response(data, status=200):
        response = Mock(status=status)
        response.read.return_value = json.dumps(data).encode()
        return response

    def test_directions(self):
        self.connection.getresponse.return_value = self.response({"routes": [{"duration": "180s"}]})
        response = self.client.post("/api/map/hubs/1/directions", json={"origin": "1 Main St", "travelMode": "TRANSIT"})
        self.assertEqual(response.json, {"routes": [{"duration": "180s"}]})
        self.https.assert_called_with("routes.googleapis.com", timeout=8)
        args, kwargs = self.connection.request.call_args
        self.assertEqual(args, ("POST", "/directions/v2:computeRoutes"))
        body = json.loads(kwargs["body"])
        self.assertEqual(body["origin"], {"address": "1 Main St"})
        self.assertEqual(body["destination"]["location"]["latLng"], {"latitude": 37, "longitude": -122})
        self.assertEqual(body["travelMode"], "TRANSIT")
        self.assertEqual(body["languageCode"], "en-US")
        self.assertEqual(body["units"], "IMPERIAL")
        self.assertNotIn("routingPreference", body)
        self.assertEqual(kwargs["headers"]["X-Goog-Api-Key"], "test-only")
        self.assertIn("routes.legs.steps.transitDetails", kwargs["headers"]["X-Goog-FieldMask"])

    def test_only_transit_accepts_a_zoned_departure_time(self):
        for mode, stamp in (("DRIVE", "2026-12-01T09:00:00-08:00"), ("TRANSIT", "09:00"), ("TRANSIT", "2026-12-01T09:00")):
            response = self.client.post("/api/map/hubs/1/directions", json={
                "origin": "1 Main St", "travelMode": mode, "departureTime": stamp,
            })
            self.assertEqual(response.status_code, 400)
        self.https.assert_not_called()

    def test_nearby_search(self):
        self.connection.getresponse.return_value = self.response({})
        response = self.client.get("/api/map/hubs/1/nearby?category=parking")
        self.assertEqual(response.json, {"places": []})
        self.https.assert_called_with("places.googleapis.com", timeout=8)
        args, kwargs = self.connection.request.call_args
        self.assertEqual(args, ("POST", "/v1/places:searchNearby"))
        body = json.loads(kwargs["body"])
        self.assertEqual(body["includedTypes"], ["parking", "park_and_ride"])
        self.assertEqual(body["locationRestriction"]["circle"]["radius"], 1000)
        self.assertIn("places.parkingOptions", kwargs["headers"]["X-Goog-FieldMask"])
        self.assertIn("places.types", kwargs["headers"]["X-Goog-FieldMask"])

        for category, expected_types in (
            ("transit", ["transit_station", "bus_stop", "train_station", "subway_station", "light_rail_station"]),
            ("cafe", ["cafe"]),
            ("restaurant", ["restaurant"]),
        ):
            self.connection.getresponse.return_value = self.response({
                "places": [{"id": f"{category}-1", "displayName": {"text": f"Sample {category}"}}]
            })
            res = self.client.get(f"/api/map/hubs/1/nearby?category={category}")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.json["places"]), 1)
            cat_body = json.loads(self.connection.request.call_args.kwargs["body"])
            self.assertEqual(cat_body["includedTypes"], expected_types)

    def test_nearest_and_validation(self):
        response = self.client.post("/api/map/hubs/nearest", json={"lat": 38, "lng": -120})
        self.assertEqual(response.json["hub"]["id"], "2")
        self.assertEqual(response.json["distanceKm"], 0)
        for origin in (None, {"lat": False, "lng": 0}, {"lat": 0, "lng": 181}, "  "):
            self.assertEqual(self.client.post("/api/map/hubs/1/directions", json={"origin": origin}).status_code, 400)
        self.assertEqual(self.client.get("/api/map/hubs/1/nearby?category=invalid").status_code, 400)
        self.assertEqual(self.client.get("/api/map/routes/7/eta").status_code, 404)
        self.https.assert_not_called()

    def test_sunnyvale_transit_center_has_a_one_mile_pickup_area(self):
        with self.app.app_context(), db.engine.begin() as connection:
            connection.execute(text("UPDATE pickup_locations SET name='Sunnyvale Transit Center' WHERE id=1"))
            connection.execute(text("UPDATE pickup_locations SET latitude=37.014, longitude=-122 WHERE id=2"))
        for latitude, expected in [(37.014, "1"), (37.015, "2")]:
            response = self.client.post("/api/map/hubs/nearest", json={"lat": latitude, "lng": -122})
            self.assertEqual(response.json["hub"]["id"], expected)

    def test_nearest_hub_by_address(self):
        self.connection.getresponse.return_value = self.response({
            "places": [{"formattedAddress": "1 Main St, Test City", "location": {"latitude": 38, "longitude": -120}}]
        })
        response = self.client.post("/api/map/hubs/nearest", json={"address": "  1 Main St  "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["hub"]["id"], "2")
        self.assertEqual(response.json["origin"]["formattedAddress"], "1 Main St, Test City")
        body = json.loads(self.connection.request.call_args.kwargs["body"])
        self.assertEqual(body, {"textQuery": "1 Main St", "maxResultCount": 1})

        self.connection.getresponse.return_value = self.response({"places": []})
        response = self.client.post("/api/map/hubs/nearest", json={"address": "Unknown road"})
        self.assertEqual(response.status_code, 422)
        for address in (None, "", "x" * 501):
            self.assertEqual(self.client.post("/api/map/hubs/nearest", json={"address": address}).status_code, 400)

    def sign_in(self, user_id=1):
        with self.client.session_transaction() as session:
            session["user_id"] = user_id

    def update_tracking(self, *queries):
        with self.app.app_context(), db.engine.begin() as connection:
            for query in queries:
                connection.execute(text(query))

    def pickup_eta(self, now, path="/api/map/routes/4/eta?hubId=2"):
        with patch("backend.routes.maps.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            return self.client.get(path)

    def test_pickup_eta_visits_remaining_stops_and_holds_early_departures(self):
        now = datetime(2026, 12, 1, 15, 20, tzinfo=timezone.utc)
        self.update_tracking(
            "UPDATE shuttles SET tracking_route_id=4, tracking_started_at='2026-12-01T15:00:00Z', last_updated_at='2026-12-01T15:20:00Z'",
            "UPDATE route_stops SET arrival_time='07:37', departure_time='07:40' WHERE id=10",
            "UPDATE route_stops SET pickup_location_id=2 WHERE id=11",
        )
        self.connection.getresponse.return_value = self.response({"routes": [{"legs": [
            {"duration": "300s"}, {"duration": "300s"}, {"duration": "420s"},
        ]}]})
        reply = self.pickup_eta(now)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["Cache-Control"], "no-store")
        eta = reply.json
        self.assertEqual(eta["arrivalAt"], "2026-12-01T15:47:00+00:00")
        self.assertEqual((eta["status"], eta["source"]), ("live", "google_routes"))
        self.assertEqual([s["name"] for s in eta["remainingStops"]], ["Hub", "A", "Other"])
        body = json.loads(self.connection.request.call_args.kwargs["body"])
        middle = [s["location"]["latLng"]["latitude"] for s in body["intermediates"]]
        self.assertEqual(middle, [37, 37.1])
        self.assertEqual(body["destination"]["location"]["latLng"], {"latitude": 38, "longitude": -120})
        self.assertNotIn("optimizeWaypointOrder", body)
        self.assertIn("routes.legs.duration", self.connection.request.call_args.kwargs["headers"]["X-Goog-FieldMask"])
        self.pickup_eta(now + timedelta(seconds=10))
        self.connection.request.assert_called_once()

    def test_tracking_status_and_stop_progress(self):
        now = datetime(2026, 12, 1, 15, 45, tzinfo=timezone.utc)
        self.update_tracking(
            "UPDATE route_stops SET pickup_location_id=2 WHERE id=11",
            "UPDATE route_stops SET arrival_time='07:37', departure_time='07:40' WHERE id=10",
            # Riders only receive the shuttle on their own route.
            "CREATE TABLE employees (id INTEGER, user_id INTEGER, shuttle_route_id INTEGER)",
            "INSERT INTO employees VALUES (1, 1, 4)",
        )
        self.assertEqual(self.client.get("/api/map/shuttles").status_code, 401)
        self.sign_in()
        for path in ("/api/map/routes/4/eta?hubId=2", "/api/map/shuttles"):
            reply = self.pickup_eta(now, path).json
            self.assertEqual((reply.get("shuttles") or [reply])[0]["status"], "unavailable")
        self.assertEqual(self.pickup_eta(now, "/api/map/routes/4/eta?hubId=999").status_code, 404)
        self.assertEqual(self.pickup_eta(now, "/api/map/routes/4/eta?hubId=bad").status_code, 400)
        self.update_tracking(
            "UPDATE shuttles SET tracking_route_id=4,tracking_started_at='2026-12-01T15:00:00Z',"
            "last_stop_order=1,last_stop_at='2026-12-01T15:44:00Z',last_updated_at='2026-12-01T15:45:00Z',latitude=37.1,longitude=-122"
        )
        self.assertEqual(self.pickup_eta(now, "/api/map/routes/4/eta").json["status"], "passed")
        self.assertEqual(self.pickup_eta(now, "/api/map/routes/5/eta").json["status"], "unavailable")
        self.connection.getresponse.return_value = self.response({"routes": [{"legs": [{"duration": "360s"}]}]})
        eta = self.pickup_eta(now).json
        self.assertEqual(eta["arrivalAt"], "2026-12-01T15:53:00+00:00")  # Arrived 07:44, boards for 3 minutes.
        self.assertEqual([s["name"] for s in eta["remainingStops"]], ["Other"])
        self.update_tracking("UPDATE shuttles SET last_updated_at='2026-12-01T15:50:00Z'")
        late = self.pickup_eta(now + timedelta(minutes=5)).json
        self.assertEqual(late["arrivalAt"], "2026-12-01T15:56:00+00:00")  # Boarding dwell already elapsed.
        stale = self.pickup_eta(now + timedelta(minutes=7)).json
        self.assertEqual((stale["status"], stale["arrivalAt"]), ("stale", None))
        self.update_tracking("UPDATE shuttles SET latitude=38,longitude=-120,last_stop_order=2,last_stop_at='2026-12-01T15:50:00Z'")
        at_hub = self.pickup_eta(now + timedelta(minutes=5)).json
        self.assertEqual((at_hub["status"], at_hub["arrivalAt"]), ("arrived", "2026-12-01T15:50:00+00:00"))
        self.update_tracking("UPDATE shuttles SET latitude=37.25")
        self.assertEqual(self.pickup_eta(now + timedelta(minutes=5)).json["status"], "passed")

    def test_pickup_eta_uses_distance_estimate_when_google_denies_access(self):
        self.update_tracking(
            "UPDATE shuttles SET tracking_route_id=4,tracking_started_at='2026-12-01T15:00:00Z',last_updated_at='2026-12-01T15:30:00Z'",
        )
        self.connection.getresponse.return_value = self.response({}, status=403)
        now = datetime(2026, 12, 1, 15, 30, tzinfo=timezone.utc)
        eta = self.pickup_eta(now, "/api/map/routes/4/eta").json
        self.assertEqual((eta["status"], eta["source"]), ("live", "distance_estimate"))
        self.assertGreater(datetime.fromisoformat(eta["arrivalAt"]), now)
        self.assertEqual(eta["routes"], [])

    def test_route_comparison(self):
        self.connection.getresponse.side_effect = [
            self.response({"routes": [{"duration": "600s"}]}),
            self.response({"routes": [{"duration": "510s", "optimizedIntermediateWaypointIndex": [1, 0]}]}),
        ]
        options = self.client.get("/api/map/routes/4/options").json["options"]
        self.assertEqual([s["name"] for s in options[0]["stops"]], ["Hub", "A", "B", "Office"])
        self.assertEqual([s["name"] for s in options[1]["stops"]], ["Hub", "B", "A", "Office"])
        req = self.connection.request.call_args.kwargs
        self.assertTrue(json.loads(req["body"])["optimizeWaypointOrder"])
        self.assertIn("routes.optimizedIntermediateWaypointIndex", req["headers"]["X-Goog-FieldMask"])

    def test_two_stop_route_gets_alternatives(self):
        self.connection.getresponse.return_value = self.response({"routes": [{"duration": "300s"}, {"duration": "310s"}]})
        options = self.client.get("/api/map/routes/5/options").json["options"]
        self.assertEqual([o["kind"] for o in options], ["scheduled", "alternative"])
        self.assertTrue(json.loads(self.connection.request.call_args.kwargs["body"])["computeAlternativeRoutes"])
        self.connection.request.assert_called_once()

    def test_partial_comparison(self):
        self.connection.getresponse.side_effect = [
            self.response({"routes": [{"duration": "600s"}]}), self.response({}, status=429),
        ]
        response = self.client.get("/api/map/routes/4/options")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["options"]), 1)
        self.assertIn("optimized", response.json["errors"])

    def test_missing_key_and_upstream_errors(self):
        path = "/api/map/hubs/1/nearby"
        self.connection.getresponse.return_value = self.response({"error": "test-only"}, status=403)
        response = self.client.get(path)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"test-only", response.data)
        self.connection.getresponse.side_effect = TimeoutError()
        self.assertEqual(self.client.get(path).status_code, 504)
        self.app.config["GOOGLE_MAPS_API_KEY"] = ""
        self.https.reset_mock()
        self.assertEqual(self.client.get(path).status_code, 503)
        self.https.assert_not_called()

    def test_dashboard_and_assets(self):
        self.app.config["GOOGLE_MAPS_API_KEY"] = ""
        self.assertEqual(self.client.get("/healthz").json, {"status": "ok"})
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="splash-gate"', response.data)
        self.assertIn(b'href="/login/employee"', response.data)
        self.assertNotIn(b'id="directions-form"', response.data)
        for path in ("/static/dashboard.js", "/static/dashboard.css"):
            with self.client.get(path) as asset:
                self.assertEqual(asset.status_code, 200)
        self.assertNotIn(b"leaflet", response.data.lower())
        self.assertNotIn(b'id="directions-map"', response.data)
        self.https.assert_not_called()

    def test_network_capacity_and_ordered_stops(self):
        with self.app.app_context(), db.engine.begin() as connection:
            for statement in (
                "ALTER TABLE pickup_locations ADD COLUMN parking_notes TEXT",
                "ALTER TABLE pickup_locations ADD COLUMN bike_parking_notes TEXT",
                "ALTER TABLE shuttle_routes ADD COLUMN seat_limit INTEGER",
                "ALTER TABLE shuttle_routes ADD COLUMN arrival_time TEXT DEFAULT '08:25:00'",
                "ALTER TABLE shuttles ADD COLUMN capacity INTEGER DEFAULT 24",
                "UPDATE shuttle_routes SET is_active = FALSE WHERE id = 5",
                "CREATE TABLE employees (id INTEGER, user_id INTEGER, shuttle_route_id INTEGER)",
                "INSERT INTO employees VALUES (1,1,4)",
            ):
                connection.execute(text(statement))
        response = self.client.get("/api/map/network")
        self.assertEqual(response.status_code, 200)
        route, = response.json["routes"]
        self.assertEqual(route["id"], "4")
        self.assertEqual((route["capacity"], route["riders"]), (24, 1))
        self.assertEqual([stop["name"] for stop in route["stops"]], ["A", "B", "Office"])
        self.assertEqual(self.client.get("/api/map/shuttles").status_code, 401)
        self.sign_in()
        self.assertEqual(self.client.get("/api/map/shuttles").json["shuttles"][0]["id"], "3")

    def test_directions_modes_and_empty_results(self):
        self.connection.getresponse.return_value = self.response({})
        for mode in ("WALK", "BICYCLE", "TRANSIT", "DRIVE"):
            result = self.client.post("/api/map/hubs/1/directions", json={"origin": "  1 Main St  ", "travelMode": mode})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json, {"routes": []})
            body = json.loads(self.connection.request.call_args.kwargs["body"])
            self.assertEqual(body["origin"], {"address": "1 Main St"})
            self.assertEqual(body.get("routingPreference"), "TRAFFIC_AWARE" if mode == "DRIVE" else None)
        self.assertEqual(self.client.post("/api/map/hubs/1/directions", json={"origin": "X", "travelMode": "FLY"}).status_code, 400)
        self.assertEqual(self.client.post("/api/map/hubs/999/directions", json={"origin": "X"}).status_code, 404)

    def test_dashboard_exposes_only_separate_browser_key(self):
        with self.app.app_context(), db.engine.begin() as connection:
            Employee.__table__.create(connection)
            connection.execute(text("INSERT INTO employees (user_id, pickup_location_id, shuttle_route_id) VALUES (1,1,4)"))
        self.app.config.update(
            SECRET_KEY="test-only-secret",
            GOOGLE_MAPS_API_KEY="private-server-key",
            GOOGLE_MAPS_BROWSER_API_KEY="public-browser-key",
        )
        splash_html = self.client.get("/").data
        self.assertIn(b'id="splash-gate"', splash_html)
        self.assertNotIn(b'public-browser-key', splash_html)
        self.assertNotIn(b'private-server-key', splash_html)
        self.assertNotIn(b'id="workspace"', splash_html)

        with self.client.session_transaction() as session:
            session["user_id"] = 1

        html = self.client.get("/").data
        self.assertIn(b'data-rider-route="4"', html)
        self.assertIn(b'data-rider-hub="1"', html)
        self.assertIn(b'public-browser-key', html)
        self.assertNotIn(b'private-server-key', html)
        self.assertIn(b'id="workspace"', html)
