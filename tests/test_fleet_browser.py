"""Real Chromium -> Flask -> PostgreSQL fleet workflow.

Install backend/requirements.txt and playwright, then run "python -m playwright
install chromium". Set FLEET_TEST_DATABASE_URL to a PostgreSQL database on
which you can create a temporary schema. From the repository root run:
python -m unittest discover -s tests -p test_fleet_browser.py -v
An existing Chromium executable may be supplied in FLEET_CHROMIUM_EXECUTABLE.
FLEET_DEPLOY_DEMO_BASE_URL runs a read-only Analytics check on a demo deployment.
"""
import base64
import csv
from datetime import datetime, timedelta
from importlib.util import find_spec
import io
import json
import os
import re
import secrets
from threading import Thread
import unittest
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

from sqlalchemy import text
from werkzeug.serving import make_server

from backend.app import create_app
from backend.database import db
from backend.models import Company, Employee, PickupLocation, Shuttle, User
from fleet_postgres import fleet_database


@unittest.skipUnless(find_spec("playwright"), "Install the Playwright test dependency and Chromium")
class FleetBrowserFixture(unittest.TestCase):
    def setUp(self):
        from playwright.sync_api import sync_playwright

        url = self.enterContext(fleet_database())
        self.password = secrets.token_urlsafe(20)
        app = create_app({
            "SQLALCHEMY_DATABASE_URI": url, "SECRET_KEY": secrets.token_hex(32),
            "GOOGLE_MAPS_API_KEY": "", "GOOGLE_MAPS_BROWSER_API_KEY": "",
            "SESSION_COOKIE_SECURE": False, "DEMO_ACCESS": False, "DEMO_MODE": False,
        })
        self.app = app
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
        page.locator("#hub-heading, #admin-title, #splash-gate").first.wait_for(state="visible")
        return page


class FleetBrowserTest(FleetBrowserFixture):
    def test_admin_compares_and_publishes_then_employee_reads_personal_schedule(self):
        from playwright.sync_api import expect

        admin = self.sign_in("operator@example.com")
        admin.get_by_role("link", name="Admin portal", exact=True).click()
        admin.get_by_role("tab", name="Fleet", exact=True).click()
        panel = admin.locator("#fleet-planning")
        admin.get_by_role("link", name="Edit planning roster in Employees").click()
        expect(admin.get_by_role("button", name="Done", exact=True)).to_be_visible()
        admin.get_by_label("Include Off Shift in plan").uncheck()
        admin.get_by_label("Arrival deadline for West Rider").fill("08:35")
        admin.get_by_role("tab", name="Fleet", exact=True).click()
        panel.get_by_label("Arrive at office by").fill("08:45")
        panel.get_by_text("Planning options", exact=True).click()
        panel.get_by_label("Maximum walk to hub (minutes)").fill("9")
        panel.get_by_label("Available seats for Green Shuttle").fill("2")
        with admin.expect_response(lambda r: r.url.endswith("/fleet-plans/preview")) as preview:
            panel.get_by_role("button", name="Compare fleet plans").click()
        self.assertEqual(preview.value.status, 200)
        options = preview.value.json()["plans"]
        self.assertGreaterEqual(len(options), 2)
        expect(panel.locator(".fleet-option")).to_have_count(len(options))
        panel.get_by_text("Pickup demand", exact=True).click()
        expect(panel.locator("#fleet-demand")).to_be_visible()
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

        admin.get_by_role("tab", name="Overview").click()
        admin.locator("#coverage-list").get_by_role("button", name=stop["name"]).click()
        expect(admin.locator(".coverage-ring")).to_have_attribute("visibility", "visible")
        expect(admin.locator(".coverage-workers circle.assigned")).to_have_count(len(stop["riderIds"]))
        admin.locator("#monitoring-grid").get_by_role("button").first.click()
        expect(admin.locator("#route-report")).to_be_visible()
        expect(admin.locator("#report-body")).to_contain_text("No reports")
        admin.get_by_role("button", name="Close", exact=True).click()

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
        admin.get_by_role("tab", name="Fleet", exact=True).click()
        panel = admin.locator("#fleet-planning")
        count = panel.get_by_label("Number of shuttles")
        checks = panel.locator("#fleet-vehicles input[type=checkbox]")
        seats = panel.locator("#fleet-vehicles [data-value]")
        expect(count).to_have_value("2")
        expect(panel.locator("#fleet-seat-count")).to_have_text("5")
        expect(panel.locator("#fleet-roster-count")).to_have_text("5")
        expect(seats.first).to_be_hidden()
        count.select_option("1")
        panel.get_by_text("Planning options", exact=True).click()
        expect(checks.first).to_be_checked()
        expect(seats.last).to_be_disabled()

        checks.first.uncheck()
        expect(panel.locator("#fleet-seat-count")).to_have_text("0")
        expect(count).to_have_value("")
        checks.last.check()
        seats.last.fill("1")
        expect(panel.locator("#fleet-seat-count")).to_have_text("1")
        expect(panel.locator("#fleet-seat-note")).to_contain_text("4")
        expect(count).to_have_value("1")
        vehicle_id = int(panel.locator("#fleet-vehicles .fleet-list-row").last.get_attribute("data-id"))
        with admin.expect_response(lambda r: r.url.endswith("/fleet-plans/preview")) as preview:
            panel.get_by_role("button", name="Compare fleet plans").click()
        self.assertEqual(preview.value.status, 200)
        self.assertEqual(preview.value.request.post_data_json["shuttleIds"], [vehicle_id])
        self.assertEqual(preview.value.request.post_data_json["seatLimits"], {str(vehicle_id): 1})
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

    def test_plan_for_second_office_and_company_default(self):
        from playwright.sync_api import expect

        # Some existing rosters have a campus row for the same physical company HQ.
        with self.app.app_context():
            db.session.execute(text("""
                WITH campus AS (
                    INSERT INTO pickup_locations(name,type,address,latitude,longitude)
                    SELECT name,'COMPANY',address,latitude,longitude FROM company WHERE id=1
                    RETURNING id
                )
                UPDATE employees SET office_location_id = (SELECT id FROM campus)
                 WHERE user_id = (SELECT id FROM users WHERE name='East Rider')
            """))
            db.session.commit()
        admin = self.sign_in("operator@example.com")
        admin.get_by_role("link", name="Admin portal", exact=True).click()
        fleet_tab = admin.get_by_role("tab", name="Fleet", exact=True)
        fleet_tab.click()
        destination = admin.get_by_role("combobox", name="Office destination", exact=True)
        expect(destination).to_have_value("company")
        expect(destination.locator("option")).to_have_count(1)
        expect(admin.locator("#fleet-roster-count")).to_have_text("5")
        admin.get_by_role("button", name="Manage offices").click()
        offices = admin.locator("#fleet-offices")
        offices.get_by_role("button", name="Add office").click()
        offices.locator("#fleet-office-name").fill("North Campus")
        offices.locator("#fleet-office-address").fill("200 North Campus Drive, San Jose, CA")
        offices.locator("summary").filter(has_text="Coordinates").click()
        offices.locator("#fleet-office-lat").fill("37.39")
        offices.locator("#fleet-office-lng").fill("-121.99")
        with admin.expect_response(lambda r: r.url.endswith("/api/admin/locations") and r.request.method == "POST") as created:
            offices.get_by_role("button", name="Save office").click()
        self.assertEqual(created.value.status, 201)
        office_id = created.value.json()["location"]["id"]
        expect(destination).to_have_value(str(office_id))
        expect(admin.locator("#fleet-roster-count")).to_have_text("0")
        destination.select_option("company")

        admin.get_by_role("tab", name="Employees", exact=True).click()
        west = admin.locator("#employee-list tbody tr").filter(has_text="west.rider@example.com")
        west.get_by_role("button", name="Edit assignment").click()
        west.get_by_label("Office for West Rider").select_option(label="North Campus")
        west.get_by_role("button", name="Save assignment").click()
        expect(west.get_by_role("cell", name="North Campus", exact=True)).to_be_visible()
        admin.get_by_label("Show employees by office").select_option(str(office_id))
        expect(admin.locator("#employee-list tbody tr:not(.group-row)")).to_have_count(1)
        admin.get_by_role("button", name="Select riders for plan").click()
        expect(admin.locator("#employee-plan-status")).to_contain_text("North Campus")
        expect(admin.get_by_label("Include West Rider in plan")).to_be_checked()
        admin.get_by_role("button", name="Done", exact=True).click()

        fleet_tab.click()
        expect(destination).to_have_value(str(office_id))
        admin.get_by_role("link", name="Edit planning roster in Employees").click()
        expect(admin.get_by_label("Show employees by office")).to_have_value(str(office_id))
        expect(admin.locator("#employee-plan-status")).to_contain_text("North Campus")
        expect(admin.locator("#employee-plan-status")).to_contain_text("1 selected")
        expect(admin.locator("#employee-list tbody tr:not(.group-row)")).to_have_count(1)
        fleet_tab.click()
        expect(admin.locator("#fleet-roster-count")).to_have_text("1")
        with admin.expect_response(lambda r: r.url.endswith("/fleet-plans/preview")) as campus:
            admin.get_by_role("button", name="Compare fleet plans").click()
        self.assertEqual(campus.value.status, 200)
        rider_id = next(uid for uid, email in self.emails.items() if email == "west.rider@example.com")
        self.assertEqual(campus.value.request.post_data_json["employeeIds"], [rider_id])
        self.assertEqual(campus.value.json()["destination"]["id"], office_id)
        self.assertEqual(campus.value.json()["destination"]["name"], "North Campus")
        expect(admin.locator("#fleet-results")).to_be_visible()

        offices.get_by_role("button", name="Use South Campus in plan").click()
        expect(destination).to_have_value("company")
        expect(admin.locator("#fleet-results")).to_be_hidden()
        expect(admin.locator("#fleet-roster-count")).to_have_text("4")
        with admin.expect_response(lambda r: r.url.endswith("/fleet-plans/preview")) as default:
            admin.get_by_role("button", name="Compare fleet plans").click()
        self.assertEqual(default.value.status, 200)
        self.assertIsNone(default.value.request.post_data_json["destinationId"])
        self.assertNotIn(rider_id, default.value.request.post_data_json["employeeIds"])
        self.assertEqual(default.value.json()["destination"]["name"], "South Campus")

        destination.select_option(str(office_id))
        admin.get_by_role("button", name="Compare fleet plans").click()
        admin.locator("#fleet-options").get_by_role("radio").first.check()
        admin.get_by_role("button", name="Publish selected plan").click()
        expect(admin.locator("#fleet-status")).to_contain_text("assigned 1")
        rider = self.sign_in("west.rider@example.com")
        expect(rider.locator("#employee-assignment")).to_contain_text("North Campus")

    def test_employee_selection_toolbar_preserves_the_plan_on_mobile(self):
        from playwright.sync_api import expect

        admin = self.sign_in("operator@example.com")
        admin.set_viewport_size({"width": 390, "height": 844})
        admin.get_by_role("tab", name="Employees", exact=True).click()
        start = admin.get_by_role("button", name="Select riders for plan", exact=True)
        done = admin.get_by_role("button", name="Done", exact=True)
        summary = admin.locator("#employee-plan-status")
        start.click()
        expect(summary).to_contain_text("South Campus")
        expect(summary).to_contain_text("5 selected")
        search = admin.get_by_label("Search employees")
        search.fill("west.rider")
        west = admin.get_by_label("Include West Rider in plan")
        deadline = admin.get_by_label("Arrival deadline for West Rider")
        expect(west).to_be_checked()
        expect(admin.get_by_label("Include East Rider in plan")).to_have_count(0)
        for control in (west, deadline):
            bounds = control.bounding_box()
            self.assertGreaterEqual(bounds["x"], 0)
            self.assertLessEqual(bounds["x"] + bounds["width"], 390)
        deadline.fill("08:25")
        west.uncheck()
        expect(summary).to_contain_text("4 selected")
        search.fill("east.rider")
        expect(admin.get_by_label("Include East Rider in plan")).to_be_checked()
        expect(summary).to_contain_text("4 selected")
        done.click()
        expect(start).to_be_visible()
        expect(admin.get_by_label("Include East Rider in plan")).to_have_count(0)

        start.click()
        search.fill("west.rider")
        expect(west).not_to_be_checked()
        expect(deadline).to_be_disabled()
        expect(summary).to_contain_text("4 selected")
        west.check()
        expect(deadline).to_have_value("08:25")
        expect(summary).to_contain_text("5 selected")
        done.click()
        admin.get_by_role("tab", name="Fleet", exact=True).click()
        expect(admin.locator("#fleet-roster-count")).to_have_text("5")

    def test_unserved_roster_cannot_publish_and_changes_invalidate_preview(self):
        from playwright.sync_api import expect

        admin = self.sign_in("operator@example.com")
        admin.get_by_role("link", name="Admin portal", exact=True).click()
        admin.get_by_role("tab", name="Fleet", exact=True).click()
        panel = admin.locator("#fleet-planning")
        admin.get_by_role("link", name="Edit planning roster in Employees").click()
        for name in ["West Rider", "East Rider", "No Coordinates", "Off Shift"]:
            admin.get_by_label("Include " + name + " in plan").uncheck()
        admin.get_by_role("tab", name="Fleet", exact=True).click()
        panel.get_by_role("button", name="Compare fleet plans").click()
        expect(panel.locator("#fleet-status")).to_contain_text("No riders can be served")
        panel.get_by_text("Pickup demand", exact=True).click()
        expect(panel.locator("#fleet-demand")).to_be_visible()
        expect(panel.locator("#fleet-demand")).to_contain_text("Distant Rider")
        expect(panel.get_by_role("button", name="Publish selected plan")).to_be_disabled()

        admin.get_by_role("link", name="Edit planning roster in Employees").click()
        admin.get_by_label("Include West Rider in plan").check()
        admin.get_by_role("tab", name="Fleet", exact=True).click()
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
        admin.get_by_role("tab", name="Fleet", exact=True).click()
        company = admin.locator("#company-form")
        form = admin.locator("#shuttle-form")
        expect(company).to_be_hidden()
        expect(form).to_be_hidden()
        admin.get_by_text("Company destination", exact=True).click()
        company.get_by_label("Company name").fill("South Campus HQ")
        company.get_by_role("button", name="Save company destination").click()
        expect(company.get_by_role("status")).to_have_text("Company destination saved.")
        admin.get_by_text("Shuttle vehicles", exact=True).click()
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
        expect(location).to_be_hidden()
        admin.locator("summary").filter(has_text="Add pickup location").click()
        location.get_by_label("Location type").select_option("COMPANY")
        location.locator("#location-name").fill("Office Gate")
        location.locator("#location-address").fill("Test Office")
        location.locator("#location-lat").fill("37.32")
        location.locator("#location-lng").fill("-122.00")
        location.get_by_role("button", name="Add pickup location").click()
        expect(admin.locator("#location-list")).to_contain_text("Office Gate")
        expect(admin.locator("#route-form")).to_be_hidden()
        admin.locator("summary").filter(has_text="Add route").click()
        admin.locator("#route-destination").select_option(label="Office Gate (#3)")
        admin.locator("#route-name").fill("Office Express")
        admin.locator("#route-shuttle").select_option(str(vehicle))
        admin.locator("#route-driver").select_option(str(driver_id))
        admin.locator("#route-origin").select_option(label="West Station (#1)")
        admin.locator("#route-form button[type=submit]").click()
        expect(admin.locator("#route-list")).to_contain_text("Office Express")
        admin.get_by_role("tab", name="Employees").click()
        employee = admin.locator("#employee-list tbody tr:not(.group-row)").filter(has_text="west.rider@example.com")
        expect(employee.get_by_role("button", name="Save assignment")).to_be_hidden()
        employee.get_by_text("Edit assignment", exact=True).click()
        employee.get_by_label("Pickup hub for West Rider").select_option(label="West Station")
        employee.get_by_label("Shuttle route for West Rider").select_option(label="Office Express (07:30)")
        employee.get_by_role("button", name="Save assignment").click()
        expect(employee).to_contain_text("West Station")
        selector = admin.get_by_label("Show employees by shuttle")
        selector.select_option(str(vehicle))
        expect(selector.locator("option:checked")).to_contain_text("West Station — Test Express (1)")
        expect(admin.locator("#employee-shuttle-hubs")).to_contain_text("West Station")
        expect(admin.locator("#employee-list tbody tr:not(.group-row)")).to_have_count(1)
        admin.get_by_label("Search employees").fill("east.rider")
        expect(admin.locator("#employee-list")).to_contain_text("No matching employees")
        admin.get_by_label("Search employees").fill("west.rider")
        expect(employee).to_be_visible()
        admin.context.close()
        rider = self.sign_in("west.rider@example.com")
        expect(rider.locator("#employee-assignment")).to_contain_text("Office Express")
        rider.get_by_role("tab", name="My shuttle").click()
        expect(rider.locator("#commute-plan-form")).to_have_count(0)
        expect(rider.locator("#employee-assignment")).to_be_visible()
        expect(rider.locator("#arrival-alert")).to_be_hidden()

        driver = self.sign_in("test.driver@example.com")
        expect(driver.locator("#splash-gate").get_by_role("button", name="Log out")).to_be_visible()
        token = driver.locator('form[action="/logout"] input[name="csrf_token"]').input_value()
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


class AnalyticsBrowserTest(FleetBrowserFixture):
    def open_analytics(self):
        page = self.sign_in("operator@example.com")
        page.get_by_role("link", name="Admin portal", exact=True).click()
        page.get_by_role("tab", name="Analytics", exact=True).click()
        page.locator("#history-results").wait_for(state="visible")
        return page

    def schedule_shuttles(self):
        with self.app.app_context():
            db.session.execute(text("""
                INSERT INTO shuttle_routes(shuttle_id,pickup_location_id,arrival_time,departure_time,route_type)
                    VALUES (1,1,'08:00','07:00','SHUTTLE'), (2,2,'08:00','07:00','SHUTTLE');
                UPDATE employees SET shuttle_route_id = 1 WHERE user_id IN
                    (SELECT id FROM users WHERE name = 'West Rider');
                UPDATE employees SET shuttle_route_id = 2 WHERE user_id IN
                    (SELECT id FROM users WHERE name IN ('East Rider', 'Distant Rider'));
            """))
            db.session.commit()

    def test_first_day_compares_shuttles_and_drills_into_seats(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        page = self.open_analytics()
        expect(page.locator("#history-summary")).to_contain_text("60.0%")
        expect(page.locator("#history-assigned")).to_have_text("3 / 5")
        expect(page.locator("#history-source")).to_have_count(0)
        expect(page.locator("#history-chart")).to_be_hidden()
        expect(page.locator("#history-trend-note")).to_be_visible()
        expect(page.locator("#history-donut")).to_be_visible()
        expect(page.locator("#history-rate")).to_have_text("60.0%")
        arc = page.locator("#history-donut .history-assigned-arc")
        expect(arc).to_have_attribute("stroke-dasharray", "60 40")
        expect(page.locator("#history-bars rect.history-seat-bar").first).to_be_visible()
        expect(page.locator("#history-highlights")).to_contain_text("Green Shuttle")
        expect(page.locator("#history-highlights")).to_contain_text("West Station")
        expect(page.locator("#history-open")).to_have_text("2")
        average = page.locator("#history-fleet-average")
        expect(average).to_contain_text("1.5 assigned")
        expect(average).to_contain_text("1 open")
        page.get_by_text("Compare all shuttles", exact=True).click()
        ranking = page.locator("#history-ranking")
        expect(ranking.get_by_role("button").first).to_contain_text("Green Shuttle")
        page.locator("#history-sort").select_option("fullest")
        bars = page.locator("#history-bars rect.history-seat-bar")
        expect(bars).to_have_count(2)
        full, partial = [bar.bounding_box()["width"] for bar in bars.all()]
        self.assertAlmostEqual(partial / full, 1 / 3, delta=0.015)
        expect(ranking.get_by_role("button").first).to_contain_text("Blue Shuttle")
        bars.first.click()
        expect(page.locator("#history-summary")).to_contain_text("100.0%")
        expect(page.locator("#history-open")).to_have_text("0")
        expect(page.locator("#history-rate")).to_have_text("100.0%")
        expect(arc).to_have_attribute("stroke-dasharray", "100 0")
        expect(bars).to_have_count(1)
        expect(page.locator("#history-ranking-title")).to_contain_text("Blue Shuttle")
        expect(page.locator("#history-shuttle option:checked")).to_have_text("Blue Shuttle")
        page.locator("#history-shuttle").select_option("")
        expect(page.locator("#history-summary")).to_contain_text("60.0%")

    def test_shuttle_selection_updates_charts_in_place(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        page = self.open_analytics()
        page.set_viewport_size({"width": 390, "height": 650})
        bar = page.locator("#history-bar-labels button").first
        bar.evaluate("button => button.scrollIntoView({block: 'center', behavior: 'instant'})")
        before = page.evaluate("window.scrollY")
        self.assertGreater(before, 150)
        pending = []
        page.route("**/api/admin/analytics/utilization?*shuttle=*", lambda route: pending.append(route))
        with page.expect_request(lambda r: "shuttle=" in r.url and "/analytics/utilization?" in r.url):
            bar.click()
        expect(page.locator("#history-results")).to_have_attribute("aria-busy", "true")
        expect(page.locator("#history-highlights")).to_be_visible()
        self.assertAlmostEqual(page.evaluate("window.scrollY"), before, delta=2)
        pending.pop().continue_()
        expect(page.locator("#history-ranking-title")).to_contain_text("Green Shuttle")
        expect(page.locator("#history-assigned")).to_have_text("1 / 3")
        self.assertAlmostEqual(page.evaluate("window.scrollY"), before, delta=2)

    def power_bi_rows(self, archive, columns):
        manifest = json.loads(archive.read("ShuttleScope.pbip"))
        self.assertTrue(manifest["artifacts"])
        model = json.loads(archive.read("ShuttleScope.SemanticModel/model.bim"))["model"]
        table = next(table for table in model["tables"] if table["name"] == "Utilization")
        self.assertEqual([column["name"] for column in table["columns"]], columns)
        partition = table["partitions"][0]["source"]["expression"]
        expression = "\n".join(partition) if isinstance(partition, list) else partition
        encoded = re.search(r'Binary\.FromText\("([A-Za-z0-9+/=]+)"', expression)
        self.assertIsNotNone(encoded, "The project must contain its own offline utilization data")
        charts = [json.loads(archive.read(path))["visual"]["visualType"]
                  for path in archive.namelist() if path.endswith("/visual.json")]
        self.assertTrue(any("bar" in chart.lower() for chart in charts), charts)
        self.assertIn("lineChart", charts)
        return json.loads(base64.b64decode(encoded.group(1), validate=True))

    def tableau_rows(self, archive, columns):
        workbook = ElementTree.fromstring(archive.read("Shuttle utilization.twb"))
        connection = workbook.find(".//connection[@class='textscan']")
        self.assertIsNotNone(connection, "The workbook must connect to its packaged data")
        data_file = connection.get("directory", "").strip("/") + "/" + connection.get("filename")
        self.assertEqual(data_file.lstrip("/"), "Data/utilization.csv")
        self.assertTrue(workbook.findall(".//worksheets/worksheet"))
        with archive.open("Data/utilization.csv") as stream:
            rows = csv.reader(io.TextIOWrapper(stream, encoding="utf-8-sig", newline=""))
            self.assertEqual(next(rows), columns)
            return list(rows)

    def test_mobile_capacity_report_downloads_match_the_selected_shuttle_and_days(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        with self.app.app_context():
            today = db.session.scalar(text("SELECT max(service_date) FROM shuttle_utilization"))
            db.session.execute(text("""
                INSERT INTO shuttle_utilization(shuttle_id,service_date,shuttle_name,capacity,assigned)
                SELECT shuttle_id, service_date - 10, shuttle_name, capacity, 0 FROM shuttle_utilization
            """))
            db.session.commit()
        page = self.open_analytics()
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#history-days").select_option("7")
        page.locator("#history-shuttle").select_option(label="Green Shuttle")
        expect(page.locator("#history-ranking-title")).to_contain_text("Green Shuttle")
        button = page.get_by_role("button", name="Generate report", exact=True)
        button.click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        links = [page.get_by_role("link", name=name, exact=True) for name in ("Power BI", "Tableau")]
        for link in links:
            expect(link).to_be_visible()
        formats = page.locator("#report-formats")
        expect(formats.get_by_role("link")).to_have_text(["Power BI", "Tableau"])
        bounds = formats.bounding_box()
        self.assertGreaterEqual(bounds["x"], 0)
        self.assertLessEqual(bounds["x"] + bounds["width"], 390)
        columns = ["Service date", "Shuttle ID", "Shuttle", "Scheduled seats", "Assigned seats", "Open seats"]
        expected = [
            ((today - timedelta(days=offset)).isoformat(), "1", "Green Shuttle", "3",
             "0" if offset else "1", "3" if offset else "2")
            for offset in range(6, -1, -1)
        ]
        for link, slug, suffix, read_rows in zip(
            links, ("powerbi", "tableau"), (".zip", ".twbx"), (self.power_bi_rows, self.tableau_rows)
        ):
            with self.subTest(file_type=slug):
                if not link.is_visible():
                    button.click()
                with page.expect_download() as pending:
                    link.click()
                download = pending.value
                url = urlsplit(download.url)
                self.assertEqual(url.path, "/api/admin/analytics/utilization/export/" + slug)
                self.assertEqual(parse_qs(url.query), {"days": ["7"], "shuttle": ["1"]})
                self.assertTrue(download.suggested_filename.lower().endswith(suffix), download.suggested_filename)
                self.assertIsNone(download.failure())
                with ZipFile(download.path()) as archive:
                    self.assertIsNone(archive.testzip())
                    rows = read_rows(archive, columns)
                self.assertEqual(sorted(tuple(map(str, row)) for row in rows), expected)
                expect(page.get_by_role("dialog")).to_have_count(0)

    def test_capacity_report_downloads_require_an_admin(self):
        rider = self.sign_in("west.rider@example.com")
        guest = self.browser.new_context()
        self.addCleanup(guest.close)
        for slug in ("powerbi", "tableau"):
            url = self.base + "/api/admin/analytics/utilization/export/" + slug + "?days=7"
            with self.subTest(file_type=slug):
                self.assertEqual(guest.request.get(url).status, 401)
                self.assertEqual(rider.request.get(url).status, 403)

    def test_visible_analytics_reflects_changed_assignments_without_manual_refresh(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        page = self.open_analytics()
        expect(page.locator("#history-assigned")).to_have_text("3 / 5")
        with self.app.app_context():
            db.session.execute(text("UPDATE employees SET shuttle_route_id = NULL WHERE shuttle_route_id = 1"))
            db.session.commit()
        page.clock.install()
        with page.expect_response(lambda response: "/analytics/utilization?" in response.url):
            page.clock.fast_forward(16000)
        expect(page.locator("#history-assigned")).to_have_text("2 / 5")
        expect(page.locator("#history-rate")).to_have_text("40.0%")

    def test_first_day_plots_physical_shuttles_over_the_daily_schedule(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        with self.app.app_context():
            db.session.execute(text("""
                UPDATE shuttle_routes SET departure_time='07:30', arrival_time='08:20' WHERE shuttle_id=2;
                INSERT INTO shuttle_routes(shuttle_id,pickup_location_id,arrival_time,departure_time,route_type)
                VALUES (1,1,'07:45','07:15','SHUTTLE')
            """))
            db.session.commit()
        page = self.open_analytics()
        plot = page.locator("#history-schedule-chart")
        expect(plot).to_be_visible()
        expect(page.locator("#history-chart")).to_be_hidden()
        expect(page.locator("#history-schedule-caption")).to_contain_text("2")
        self.assertGreater(plot.locator(".history-schedule-line").evaluate("line => line.getTotalLength()"), 0)
        disclosure = page.locator("details").filter(has=page.locator("#history-schedule-table"))
        disclosure.locator("summary").click()
        rows = page.locator("#history-schedule-table tbody tr")
        counts = rows.locator("td:last-child")
        expect(counts).to_have_text(["0", "1", "2", "1", "0", "0"])
        times = rows.locator("td:first-child").all_inner_texts()
        self.assertIn("7:30", times[2])
        self.assertIn("8:20", times[4])
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#history-shuttle").select_option(label="Blue Shuttle")
        expect(page.locator("#history-schedule-caption")).to_contain_text("Blue Shuttle")
        expect(counts).to_have_text(["0", "1", "0", "0"])
        self.assertIn("7:30", rows.nth(1).get_by_role("cell").first.inner_text())
        self.assertIn("8:20", rows.nth(2).get_by_role("cell").first.inner_text())
        bounds = plot.bounding_box()
        self.assertGreaterEqual(bounds["x"], 0)
        self.assertLessEqual(bounds["x"] + bounds["width"], 390)

    def test_fleet_benchmark_weights_each_shuttle_service_day_and_includes_full_vehicles(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        with self.app.app_context():
            db.session.execute(text("""
                INSERT INTO shuttle_utilization(shuttle_id, service_date, shuttle_name, capacity, assigned)
                SELECT shuttle_id, service_date - 2, shuttle_name,
                       CASE WHEN shuttle_name='Blue Shuttle' THEN 0 ELSE capacity END, 0
                  FROM shuttle_utilization
            """))
            db.session.commit()
        page = self.open_analytics()
        # Green runs three days and Blue runs one fully assigned day: eleven seats in four shuttle-days.
        average = page.locator("#history-fleet-average")
        expect(average).to_contain_text("0.8 assigned")
        expect(average).to_contain_text("2 open")
        page.locator("#history-sort").select_option("fullest")
        expect(average).to_contain_text("27.3%")
        benchmark = page.locator("#history-bars .history-benchmark")
        expect(benchmark).to_have_count(1)
        self.assertAlmostEqual(float(benchmark.get_attribute("x1").rstrip("%")), 100 * 3 / 11, delta=0.1)
        trend_average = page.locator("#history-chart .history-trend-average")
        self.assertAlmostEqual(float(trend_average.get_attribute("y1")), 100 - 100 * 3 / 11, delta=0.1)

    def test_historical_trend_reflects_period_and_selected_shuttle(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        with self.app.app_context():
            db.session.execute(text("""
                INSERT INTO shuttle_utilization(shuttle_id,service_date,shuttle_name,capacity,assigned)
                SELECT shuttle_id, service_date - 8, shuttle_name, capacity,
                       CASE WHEN shuttle_name = 'Green Shuttle' THEN 0 ELSE assigned END
                  FROM shuttle_utilization
            """))
            db.session.commit()
        page = self.open_analytics()
        expect(page.locator("#history-chart")).to_be_visible()
        expect(page.locator("#history-schedule-chart")).to_be_hidden()
        expect(page.locator("#history-summary")).to_contain_text("42.2%")
        page.locator("#history-days").select_option("7")
        expect(page.locator("#history-summary")).to_contain_text("42.9%")
        page.locator("#history-shuttle").select_option(label="Green Shuttle")
        expect(page.locator("#history-summary")).to_contain_text("4.8%")
        expect(page.locator("#history-assigned")).to_have_text("1 / 21")
        page.get_by_text("Daily counts", exact=True).click()
        day_rows = page.locator("#history-days-table tbody tr")
        expect(day_rows).to_have_count(7)
        expect(day_rows.first).to_contain_text("33.3%")

    def test_no_scheduled_seats_has_no_misleading_history(self):
        from playwright.sync_api import expect

        page = self.open_analytics()
        expect(page.locator("#history-chart")).to_be_hidden()
        expect(page.locator("#history-summary")).to_have_text("No scheduled seats in this period.")
        expect(page.locator("#history-rate")).to_have_text("—")
        expect(page.locator("#history-ranking").get_by_role("button")).to_have_count(0)
        expect(page.locator("#analytics")).not_to_contain_text("NaN")
        expect(page.locator("#history-summary")).not_to_contain_text("0.0%")

    def test_recorded_history_preserves_service_gaps_on_a_phone(self):
        from playwright.sync_api import expect

        self.schedule_shuttles()
        with self.app.app_context():
            db.session.execute(text("""
                INSERT INTO shuttle_utilization(shuttle_id, service_date, shuttle_name, capacity, assigned)
                SELECT shuttle_id, service_date - age, shuttle_name,
                       CASE WHEN age = 3 THEN 0 ELSE capacity END,
                       CASE WHEN age = 3 THEN 0 ELSE assigned END
                  FROM shuttle_utilization CROSS JOIN (VALUES (6), (3), (1)) AS changes(age)
            """))
            db.session.commit()
        page = self.open_analytics()
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#history-days").select_option("7")
        chart = page.locator("#history-chart")
        expect(chart).to_be_visible()
        expect(chart.locator(".history-points [title]")).to_have_count(5)
        path = chart.locator(".history-line").get_attribute("d")
        self.assertEqual(path.count("M"), 2, "The trend must break during two days without service")
        self.assertTrue(page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        ), "The page overflows horizontally at phone width")
        page.get_by_text("Daily counts", exact=True).click()
        rows = page.locator("#history-days-table tbody tr")
        expect(rows).to_have_count(7)
        expect(rows.nth(2).get_by_role("cell").nth(1)).to_have_text("0")

@unittest.skipUnless(os.environ.get("FLEET_DEPLOY_DEMO_BASE_URL"), "Set FLEET_DEPLOY_DEMO_BASE_URL for the Analytics deployment check")
@unittest.skipUnless(find_spec("playwright"), "Install Playwright and Chromium")
class AnalyticsDeploymentTest(unittest.TestCase):
    def test_deployed_charts_match_persisted_assignment_history(self):
        from playwright.sync_api import expect, sync_playwright

        base = os.environ["FLEET_DEPLOY_DEMO_BASE_URL"].rstrip("/")
        playwright = self.enterContext(sync_playwright())
        browser = playwright.chromium.launch(executable_path=os.environ.get("FLEET_CHROMIUM_EXECUTABLE"))
        self.addCleanup(browser.close)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(base + "/demo/admin", wait_until="domcontentloaded")
        with page.expect_response(lambda r: "/api/admin/analytics/utilization?" in r.url) as response:
            page.get_by_role("tab", name="Analytics", exact=True).click()
        self.assertEqual(response.value.status, 200)
        result = response.value.json()
        days = result["trend"]
        service = [day for day in days if day["capacity"] > 0]
        expect(page.locator("#history-results")).to_be_visible()
        expect(page.get_by_label("Data source")).to_have_count(0)
        if days:
            assigned = sum(day["assigned"] for day in days)
            seats = sum(day["capacity"] for day in days)
            expect(page.locator("#history-open")).to_have_text(f"{seats - assigned:,}")
            expect(page.locator("#history-assigned")).to_have_text(f"{assigned:,} / {seats:,}")
        if service:
            vehicles = result["shuttles"]
            vehicle_days = sum(row["days"] for row in vehicles)
            capacity = sum(row["capacity"] for row in vehicles)
            assigned = sum(row["assigned"] for row in vehicles)
            page.locator("#history-sort").select_option("fullest")
            caption = page.locator("#history-fleet-average").inner_text().replace(",", "")
            values = re.search(r"([\d.]+)% utilization · ([\d.]+) assigned and ([\d.]+) open", caption)
            self.assertIsNotNone(values, caption)
            usage, riders, open_seats = map(float, values.groups())
            self.assertAlmostEqual(usage, 100 * assigned / capacity, delta=0.051)
            self.assertAlmostEqual(riders, assigned / vehicle_days, delta=0.051)
            self.assertAlmostEqual(open_seats, (capacity - assigned) / vehicle_days, delta=0.051)
            ring = page.locator("#history-donut .history-assigned-arc")
            expect(ring).to_be_visible()
            self.assertEqual(ring.evaluate("arc => getComputedStyle(arc).fill"), "none")
            self.assertNotEqual(ring.evaluate("arc => getComputedStyle(arc).stroke"), "none")
        chart = page.locator("#history-chart")
        if len(service) >= 2:
            expect(chart).to_be_visible()
            expect(chart.locator(".history-points [title]")).to_have_count(len(service))
        else:
            expect(chart).to_be_hidden()
        daily = page.locator("#history-schedule-chart")
        if len(service) < 2 and result["schedule"]["peak"]:
            expect(daily).to_be_visible()
            self.assertGreater(daily.locator(".history-schedule-line").evaluate("line => line.getTotalLength()"), 0)
            table = page.locator("#history-schedule-table")
            page.locator("details").filter(has=table).locator("summary").click()
            expect(table.locator("tbody tr td:last-child")).to_have_text([
                str(point["shuttles"]) for point in result["schedule"]["points"]
            ])
        else:
            expect(daily).to_be_hidden()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
