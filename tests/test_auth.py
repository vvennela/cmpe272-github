import re
import unittest
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.app import create_app
from backend.database import db
from backend.models import Employee, User


class AccountTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-only-secret", "SQLALCHEMY_DATABASE_URI": "sqlite://", "RATELIMIT_ENABLED": False})
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def csrf(self, page="/login"):
        response = self.client.get(page)
        return re.search(rb'name="csrf_token" value="([^"]+)"', response.data).group(1).decode()

    def create_account(self, *, name="Test employee", email="commuter@example.com", address="1 Example Road", password="A long test passphrase!", role="EMPLOYEE", is_active=True):
        with self.app.app_context():
            user = User(name=name, address=address, email=email, role=role, is_active=is_active)
            user.set_password(password)
            db.session.add(user)
            db.session.flush()
            if role == "EMPLOYEE":
                db.session.add(Employee(user_id=user.id))
            db.session.commit()
            return user.id

    def login(self, email="commuter@example.com", password="A long test passphrase!", accept_json=True):
        headers = {"Accept": "application/json"} if accept_json else {}
        return self.client.post(
            "/login",
            data={"csrf_token": self.csrf("/login"), "email": email, "password": password},
            headers=headers,
        )

    def logout(self):
        with self.client.session_transaction() as session:
            token = session["csrf_token"]
        return self.client.post("/logout", data={"csrf_token": token})

    def test_public_signup_is_disabled_and_portal_is_login_only(self):
        self.assertEqual(self.client.get("/signup").status_code, 404)
        self.assertEqual(self.client.post("/signup", data={}).status_code, 404)
        splash = self.client.get("/").data
        self.assertIn(b'href="/login/employee"', splash)
        self.assertIn(b'href="/login/admin"', splash)
        self.assertNotIn(b'<form', splash)
        for page in ("/login", "/login/employee", "/login/admin"):
            html = self.client.get(page).data
            self.assertIn(f'action="{page}"'.encode(), html)
            self.assertNotIn(b"/signup", html)

    def test_role_specific_sign_in(self):
        self.create_account()
        self.create_account(email="admin@example.com", role="ADMIN")
        self.create_account(email="driver@example.com", role="DRIVER")

        def sign_in(page, email):
            return self.client.post(page, data={
                "csrf_token": self.csrf(page), "email": email, "password": "A long test passphrase!",
            }, headers={"Accept": "application/json"})

        self.assertEqual(sign_in("/login/admin", "commuter@example.com").status_code, 403)
        self.assertEqual(sign_in("/login/employee", "admin@example.com").status_code, 403)
        self.assertEqual(sign_in("/login/employee", "driver@example.com").json, {"redirect": "/"})
        self.logout()
        self.assertEqual(sign_in("/login/employee", "commuter@example.com").json, {"redirect": "/"})
        self.logout()
        self.assertEqual(sign_in("/login/admin", "admin@example.com").json, {"redirect": "/admin"})

    def test_login_normalizes_email_and_rotates_csrf(self):
        self.create_account()
        token = self.csrf("/login")
        response = self.client.post("/login", data={"csrf_token": token, "email": "COMMUTER@example.com", "password": "A long test passphrase!"})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "/")
        with self.client.session_transaction() as session:
            self.assertNotEqual(session["csrf_token"], token)
            self.assertIsInstance(session["user_id"], int)
        self.assertIn(b"Test employee", self.client.get("/").data)
        self.assertIn(b"Log out", self.client.get("/").data)
        self.assertNotIn(b"password_hash", response.data)

    def test_invalid_credentials_are_generic(self):
        self.create_account()
        token = self.csrf("/login")
        results = []
        for email in ("commuter@example.com", "missing@example.com"):
            response = self.client.post("/login", data={"csrf_token": token, "email": email, "password": "Wrong password"}, headers={"Accept": "application/json"})
            self.assertEqual(response.status_code, 401)
            results.append(response.json)
        self.assertEqual(results[0], results[1])
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_deactivated_account_cannot_log_in(self):
        self.create_account(is_active=False)
        response = self.login()
        self.assertEqual(response.status_code, 403)
        self.assertIn("deactivated", response.json["error"])

    def test_csrf_is_required_for_all_account_posts(self):
        for page in ("/login", "/logout"):
            for token in ("", "bad", "非ASCII"):
                response = self.client.post(page, data={"csrf_token": token}, headers={"Accept": "application/json"})
                self.assertEqual(response.status_code, 403)

    def test_logout_requires_post_and_removes_identity(self):
        self.create_account()
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.client.get("/logout").status_code, 405)
        response = self.logout()
        self.assertEqual(response.status_code, 303)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)
        home_html = self.client.get("/").data
        self.assertIn(b"Employee sign in", home_html)
        self.assertNotIn(b"Create account", home_html)

    def test_stale_user_session_becomes_anonymous(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 999
        self.assertEqual(self.client.get("/").status_code, 200)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_session_and_private_page_settings(self):
        response = self.client.get("/login")
        cookie = response.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.app.permanent_session_lifetime.total_seconds(), 8 * 3600)
        self.assertFalse(self.app.config["SESSION_REFRESH_EACH_REQUEST"])

    def test_auth_pages_do_not_echo_passwords_or_execute_html(self):
        html = self.client.post("/login", data={"csrf_token": self.csrf("/login"), "email": '<script>alert(1)</script>', "password": "DO-NOT-ECHO"}).data
        self.assertNotIn(b"DO-NOT-ECHO", html)
        self.assertNotIn(b"<script>alert(1)</script>", html)
        self.assertIn(b"&lt;script&gt;", html)

    def test_database_failure_returns_recoverable_error(self):
        token = self.csrf("/login")
        with patch("backend.routes.auth.db.session.execute", side_effect=OperationalError("query", {}, Exception("private-details"))):
            response = self.client.post("/login", data={"csrf_token": token, "email": "commuter@example.com", "password": "A long test passphrase!"}, headers={"Accept": "application/json"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"private-details", response.data)

    def test_missing_secret_disables_accounts_but_keeps_dashboard(self):
        self.app.config["SECRET_KEY"] = None
        self.assertEqual(self.client.get("/login").status_code, 503)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_login_ignores_external_redirect_targets(self):
        self.create_account()
        response = self.client.post("/login?next=https://example.org", data={"csrf_token": self.csrf("/login"), "email": "commuter@example.com", "password": "A long test passphrase!"})
        self.assertEqual(response.location, "/")

    def test_rate_limit_blocks_repeated_login_attempts(self):
        app = create_app({"TESTING": True, "SECRET_KEY": "rate-test-only", "SQLALCHEMY_DATABASE_URI": "sqlite://", "RATELIMIT_ENABLED": True})
        with app.app_context():
            db.create_all()
        client = app.test_client()
        token = re.search(rb'name="csrf_token" value="([^"]+)"', client.get("/login").data).group(1).decode()
        for _ in range(5):
            response = client.post("/login", data={"csrf_token": token, "email": "missing@example.com", "password": "Wrong"}, headers={"Accept": "application/json"})
            self.assertEqual(response.status_code, 401)
        response = client.post("/login", data={"csrf_token": token}, headers={"Accept": "application/json"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Too many", response.json["error"])
        with app.app_context():
            db.session.remove()
            db.engine.dispose()

    def test_large_form_returns_controlled_error(self):
        token = self.csrf("/login")
        for headers in ({"Accept": "application/json"}, {}):
            response = self.client.post("/login", data={"csrf_token": token, "email": "X" * 20000}, headers=headers)
            self.assertEqual(response.status_code, 413)
            self.assertIn(b"too large", response.data)

    def test_expired_signed_session_is_not_authenticated(self):
        import time
        user_id = self.create_account()
        serializer = self.app.session_interface.get_signing_serializer(self.app)
        old_time = time.time() - 9 * 3600
        with patch("itsdangerous.timed.time.time", return_value=old_time):
            expired_cookie = serializer.dumps({"user_id": user_id, "_permanent": True})
        self.client.set_cookie("session", expired_cookie)
        html = self.client.get("/").data
        self.assertNotIn(b"Log out", html)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_old_users_without_email_remain_valid_database_records(self):
        with self.app.app_context():
            user = User(name="Existing employee", address="Old Road", role="EMPLOYEE")
            user.set_password("A long test passphrase!")
            db.session.add(user)
            db.session.commit()
            self.assertIsNone(user.email)
        self.create_account()
        response = self.login()
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            self.assertEqual(db.session.query(User).count(), 2)

    def test_admin_dashboard_authorization(self):
        anonymous = self.client.get("/admin")
        self.assertEqual(anonymous.status_code, 302)
        self.assertEqual(anonymous.location, "/login")

        self.create_account()
        self.login()
        employee = self.client.get("/admin")
        self.assertEqual(employee.status_code, 403)
        self.assertIn(b"You do not have permission to access that page.", employee.data)

        with self.app.app_context():
            user = db.session.execute(db.select(User)).scalar_one()
            user.role = "ADMIN"
            for statement in (
                "CREATE TABLE IF NOT EXISTS pickup_locations (id INTEGER)",
                "CREATE TABLE IF NOT EXISTS shuttle_routes (id INTEGER)",
                "CREATE TABLE IF NOT EXISTS shuttles (id INTEGER)",
                "CREATE TABLE IF NOT EXISTS employees (id INTEGER)",
            ):
                db.session.execute(text(statement))
            db.session.commit()

        admin = self.client.get("/admin")
        self.assertEqual(admin.status_code, 200)
        self.assertIn(b'id="admin-title"', admin.data)
        self.assertIn(b'id="employee-list"', admin.data)

    def test_splash_gate_hides_dashboard_until_authenticated(self):
        anonymous = self.client.get("/")
        self.assertEqual(anonymous.status_code, 200)
        self.assertIn(b'id="splash-gate"', anonymous.data)
        self.assertIn(b"Employee sign in", anonymous.data)
        self.assertNotIn(b"Create account", anonymous.data)
        self.assertNotIn(b'id="workspace"', anonymous.data)
        self.assertNotIn(b'id="directions-form"', anonymous.data)

        self.create_account()
        self.login()
        signed_in = self.client.get("/")
        self.assertEqual(signed_in.status_code, 200)
        self.assertIn(b'id="workspace"', signed_in.data)
        self.assertNotIn(b'id="splash-gate"', signed_in.data)

        self.logout()
        after_logout = self.client.get("/")
        self.assertEqual(after_logout.status_code, 200)
        self.assertIn(b'id="splash-gate"', after_logout.data)
        self.assertNotIn(b'id="workspace"', after_logout.data)
