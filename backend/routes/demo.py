"""Password-less role switching for demos: /demo, /demo/rider, /demo/admin.

Enabled by DEMO_ACCESS (local docker-compose.yml) or DEMO_MODE (the class demo app).
Otherwise every /demo URL is a 404, so a deployment never exposes password-less sign-in.
"""
import secrets

from flask import Blueprint, abort, current_app, redirect, request, url_for

from backend.database import db
from backend.repositories import user_repository
from backend.routes.auth import start_session
from backend.services import demo_motion
from backend.services.demo_offices import seed_offices

demo_bp = Blueprint("demo", __name__)

# Demo role -> (required account role, landing endpoint, pages that role may stay on).
DEMO_ROLES = {
    "rider": ("EMPLOYEE", "dashboard", {"/", "/home", "/find-a-hub"}),
    "admin": ("ADMIN", "admin.admin_portal", {"/home", "/find-a-hub", "/admin"}),
}
ACCOUNT_TO_DEMO_ROLE = {account: name for name, (account, _, _) in DEMO_ROLES.items()}
# Same accounts seed_demo.py creates for the class demo database.
DEFAULT_ACCOUNTS = {
    "rider": ("demo.rider@example.com", "Demo Rider"),
    "admin": ("demo.admin@example.com", "Demo Admin"),
}
DEMO_ADDRESS = "4th St and San Fernando St, San Jose, CA"
DEMO_RIDER_HOME = ("1 Washington Square, San Jose, CA", 37.335658, -121.882206)


def set_default_rider_home(user):
    if user.latitude is None or user.address == "100 Example Way, Sunnyvale, CA":
        user.address, user.latitude, user.longitude = DEMO_RIDER_HOME


def demo_enabled(config):
    return bool(config.get("DEMO_ACCESS") or config.get("DEMO_MODE"))


@demo_bp.before_request
def demo_only():
    if not demo_enabled(current_app.config):
        abort(404)


@demo_bp.app_context_processor
def demo_context():
    return {"demo_enabled": demo_enabled(current_app.config), "demo_roles": tuple(DEMO_ROLES),
            "demo_role_for": ACCOUNT_TO_DEMO_ROLE.get}


def _demo_account(role, account_role):
    """Find the role's demo account, creating it on first use with a password nobody knows."""
    email = current_app.config.get("DEMO_ACCOUNTS", {}).get(role) or DEFAULT_ACCOUNTS[role][0]
    user = user_repository.get_by_email(email)
    if user is None:
        name, password = DEFAULT_ACCOUNTS[role][1], secrets.token_urlsafe(32)
        if account_role == "EMPLOYEE":
            user = user_repository.create_employee_account(name=name, address=DEMO_ADDRESS, email=email,
                                                           password=password)
        else:
            user = user_repository.create_user(name=name, address=DEMO_ADDRESS, email=email,
                                               password=password, role=account_role)
        db.session.commit()
    return user


@demo_bp.get("/demo")
def start():
    """The demo opens on the rider dashboard; the banner switcher changes roles."""
    return enter("rider")


@demo_bp.get("/demo/<any(rider,admin):role>")
def enter(role):
    """Sign in as the seeded demo account for this role and stay on the current page when allowed."""
    account_role, landing, allowed_pages = DEMO_ROLES[role]
    user = _demo_account(role, account_role)
    if user.role != account_role or not user.is_active:
        abort(409, f"The demo {role} account exists but is not an active {account_role} user.")
    if role == "admin" and current_app.config.get("DEMO_ACCESS") and not current_app.config.get("DEMO_MODE"):
        seed_offices()
        db.session.commit()
    if role == "rider":
        set_default_rider_home(user)
        db.session.commit()
        # The demo rider needs a seat so there is a shuttle on its way to them.
        demo_motion.assign_demo_rider(user)
    start_session(user)
    # Only same-site paths from a fixed list are honored, so ?next= cannot redirect off-site.
    next_page = request.args.get("next", "")
    return redirect(next_page if next_page in allowed_pages else url_for(landing), code=303)
