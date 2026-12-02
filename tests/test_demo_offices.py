import unittest
from pathlib import Path

from sqlalchemy import text

from backend.app import create_app
from backend.database import db
from backend.models import Employee, PickupLocation
from backend.services import admin_service, fleet_planning
from backend.services.demo_offices import seed_offices
from fleet_postgres import fleet_database

DATABASE = Path(__file__).resolve().parents[1] / "database"


class DemoOfficeTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "office-test", "DEMO_ACCESS": False,
                               "DEMO_MODE": False, "SQLALCHEMY_DATABASE_URI": self.enterContext(fleet_database())})
        self.enterContext(self.app.app_context())
        self.addCleanup(db.engine.dispose)
        db.session.execute(text((DATABASE / "example_network.sql").read_text()))

    def test_class_offices_persist_as_destinations_and_preserve_existing_assignments(self):
        original_assignments = db.session.execute(db.select(Employee.id, Employee.shuttle_route_id)).all()
        seed_offices()
        self.assertEqual(len(fleet_planning.inputs()["destinations"]), 1)
        self.app.config["DEMO_MODE"] = True
        seed_offices()
        db.session.commit()
        seed_offices()
        db.session.commit()
        inputs = fleet_planning.inputs()
        self.assertEqual({r["name"] for r in inputs["destinations"]}, {"Meta HQ", "San Francisco office", "Oakland office"})
        self.assertEqual(inputs["company"]["name"], "Meta HQ")
        self.assertEqual(len(inputs["employees"]), 4)
        for office in inputs["destinations"]:
            if office["name"] != "Meta HQ":
                self.assertEqual(sum(person["officeId"] == office["id"] for person in inputs["employees"]), 1)
        self.assertEqual({h["name"] for h in admin_service.fleet_analytics()["locations"]},
                         {"Sunnyvale Transit Center", "Berryessa / North San José"})
        for employee_id, route_id in original_assignments:
            self.assertEqual(db.session.get(Employee, employee_id).shuttle_route_id, route_id)

    def test_large_demo_uses_only_unassigned_sample_staff_and_preserves_edits(self):
        self.app.config["DEMO_ACCESS"] = True
        seed_offices()
        self.assertEqual(len(fleet_planning.inputs()["destinations"]), 1)
        db.session.execute(text((DATABASE / "example_employees.sql").read_text()))
        db.session.execute(text("""
            UPDATE employees SET shuttle_route_id=1, pickup_location_id=1
            WHERE user_id=(SELECT id FROM users WHERE email='employee-0001@bayarea.example.test')
        """))
        seed_offices()
        db.session.commit()
        for campus in db.session.scalars(db.select(PickupLocation).filter(
                PickupLocation.type == "COMPANY", PickupLocation.name != "Meta HQ")):
            employees = db.session.scalars(db.select(Employee).filter_by(office_location_id=campus.id)).all()
            self.assertEqual(len(employees), 8)
            for employee in employees:
                self.assertIsNone(employee.shuttle_route_id)
                self.assertTrue(employee.user.email.endswith("@bayarea.example.test"))
        edited = db.session.scalar(db.select(Employee).where(Employee.office_location_id.is_not(None)).limit(1))
        edited.office_location_id = None
        db.session.commit()
        seed_offices()
        db.session.commit()
        self.assertIsNone(edited.office_location_id)
        self.assertEqual(db.session.scalar(text("SELECT count(*) FROM employees WHERE shuttle_route_id=1")), 3)
        self.assertEqual(db.session.scalar(text("SELECT count(*) FROM employees WHERE office_location_id IS NOT NULL")), 15)
