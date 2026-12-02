import unittest

from backend.app import create_app
from backend.database import db
from backend.repositories import user_repository

ACCOUNTS = {"rider": "rider@demo.test", "admin": "admin@demo.test", "driver": "driver@demo.test"}


class DemoRoleSwitchTest(unittest.TestCase):
    def make_app(self, demo=True):
        app = create_app({
            "TESTING": True, "SECRET_KEY": "demo-test-only", "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "RATELIMIT_ENABLED": False, "DEMO_MODE": demo, "DEMO_ACCOUNTS": ACCOUNTS,
        })
        with app.app_context():
            db.create_all()
            user_repository.create_employee_account(name="Demo Rider", address="1 A", email=ACCOUNTS["rider"],
                                                    password="x" * 20)
            user_repository.create_user(name="Demo Admin", address="1 A", email=ACCOUNTS["admin"],
                                        password="x" * 20, role="ADMIN")
            user_repository.create_user(name="Demo Driver", address="1 A", email=ACCOUNTS["driver"],
                                        password="x" * 20, role="DRIVER")
            db.session.commit()
        self.addCleanup(lambda: app.app_context().push() or db.engine.dispose())
        return app, app.test_client()

    def test_demo_is_404_outside_demo_mode(self):
        _, client = self.make_app(demo=False)
        self.assertEqual(client.get("/demo").status_code, 404)
        self.assertEqual(client.get("/demo/admin").status_code, 404)
        self.assertNotIn(b"Viewing as", client.get("/login").data)

    def test_roles_switch_without_credentials(self):
        _, client = self.make_app()
        rider = client.get("/demo")
        self.assertEqual((rider.status_code, rider.location), (303, "/"))
        self.assertEqual(client.get("/admin").status_code, 403)
        page = client.get("/")
        self.assertIn(b'aria-current="true">Rider', page.data)

        admin = client.get("/demo/admin?next=/driver/tracking")
        self.assertEqual(admin.location, "/driver/tracking")  # stays on the same page
        self.assertEqual(client.get("/demo/admin?next=/").location, "/admin")  # admins have no commute page
        self.assertEqual(client.get("/").location, "/admin")
        self.assertEqual(client.get("/admin").status_code, 200)
        self.assertIn(b'aria-current="true">Admin', client.get("/admin").data)

        back = client.get("/demo/rider?next=/admin")
        self.assertEqual(back.location, "/")  # riders cannot stay on the admin page
        self.assertEqual(client.get("/demo/driver").location, "/driver/tracking")

    def test_next_cannot_redirect_off_site(self):
        _, client = self.make_app()
        for target in ("https://evil.example", "//evil.example", "/admin/../x"):
            self.assertEqual(client.get("/demo/admin", query_string={"next": target}).location, "/admin")

    def test_missing_demo_account_is_created_with_unknown_password(self):
        app, client = self.make_app()
        app.config["DEMO_ACCOUNTS"] = {"rider": "fresh@demo.test", "admin": ACCOUNTS["rider"]}
        self.assertEqual(client.get("/demo/rider").status_code, 303)
        with app.app_context():
            user = user_repository.get_by_email("fresh@demo.test")
            self.assertEqual(user.role, "EMPLOYEE")
            self.assertIsNotNone(user.employee)
        # An existing account with the wrong role is never promoted.
        self.assertEqual(client.get("/demo/admin").status_code, 409)

    def test_demo_access_flag_enables_demo_without_class_demo_mode(self):
        app, client = self.make_app(demo=False)
        app.config["DEMO_ACCESS"] = True
        self.assertEqual(client.get("/demo/admin").location, "/admin")
        page = client.get("/admin").data
        self.assertIn(b"Demo access", page)
        self.assertNotIn(b"Simulated GPS", page)

if __name__ == "__main__":
    unittest.main()
