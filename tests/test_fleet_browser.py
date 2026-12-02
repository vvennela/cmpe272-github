"""Real Chromium -> Flask -> PostgreSQL fleet workflow.

Install backend/requirements.txt and playwright, then run "python -m playwright
install chromium". Set FLEET_TEST_DATABASE_URL to a PostgreSQL database on
which you can create a temporary schema. From the repository root run:
python -m unittest discover -s tests -p test_fleet_browser.py -v
An existing Chromium executable may be supplied in FLEET_CHROMIUM_EXECUTABLE.
"""
from datetime import datetime
from importlib.util import find_spec
import os
import secrets
from threading import Thread
import unittest

from werkzeug.serving import make_server

from backend.app import create_app
from backend.database import db
from backend.models import Company, Employee, PickupLocation, Shuttle, User
from fleet_postgres import fleet_database


@unittest.skipUnless(find_spec("playwright"), "Install the Playwright test dependency and Chromium")
class FleetBrowserTest(unittest.TestCase):
    def setUp(self):
        from playwright.sync_api import sync_playwright

        url = self.enterContext(fleet_database())
        self.password = secrets.token_urlsafe(20)
        app = create_app({
            "SQLALCHEMY_DATABASE_URI": url, "SECRET_KEY": secrets.token_hex(32),
            "GOOGLE_MAPS_API_KEY": "", "GOOGLE_MAPS_BROWSER_API_KEY": "",
            "SESSION_COOKIE_SECURE": False,
        })
        with app.app_context():
            self.addCleanup(db.engine.dispose)
            db.session.add(Company(id=1, name="South Campus", address="Test Office",
                                   latitude=37.32, longitude=-122.00))
            for name, lng in (("West Station", -122.04), ("East Station", -121.97)):
                db.session.add(PickupLocation(name=name, address=name, type="BUS_STOP",
                                              latitude=37.38, longitude=lng))
            db.session.add_all([
                Shuttle(name="Green Shuttle", capacity=3, latitude=37.38, longitude=-122.04),
                Shuttle(name="Blue Shuttle", capacity=2, latitude=37.38, longitude=-121.97),
            ])
            self.emails = {}
            for name, role, lat, lng in (
                ("Operator", "ADMIN", None, None), ("Test Driver", "DRIVER", None, None), ("West Rider", "EMPLOYEE", 37.38, -122.04),
                ("East Rider", "EMPLOYEE", 37.38, -121.97), ("Distant Rider", "EMPLOYEE", 37.80, -122.27),
                ("No Coordinates", "EMPLOYEE", None, None), ("Off Shift", "EMPLOYEE", 37.38, -122.04),
            ):
                email = name.lower().replace(" ", ".") + "@example.com"
                user = User(name=name, role=role, address=name + " St", email=email, latitude=lat, longitude=lng)
                user.set_password(self.password)
                db.session.add(user)
                db.session.flush()
                if role == "EMPLOYEE":
                    db.session.add(Employee(user_id=user.id))
                self.emails[user.id] = email
            db.session.commit()

        server = make_server("127.0.0.1", 0, app, threaded=True)
        self.base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)

        playwright = self.enterContext(sync_playwright())
        self.browser = playwright.chromium.launch(executable_path=os.environ.get("FLEET_CHROMIUM_EXECUTABLE"))
        self.addCleanup(self.browser.close)

    def sign_in(self, email):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        # Background map tiles are optional. All application traffic hits the real server.
        context.route("https://tile.openstreetmap.org/**", lambda route: route.abort())
        page = context.new_page()
        page.goto(self.base + "/login")
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password", exact=True).fill(self.password)
        page.locator("#account-submit").click()
        # Riders land on their commute dashboard and admins on the admin portal.
        page.locator("#hub-heading, #admin-title").first.wait_for(state="visible")
        return page

    def test_admin_compares_and_publishes_then_employee_reads_personal_schedule(self):
        from playwright.sync_api import expect

        admin = self.sign_in("operator@example.com")
        admin.get_by_role("link", name="Admin portal", exact=True).click()
        admin.get_by_role("tab", name="Fleet planning").click()
        panel = admin.locator("#fleet-planning")
        panel.get_by_label("Off Shift", exact=True).uncheck()
        panel.get_by_label("Arrival deadline for West Rider").fill("08:35")
        panel.get_by_label("Arrive at office by").fill("08:45")
        panel.get_by_label("Maximum walk to hub (minutes)").fill("9")
        panel.get_by_label("Available seats for Green Shuttle").fill("2")
        with admin.expect_response(lambda r: r.url.endswith("/fleet-plans/preview")) as preview:
            panel.get_by_role("button", name="Compare fleet plans").click()
        self.assertEqual(preview.value.status, 200)
        options = preview.value.json()["plans"]
        self.assertGreaterEqual(len(options), 2)
        expect(panel.locator(".fleet-option")).to_have_count(len(options))
        expect(panel.locator("#fleet-demand")).to_contain_text("Distant Rider")
        expect(panel.locator("#fleet-demand")).to_contain_text("No Coordinates")
        expect(panel.locator("#fleet-demand")).not_to_contain_text("Off Shift")
        self.assertGreater(len({p["metrics"]["vehicles"] for p in options}), 1)

        # Select the consolidated route. Read the intermediate rider's departure
        # from the preview so either geographic stop order is tested correctly.
        choice = next(p for p in options if any(len(r["stops"]) > 1 for r in p["routes"]))
        route = next(r for r in choice["routes"] if len(r["stops"]) > 1)
        stop = route["stops"][1]
        self.assertNotEqual(stop["departure"], route["departure"])
        self.assertLessEqual(route["arrival"], "08:35")
        self.assertEqual(choice["metrics"]["served"], 2)
        self.assertEqual(choice["metrics"]["unassigned"], 2)
        option = panel.locator(".fleet-option").filter(has=admin.get_by_role("radio", name=choice["label"], exact=True))
        option.get_by_text("Routes, pickup times and assignments").click()
        expect(option).to_contain_text(route["shuttleName"])
        expect(option).to_contain_text(stop["departure"] + " · " + stop["name"])
        expect(option).to_contain_text("Total shuttle driving")
        expect(option.locator("dt").filter(has_text="Average home-to-office time").locator("..").locator("dd")).to_have_text(
            str(choice["metrics"]["avgCommuteMinutes"]).removesuffix(".0") + " min"
        )
        option.get_by_role("radio").check()
        panel.get_by_role("button", name="Publish selected plan").click()
        expect(panel.locator("#fleet-status")).to_contain_text("assigned 2 employees")

        rider = self.sign_in(self.emails[stop["riderIds"][0]])
        assignment = rider.locator("#employee-assignment")
        pickup = datetime.strptime(stop["departure"], "%H:%M").strftime("%I:%M %p").lstrip("0")
        arrival = datetime.strptime(route["arrival"], "%H:%M").strftime("%I:%M %p").lstrip("0")
        expect(assignment).to_contain_text("Assigned pickup hub: " + stop["name"])
        expect(assignment).to_contain_text(route["shuttleName"])
        expect(assignment).to_contain_text("Your pickup departure: " + pickup)
        expect(assignment).to_contain_text("Expected office arrival: " + arrival + " · South Campus")
        expect(rider.get_by_role("link", name="Admin portal", exact=True)).to_have_count(0)

    def test_admin_selects_shuttle_count_for_preview_and_publish(self):
        from playwright.sync_api import expect

        admin = self.sign_in("operator@example.com")
        admin.get_by_role("link", name="Admin portal", exact=True).click()
        admin.get_by_role("tab", name="Fleet planning").click()
        panel = admin.locator("#fleet-planning")
        count = panel.get_by_label("Number of shuttles")
        checks = panel.locator("#fleet-vehicles input[type=checkbox]")
        seats = panel.locator("#fleet-vehicles [data-value]")
        expect(count).to_have_value("2")
        count.select_option("1")
        expect(checks.first).to_be_checked()
        expect(seats.last).to_be_disabled()

        checks.first.uncheck()
        expect(count).to_have_value("")
        checks.last.check()
        expect(count).to_have_value("1")
        vehicle_id = int(panel.locator("#fleet-vehicles .fleet-list-row").last.get_attribute("data-id"))
        with admin.expect_response(lambda r: r.url.endswith("/fleet-plans/preview")) as preview:
            panel.get_by_role("button", name="Compare fleet plans").click()
        self.assertEqual(preview.value.status, 200)
        self.assertEqual(preview.value.request.post_data_json["shuttleIds"], [vehicle_id])
        expect(panel.locator("#fleet-results")).to_be_visible()
        count.select_option("2")
        expect(checks.first).to_be_checked()
        expect(seats.first).to_be_enabled()
        expect(panel.locator("#fleet-results")).to_be_hidden()
        expect(panel.locator("#fleet-publish")).to_be_disabled()

        count.select_option("1")
        panel.get_by_role("button", name="Compare fleet plans").click()
        panel.get_by_role("radio").first.check()
        with admin.expect_response(lambda r: r.url.endswith("/fleet-plans/publish")) as published:
            panel.get_by_role("button", name="Publish selected plan").click()
        self.assertEqual(published.value.status, 200)
        self.assertEqual(len(published.value.json()["routeIds"]), 1)

    def test_unserved_roster_cannot_publish_and_changes_invalidate_preview(self):
        from playwright.sync_api import expect

        admin = self.sign_in("operator@example.com")
        admin.get_by_role("link", name="Admin portal", exact=True).click()
        admin.get_by_role("tab", name="Fleet planning").click()
        panel = admin.locator("#fleet-planning")
        for name in ["West Rider", "East Rider", "No Coordinates", "Off Shift"]:
            panel.get_by_label(name, exact=True).uncheck()
        panel.get_by_role("button", name="Compare fleet plans").click()
        expect(panel.locator("#fleet-status")).to_contain_text("No riders can be served")
        expect(panel.locator("#fleet-demand")).to_contain_text("Distant Rider")
        expect(panel.get_by_role("button", name="Publish selected plan")).to_be_disabled()

        panel.get_by_label("West Rider", exact=True).check()
        expect(panel.locator("#fleet-results")).to_be_hidden()
        panel.get_by_role("button", name="Compare fleet plans").click()
        panel.get_by_role("radio").first.check()
        expect(panel.get_by_role("button", name="Publish selected plan")).to_be_enabled()
        panel.get_by_label("Arrive at office by").fill("08:55")
        expect(panel.locator("#fleet-results")).to_be_hidden()
        expect(panel.locator("#fleet-publish")).to_be_disabled()

    def test_manage_vehicle_employee_commute_and_driver_arrival(self):
        from playwright.sync_api import expect

        admin = self.sign_in("operator@example.com")
        admin.get_by_role("link", name="Admin portal", exact=True).click()
        admin.get_by_role("tab", name="Company & vehicles").click()
        form = admin.locator("#shuttle-form")
        for label, value in [("Vehicle name / label", "Test Express"), ("Passenger capacity", "8"),
                             ("Latitude", "37.1"), ("Longitude", "-122.1")]:
            form.get_by_label(label).fill(value)
        with admin.expect_response(lambda r: r.url.endswith("/api/admin/shuttles") and r.request.method == "POST") as created:
            form.get_by_role("button", name="Add shuttle").click()
        vehicle = created.value.json()["shuttle"]["id"]
        expect(admin.locator("#shuttle-list")).to_contain_text("Test Express")
        driver_id = next(uid for uid, email in self.emails.items() if email == "test.driver@example.com")
        admin.get_by_role("tab", name="Hubs & routes").click()
        location = admin.locator("#location-form")
        location.get_by_label("Location type").select_option("COMPANY")
        location.locator("#location-name").fill("Office Gate")
        location.locator("#location-address").fill("Test Office")
        location.locator("#location-lat").fill("37.32")
        location.locator("#location-lng").fill("-122.00")
        location.get_by_role("button", name="Add pickup location").click()
        expect(admin.locator("#location-list")).to_contain_text("Office Gate")
        admin.locator("#route-destination").select_option(label="Office Gate (#3)")
        admin.locator("#route-name").fill("Office Express")
        admin.locator("#route-shuttle").select_option(str(vehicle))
        admin.locator("#route-driver").select_option(str(driver_id))
        admin.locator("#route-origin").select_option(label="West Station (#1)")
        admin.locator("#route-form button[type=submit]").click()
        expect(admin.locator("#route-list")).to_contain_text("Office Express")
        admin.get_by_role("tab", name="Employees").click()
        employee = admin.locator("#employee-list tbody tr:not(.group-row)").filter(has_text="west.rider@example.com")
        employee.get_by_label("Pickup hub for West Rider").select_option(label="West Station")
        employee.get_by_label("Shuttle route for West Rider").select_option(label="Office Express (07:30)")
        employee.get_by_role("button", name="Save assignment").click()
        expect(employee.get_by_label("Pickup hub for West Rider").locator("option:checked")).to_have_text("West Station")
        admin.context.close()
        rider = self.sign_in("west.rider@example.com")
        expect(rider.locator("#employee-assignment")).to_contain_text("Office Express")
        rider.get_by_role("tab", name="My shuttle").click()
        rider.get_by_text("Plan a multimodal trip").click()
        with rider.expect_response(lambda r: r.url.endswith("/api/commute/plan")) as planned:
            rider.locator("#plan-commute-btn").click()
        self.assertEqual(planned.value.status, 200)
        self.assertTrue(planned.value.json()["itineraries"])
        expect(rider.locator("#commute-results")).to_contain_text("SHUTTLE")
        expect(rider.locator("#arrival-alert")).to_be_hidden()

        driver = self.sign_in("test.driver@example.com")
        token = driver.locator('meta[name="csrf-token"]').get_attribute("content")
        result = driver.request.post(self.base + f"/api/admin/shuttles/{vehicle}/position",
                                     headers={"X-CSRF-Token": token},
                                     data={"latitude": 37.381, "longitude": -122.04})
        self.assertEqual(result.status, 200)
        driver.context.close()
        rider.reload()
        expect(rider.locator("#arrival-alert")).to_contain_text("Test Express is near West Station")
        expect(rider.locator("#arrival-alert")).to_contain_text("1 min")
        rider.context.close()
        other = self.sign_in("east.rider@example.com")
        expect(other.locator("#employee-assignment")).to_contain_text("No shuttle route assigned")
        expect(other.locator("#arrival-alert")).to_be_hidden()
