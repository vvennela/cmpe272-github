import re
import unittest
from unittest.mock import patch

from backend.app import create_app
from backend.database import db
from backend.models import User


class AdminAndEmployeeApiTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "admin-emp-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "RATELIMIT_ENABLED": False,
            "GOOGLE_MAPS_BROWSER_API_KEY": "",
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            admin = User(name="Ada Admin", address="1 HQ", email="admin@example.com", role="ADMIN")
            admin.set_password("Admin long passphrase!")
            driver = User(name="Dan Driver", address="2 Yard", email="driver@example.com", role="DRIVER")
            driver.set_password("Driver long passphrase!")
            emp = User(name="Eva Employee", address="3 Home St", email="eva@example.com", role="EMPLOYEE")
            emp.set_password("Employee long passphrase!")
            db.session.add_all([admin, driver, emp])
            db.session.commit()
            self.admin_id, self.driver_id, self.emp_id = admin.id, driver.id, emp.id
        self.addCleanup(self.cleanup)

    def cleanup(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def login_as(self, email, password):
        with self.client.session_transaction() as sess:
            sess.clear()
        page = self.client.get("/login")
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        resp = self.client.post("/login", data={"csrf_token": csrf, "email": email, "password": password})
        self.assertEqual(resp.status_code, 303)
        with self.client.session_transaction() as sess:
            return sess["csrf_token"]

    def test_rbac_blocks_non_admins_from_admin_portal_and_apis(self):
        self.assertEqual(self.client.get("/admin").status_code, 302)
        self.assertEqual(self.client.get("/api/admin/monitoring").status_code, 401)
        self.assertEqual(self.client.post("/api/admin/employees", json={}).status_code, 401)
        self.login_as("eva@example.com", "Employee long passphrase!")
        self.assertEqual(self.client.get("/admin").status_code, 403)
        self.assertEqual(self.client.get("/api/admin/monitoring").status_code, 403)
        self.assertEqual(self.client.post("/api/admin/employees", json={}).status_code, 403)

    def test_admin_can_create_employee_account(self):
        csrf = self.login_as("admin@example.com", "Admin long passphrase!")
        headers = {"X-CSRF-Token": csrf}
        payload = {
            "name": "Riley Sample",
            "email": "Riley.Sample@example.com",
            "address": "42 Example Street, San Jose, CA",
            "latitude": 37.33,
            "longitude": -121.89,
            "password": "A secure example passphrase!",
        }

        created = self.client.post("/api/admin/employees", json=payload, headers=headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json["employee"]["name"], "Riley Sample")
        self.assertEqual(created.json["employee"]["email"], "riley.sample@example.com")
        self.assertEqual(created.json["employee"]["role"], "EMPLOYEE")

        with self.app.app_context():
            user = db.session.execute(
                db.select(User).where(User.email == "riley.sample@example.com")
            ).scalar_one()
            self.assertTrue(user.check_password(payload["password"]))
            self.assertIsNotNone(user.employee)
            self.assertEqual(float(user.latitude), 37.33)

        duplicate = self.client.post("/api/admin/employees", json=payload, headers=headers)
        self.assertEqual(duplicate.status_code, 409)
        weak_password = self.client.post(
            "/api/admin/employees",
            json={**payload, "email": "another@example.com", "password": "short"},
            headers=headers,
        )
        self.assertEqual(weak_password.status_code, 400)

    def test_admin_workflow_company_fleet_routes_monitoring_and_employee(self):
        csrf = self.login_as("admin@example.com", "Admin long passphrase!")
        headers = {"X-CSRF-Token": csrf}

        # Configure singleton company.
        comp = self.client.put("/api/admin/company", json={"name": "ShuttleScope HQ", "address": "100 Main St, SF", "latitude": 37.79, "longitude": -122.39}, headers=headers)
        self.assertEqual(comp.status_code, 200)
        self.assertEqual(comp.json["company"]["id"], 1)

        # Create pickup hubs and shuttle.
        hub1 = self.client.post("/api/admin/locations", json={"type": "BART", "name": "Embarcadero Hub", "address": "1 Market St", "latitude": 37.7929, "longitude": -122.3970}, headers=headers).json["location"]
        hub2 = self.client.post("/api/admin/locations", json={"type": "COMPANY", "name": "HQ Stop", "address": "100 Main St", "latitude": 37.7900, "longitude": -122.3900}, headers=headers).json["location"]
        shuttle = self.client.post("/api/admin/shuttles", json={"name": "Express-1", "capacity": 12, "latitude": 37.791, "longitude": -122.395}, headers=headers).json["shuttle"]

        # Reject non-DRIVER user as driver.
        bad_route = self.client.post("/api/admin/routes", json={
            "name": "Invalid Driver Route", "shuttleId": shuttle["id"], "driverUserId": self.emp_id,
            "pickupLocationId": hub1["id"], "destinationLocationId": hub2["id"],
            "departureTime": "08:00", "arrivalTime": "08:20", "routeType": "SHUTTLE",
        }, headers=headers)
        self.assertEqual(bad_route.status_code, 400)

        # Create valid route with DRIVER user and intermediate stop.
        route = self.client.post("/api/admin/routes", json={
            "name": "Morning Express", "shuttleId": shuttle["id"], "driverUserId": self.driver_id,
            "pickupLocationId": hub1["id"], "destinationLocationId": hub2["id"],
            "departureTime": "08:00", "arrivalTime": "08:20", "routeType": "SHUTTLE",
            "stops": [{"pickupLocationId": hub2["id"], "arrivalTime": "08:20"}],
        }, headers=headers)
        self.assertEqual(route.status_code, 201)
        route_id = route.json["route"]["id"]

        # Assign employee to hub and route.
        emp_patch = self.client.patch(f"/api/admin/employees/{self.emp_id}", json={"pickupLocationId": hub1["id"], "shuttleRouteId": route_id}, headers=headers)
        self.assertEqual(emp_patch.status_code, 200)
        self.assertEqual(emp_patch.json["employee"]["shuttleRouteId"], route_id)

        # Monitoring reflects capacity minus assigned riders.
        mon = self.client.get("/api/admin/monitoring").json
        self.assertEqual(mon["routes"][0]["assignedRiders"], 1)
        self.assertEqual(mon["routes"][0]["availableSeats"], 11)

        # Assigned driver can update shuttle position & timestamp.
        driver_csrf = self.login_as("driver@example.com", "Driver long passphrase!")
        pos = self.client.post(f"/api/admin/shuttles/{shuttle['id']}/position", json={"latitude": 37.792, "longitude": -122.396}, headers={"X-CSRF-Token": driver_csrf})
        self.assertEqual(pos.status_code, 200)
        self.assertIsNotNone(pos.json["shuttle"]["lastUpdatedAt"])

        # Employee can update home address and retrieve nearby hubs + assignment.
        emp_csrf = self.login_as("eva@example.com", "Employee long passphrase!")
        prof = self.client.put("/api/employee/home-address", json={"address": "500 Spear St, SF", "latitude": 37.788, "longitude": -122.391}, headers={"X-CSRF-Token": emp_csrf})
        self.assertEqual(prof.status_code, 200)
        self.assertEqual(prof.json["company"]["name"], "ShuttleScope HQ")
        self.assertEqual(prof.json["assignedRoute"]["availableSeats"], 11)
        self.assertEqual(prof.json["nearbyHubs"][0]["id"], hub1["id"])

    def test_pickup_location_coordinate_validation_and_map_picker_markup(self):
        csrf = self.login_as("admin@example.com", "Admin long passphrase!")
        headers = {"X-CSRF-Token": csrf}

        # Admin page renders the Google picker and keeps manual coordinate entry.
        admin_page = self.client.get("/admin")
        self.assertEqual(admin_page.status_code, 200)
        self.assertNotIn(b"leaflet", admin_page.data.lower())
        self.assertIn(b"data-browser-key=", admin_page.data)
        self.assertIn(b'id="location-picker-map"', admin_page.data)
        self.assertIn(b"Click the map to select the pickup location.", admin_page.data)

        # Without GOOGLE_MAPS_API_KEY, missing coordinates do not call Google geocoding.
        self.app.config["GOOGLE_MAPS_API_KEY"] = ""
        with patch("backend.services.google_maps.geocode_address") as mock_geo:
            missing = self.client.post("/api/admin/locations", json={
                "type": "BUS_STOP", "name": "No Coords Hub", "address": "123 Main St",
                "latitude": None, "longitude": None,
            }, headers=headers)
            self.assertEqual(missing.status_code, 400)
            self.assertIn("Click the map", missing.json["error"])
            mock_geo.assert_not_called()

        # Invalid coordinates are rejected clearly.
        for bad_lat, bad_lng in ((91, -122), (-91, -122), (37, 181), (37, -181), ("abc", -122), (37, None)):
            bad = self.client.post("/api/admin/locations", json={
                "type": "BUS_STOP", "name": "Bad Hub", "address": "123 Main St",
                "latitude": bad_lat, "longitude": bad_lng,
            }, headers=headers)
            self.assertEqual(bad.status_code, 400)

        # Valid coordinates work without Google API key and appear in both admin list and public map network.
        created = self.client.post("/api/admin/locations", json={
            "type": "BART",
            "name": "Sunnyvale Picker Hub",
            "address": "121 W Evelyn Ave",
            "latitude": 37.3781,
            "longitude": -122.0307,
            "parkingNotes": "Garage B",
            "bikeParkingNotes": "Bike lockers near entrance",
        }, headers=headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json["location"]["parkingNotes"], "Garage B")
        self.assertEqual(created.json["location"]["bikeParkingNotes"], "Bike lockers near entrance")

        admin_list = self.client.get("/api/admin/locations").json["locations"]
        self.assertTrue(any(loc["name"] == "Sunnyvale Picker Hub" for loc in admin_list))
        map_network = self.client.get("/api/map/network").json["hubs"]
        self.assertTrue(any(hub["name"] == "Sunnyvale Picker Hub" for hub in map_network))

        # When GOOGLE_MAPS_API_KEY is configured and coords are omitted, geocoding works cleanly.
        self.app.config["GOOGLE_MAPS_API_KEY"] = "configured-key"
        with patch("backend.services.google_maps.geocode_address", return_value={"lat": 37.7929, "lng": -122.397}) as mock_geo:
            geocoded = self.client.post("/api/admin/locations", json={
                "type": "COMPANY",
                "name": "Geocoded Campus",
                "address": "1 Market St, San Francisco",
            }, headers=headers)
            self.assertEqual(geocoded.status_code, 201)
            self.assertAlmostEqual(geocoded.json["location"]["latitude"], 37.7929, places=4)
            mock_geo.assert_called_once()

    def test_fleet_coordinates_and_employee_pii_authorization(self):
        with self.app.app_context():
            other = User(
                name="Other Employee",
                address="999 Secret Ln, San Jose, CA",
                email="other@example.com",
                role="EMPLOYEE",
            )
            other.set_password("Other employee passphrase!")
            db.session.add(other)
            db.session.commit()
            other_id = other.id

        csrf = self.login_as("admin@example.com", "Admin long passphrase!")
        headers = {"X-CSRF-Token": csrf}
        hub = self.client.post("/api/admin/locations", json={
            "type": "BUS_STOP", "name": "Test Hub", "address": "1 Hub Way",
            "latitude": 37.37, "longitude": -122.03,
        }, headers=headers).json["location"]
        shuttle = self.client.post("/api/admin/shuttles", json={
            "name": "Fleet-1", "capacity": 10, "latitude": 37.36, "longitude": -122.02,
        }, headers=headers).json["shuttle"]
        route = self.client.post("/api/admin/routes", json={
            "name": "Private Route", "shuttleId": shuttle["id"], "driverUserId": self.driver_id,
            "pickupLocationId": hub["id"], "departureTime": "08:00", "arrivalTime": "08:30",
            "routeType": "SHUTTLE",
        }, headers=headers).json["route"]
        self.client.patch(
            f"/api/admin/employees/{other_id}",
            json={"pickupLocationId": hub["id"], "shuttleRouteId": route["id"]},
            headers=headers,
        )

        # Admins can see shuttle coordinates and employee PII/assignments.
        self.assertEqual(self.client.get("/api/map/shuttles").status_code, 200)
        admin_roster = self.client.get("/api/admin/employees").json["employees"]
        other_rec = next(item for item in admin_roster if item["userId"] == other_id)
        self.assertEqual(other_rec["address"], "999 Secret Ln, San Jose, CA")
        self.assertEqual(other_rec["shuttleRouteId"], route["id"])

        # Anonymous callers are rejected from fleet coordinates and all employee PII/admin routes.
        with self.client.session_transaction() as sess:
            sess.clear()
        self.assertEqual(self.client.get("/api/map/shuttles").status_code, 401)
        for path in (
            "/api/admin/employees",
            f"/api/admin/employees/{other_id}",
            "/api/admin/monitoring",
            "/api/admin/routes",
            "/api/admin/fleet-plans/inputs",
            "/api/employee/profile",
        ):
            self.assertEqual(self.client.get(path).status_code, 401)

        # Public network endpoint exposes aggregate counts only, never employee PII or assignments.
        network_json = self.client.get("/api/map/network").data.decode()
        self.assertNotIn("999 Secret Ln", network_json)
        self.assertNotIn("other@example.com", network_json)
        self.assertNotIn("Other Employee", network_json)

        # Employees and drivers can view shuttle coordinates, but cannot view employee PII or assignments.
        for email, pw in (
            ("eva@example.com", "Employee long passphrase!"),
            ("driver@example.com", "Driver long passphrase!"),
        ):
            role_csrf = self.login_as(email, pw)
            self.assertEqual(self.client.get("/api/map/shuttles").status_code, 200)
            self.assertEqual(self.client.get("/api/admin/employees").status_code, 403)
            self.assertEqual(self.client.get(f"/api/admin/employees/{other_id}").status_code, 403)
            self.assertEqual(
                self.client.patch(
                    f"/api/admin/employees/{other_id}",
                    json={"address": "Tampered"},
                    headers={"X-CSRF-Token": role_csrf},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.delete(
                    f"/api/admin/employees/{other_id}",
                    headers={"X-CSRF-Token": role_csrf},
                ).status_code,
                403,
            )
            self.assertEqual(self.client.get("/api/admin/fleet-plans/inputs").status_code, 403)

        # Signed-in employee profile returns only their own info, never another employee's.
        self.login_as("eva@example.com", "Employee long passphrase!")
        eva_profile = self.client.get("/api/employee/profile").json
        self.assertEqual(eva_profile["home"]["address"], "3 Home St")
        self.assertIsNone(eva_profile["assignedRoute"])
        self.assertNotIn("999 Secret Ln", str(eva_profile))

    def test_admin_driver_creation_management_and_authorization(self):
        # Non-admins cannot create, update, or delete drivers.
        self.assertEqual(self.client.post("/api/admin/drivers", json={}).status_code, 401)
        emp_csrf = self.login_as("eva@example.com", "Employee long passphrase!")
        self.assertEqual(self.client.post("/api/admin/drivers", json={}, headers={"X-CSRF-Token": emp_csrf}).status_code, 403)

        admin_csrf = self.login_as("admin@example.com", "Admin long passphrase!")
        headers = {"X-CSRF-Token": admin_csrf}
        created = self.client.post("/api/admin/drivers", json={
            "name": "Morgan Driver",
            "email": "Morgan.Driver@example.com",
            "address": "200 Yard Way, San Jose, CA",
            "password": "Driver strong passphrase!",
        }, headers=headers)
        self.assertEqual(created.status_code, 201)
        driver = created.json["driver"]
        self.assertEqual(driver["role"], "DRIVER")
        self.assertEqual(driver["email"], "morgan.driver@example.com")
        self.assertTrue(driver["isActive"])

        # Duplicate emails and weak passwords are rejected.
        self.assertEqual(self.client.post("/api/admin/drivers", json={
            "name": "Dup", "email": "morgan.driver@example.com",
            "address": "1 Yard", "password": "Driver strong passphrase!",
        }, headers=headers).status_code, 409)
        self.assertEqual(self.client.post("/api/admin/drivers", json={
            "name": "Short Pw", "email": "short@example.com",
            "address": "1 Yard", "password": "short",
        }, headers=headers).status_code, 400)

        # New driver can log in and open /driver/tracking, but not /admin.
        self.login_as("morgan.driver@example.com", "Driver strong passphrase!")
        self.assertEqual(self.client.get("/driver/tracking").status_code, 200)
        self.assertEqual(self.client.get("/admin").status_code, 403)

        # Assigning a route blocks deleting or deactivating the driver until unassigned.
        admin_csrf = self.login_as("admin@example.com", "Admin long passphrase!")
        headers = {"X-CSRF-Token": admin_csrf}
        hub = self.client.post("/api/admin/locations", json={
            "type": "BART", "name": "Depot Hub", "address": "1 Depot St",
            "latitude": 37.37, "longitude": -122.03,
        }, headers=headers).json["location"]
        shuttle = self.client.post("/api/admin/shuttles", json={
            "name": "Shuttle D1", "capacity": 8, "latitude": 37.37, "longitude": -122.03,
        }, headers=headers).json["shuttle"]
        route = self.client.post("/api/admin/routes", json={
            "name": "Driver Route", "shuttleId": shuttle["id"], "driverUserId": driver["id"],
            "pickupLocationId": hub["id"], "departureTime": "07:00", "arrivalTime": "07:45",
        }, headers=headers).json["route"]
        self.assertEqual(self.client.delete(f"/api/admin/drivers/{driver['id']}", headers=headers).status_code, 409)
        self.assertEqual(self.client.patch(f"/api/admin/drivers/{driver['id']}", json={"isActive": False}, headers=headers).status_code, 409)

        self.client.delete(f"/api/admin/routes/{route['id']}", headers=headers)
        deactivated = self.client.patch(f"/api/admin/drivers/{driver['id']}", json={"isActive": False}, headers=headers)
        self.assertEqual(deactivated.status_code, 200)
        self.assertFalse(deactivated.json["driver"]["isActive"])

        deleted = self.client.delete(f"/api/admin/drivers/{driver['id']}", headers=headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json, {"deleted": True})

    def test_employee_can_update_own_profile_and_password(self):
        csrf = self.login_as("eva@example.com", "Employee long passphrase!")
        headers = {"X-CSRF-Token": csrf}

        # Duplicate email owned by another account is rejected.
        dup = self.client.patch("/api/employee/profile", json={"email": "driver@example.com"}, headers=headers)
        self.assertEqual(dup.status_code, 409)

        # Wrong currentPassword or too-short newPassword is rejected.
        wrong_pw = self.client.patch("/api/employee/profile", json={
            "currentPassword": "Wrong current passphrase",
            "newPassword": "Brand new long passphrase!",
        }, headers=headers)
        self.assertEqual(wrong_pw.status_code, 403)

        short_pw = self.client.patch("/api/employee/profile", json={
            "currentPassword": "Employee long passphrase!",
            "newPassword": "short",
        }, headers=headers)
        self.assertEqual(short_pw.status_code, 400)

        # Updating name, email, and password succeeds and updates login credentials.
        updated = self.client.patch("/api/employee/profile", json={
            "name": "Eva Updated",
            "email": "Eva.New@example.com",
            "currentPassword": "Employee long passphrase!",
            "newPassword": "Eva brand new passphrase!",
        }, headers=headers)
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json["user"]["name"], "Eva Updated")
        self.assertEqual(updated.json["user"]["email"], "eva.new@example.com")

        # Can log in with the new credentials cleanly.
        self.login_as("eva.new@example.com", "Eva brand new passphrase!")
        self.assertEqual(self.client.get("/api/employee/profile").json["user"]["name"], "Eva Updated")


class AssignmentInvariantTest(unittest.TestCase):
    """Admin edits must not leave routes, riders, or tracking in hidden inconsistent states."""

    setUp = AdminAndEmployeeApiTest.setUp
    cleanup = AdminAndEmployeeApiTest.cleanup
    login_as = AdminAndEmployeeApiTest.login_as

    def network(self, headers):
        hub = self.client.post("/api/admin/locations", json={"type": "BART", "name": "Hub A", "address": "1 A St", "latitude": 37.4, "longitude": -122.0}, headers=headers).json["location"]
        hub_b = self.client.post("/api/admin/locations", json={"type": "BUS_STOP", "name": "Hub B", "address": "2 B St", "latitude": 37.41, "longitude": -122.01}, headers=headers).json["location"]
        shuttle = self.client.post("/api/admin/shuttles", json={"name": "S1", "capacity": 4, "latitude": 37.4, "longitude": -122.0}, headers=headers).json["shuttle"]
        route = self.client.post("/api/admin/routes", json={
            "name": "  ", "shuttleId": shuttle["id"], "driverUserId": self.driver_id, "pickupLocationId": hub["id"],
            "departureTime": "07:00", "arrivalTime": "07:30",
        }, headers=headers)
        self.assertEqual(route.status_code, 201)
        return hub, hub_b, shuttle, route.json["route"]

    def test_route_name_is_normalized_and_stops_are_unique(self):
        headers = {"X-CSRF-Token": self.login_as("admin@example.com", "Admin long passphrase!")}
        hub, hub_b, _, route = self.network(headers)
        self.assertEqual(route["name"], f"Route {route['id']}")
        url = f"/api/admin/routes/{route['id']}"
        for stops in ([{"pickupLocationId": hub["id"]}],
                      [{"pickupLocationId": hub_b["id"]}, {"pickupLocationId": hub_b["id"]}]):
            self.assertEqual(self.client.patch(url, json={"stops": stops}, headers=headers).status_code, 400)
        self.assertEqual(self.client.patch(url, json={"isActive": "no"}, headers=headers).status_code, 400)
        self.assertEqual(self.client.patch(url, json={"name": 7}, headers=headers).status_code, 400)

    def test_driver_role_and_rider_assignment_stay_consistent(self):
        headers = {"X-CSRF-Token": self.login_as("admin@example.com", "Admin long passphrase!")}
        hub, _, _, route = self.network(headers)
        driver_url = f"/api/admin/employees/{self.driver_id}"
        self.assertEqual(self.client.patch(driver_url, json={"role": "ADMIN"}, headers=headers).status_code, 400)
        self.assertEqual(self.client.patch(driver_url, json={"role": "EMPLOYEE"}, headers=headers).status_code, 409)
        self.assertEqual(self.client.patch(driver_url, json={"isActive": False}, headers=headers).status_code, 409)

        emp_url = f"/api/admin/employees/{self.emp_id}"
        assigned = self.client.patch(emp_url, json={"pickupLocationId": hub["id"], "shuttleRouteId": route["id"]}, headers=headers)
        self.assertEqual(assigned.status_code, 200)
        promoted = self.client.patch(emp_url, json={"role": "DRIVER"}, headers=headers)
        self.assertEqual(promoted.status_code, 200)
        self.assertIsNone(promoted.json["employee"]["shuttleRouteId"])
        self.assertEqual(self.client.get("/api/admin/monitoring").json["routes"][0]["assignedRiders"], 0)
        self.assertEqual(self.client.patch(emp_url, json={"shuttleRouteId": route["id"]}, headers=headers).status_code, 400)

    def test_existing_assignment_survives_route_deactivation(self):
        headers = {"X-CSRF-Token": self.login_as("admin@example.com", "Admin long passphrase!")}
        hub, hub_b, _, route = self.network(headers)
        emp_url = f"/api/admin/employees/{self.emp_id}"
        self.client.patch(emp_url, json={"pickupLocationId": hub["id"], "shuttleRouteId": route["id"]}, headers=headers)
        self.client.patch(f"/api/admin/routes/{route['id']}", json={"isActive": False}, headers=headers)
        kept = self.client.patch(emp_url, json={"pickupLocationId": hub_b["id"], "shuttleRouteId": route["id"]}, headers=headers)
        self.assertEqual(kept.status_code, 200)
        self.assertEqual(kept.json["employee"]["shuttleRouteId"], route["id"])

        emp_headers = {"X-CSRF-Token": self.login_as("eva@example.com", "Employee long passphrase!")}
        profile = self.client.get("/api/employee/profile", headers=emp_headers).json
        self.assertFalse(profile["assignedRoute"]["isActive"])

    def test_failed_geocode_clears_previous_home_coordinates(self):
        headers = {"X-CSRF-Token": self.login_as("eva@example.com", "Employee long passphrase!")}
        self.client.put("/api/employee/home-address", json={"address": "Old", "latitude": 37.3, "longitude": -121.9}, headers=headers)
        with patch("backend.services.google_maps.geocode_address", return_value=None):
            moved = self.client.put("/api/employee/home-address", json={"address": "New place"}, headers=headers)
        self.assertEqual(moved.status_code, 200)
        self.assertIsNone(moved.json["home"]["latitude"])
        self.assertIn("warning", moved.json)

    def test_login_matches_mixed_case_stored_email(self):
        with self.app.app_context():
            db.session.get(User, self.emp_id).email = "Eva@Example.com"
            db.session.commit()
        self.login_as("eva@example.com", "Employee long passphrase!")

    def test_deleting_tracked_route_clears_trip_progress(self):
        from backend.models import Shuttle
        headers = {"X-CSRF-Token": self.login_as("admin@example.com", "Admin long passphrase!")}
        _, _, shuttle, route = self.network(headers)
        with self.app.app_context():
            vehicle = db.session.get(Shuttle, shuttle["id"])
            vehicle.tracking_route_id, vehicle.last_stop_order = route["id"], 0
            db.session.commit()
        self.assertEqual(self.client.delete(f"/api/admin/routes/{route['id']}", headers=headers).status_code, 200)
        with self.app.app_context():
            vehicle = db.session.get(Shuttle, shuttle["id"])
            self.assertIsNone(vehicle.tracking_route_id)
            self.assertIsNone(vehicle.last_stop_order)

    def test_api_errors_are_json_everywhere(self):
        headers = {"X-CSRF-Token": self.login_as("admin@example.com", "Admin long passphrase!")}
        missing = self.client.get("/api/admin/does-not-exist")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("error", missing.json)
        self.assertEqual(self.client.get("/api/employee/nope").json.keys(), {"error"})
        self.assertEqual(self.client.patch(f"/api/admin/employees/{self.emp_id}", json={}).status_code, 403)
        too_long = self.client.post("/api/admin/locations", json={
            "type": "BART", "name": "x" * 256, "address": "1 A St", "latitude": 37.4, "longitude": -122.0,
        }, headers=headers)
        self.assertEqual(too_long.status_code, 400)
        self.assertIn("255", too_long.json["error"])
        self.assertEqual(self.client.post("/api/admin/shuttles", json={
            "name": 5, "capacity": 4, "latitude": 37.4, "longitude": -122.0,
        }, headers=headers).status_code, 400)

    def test_driver_with_routes_cannot_be_deleted(self):
        headers = {"X-CSRF-Token": self.login_as("admin@example.com", "Admin long passphrase!")}
        self.network(headers)
        self.assertEqual(self.client.get(f"/api/admin/employees/{self.driver_id}").json["employee"]["role"], "DRIVER")
        self.assertEqual(self.client.delete(f"/api/admin/employees/{self.driver_id}", headers=headers).status_code, 409)
        self.assertEqual(self.client.delete(f"/api/admin/employees/{self.admin_id}", headers=headers).status_code, 404)

    def test_employee_search_filters_roster(self):
        self.login_as("admin@example.com", "Admin long passphrase!")
        found = self.client.get("/api/admin/employees?q=Eva")
        self.assertEqual(found.status_code, 200)
        self.assertEqual([e["name"] for e in found.json["employees"]], ["Eva Employee"])
        self.assertEqual(self.client.get("/api/admin/employees?q=nobody").json["employees"], [])
