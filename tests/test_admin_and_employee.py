import re
import unittest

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
        self.login_as("eva@example.com", "Employee long passphrase!")
        self.assertEqual(self.client.get("/admin").status_code, 403)
        self.assertEqual(self.client.get("/api/admin/monitoring").status_code, 403)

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
