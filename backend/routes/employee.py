from datetime import datetime, timezone

from flask import Blueprint, current_app, g

from backend.routes import json_body
from backend.routes.auth import login_required, require_csrf
from backend.routes.demo import demo_enabled
from backend.services import demo_motion, employee_service


employee_bp = Blueprint("employee", __name__, url_prefix="/api/employee")


@employee_bp.get("/profile")
@login_required
def get_profile():
    """Return the signed-in employee's home address, assignment, and nearby hubs."""
    return employee_service.get_employee_dashboard_state(g.user)


# Update the signed-in employee's account info (name, email, password, or address).
@employee_bp.patch("/profile")
@login_required
def patch_profile():
    """Update the signed-in user's self-service account profile details."""
    require_csrf()
    return employee_service.update_profile(g.user, json_body())


@employee_bp.put("/home-address")
@login_required
def put_home_address():
    """Update the signed-in employee's saved home address and coordinates."""
    require_csrf()
    return employee_service.update_home_address(g.user, json_body())


# Return an arrival alert when the rider's assigned shuttle is within 5 minutes of pickup.
@employee_bp.get("/my-shuttle")
@login_required
def my_shuttle():
    if demo_enabled(current_app.config):
        demo_motion.tick()
    return employee_service.my_shuttle(g.user, datetime.now(timezone.utc)), 200, {"Cache-Control": "no-store"}


@employee_bp.get("/arrival-alert")
@login_required
def arrival_alert():
    """Only the signed-in rider's assigned vehicle and pickup can generate an alert."""
    return {"alert": employee_service.arrival_alert(g.user, datetime.now(timezone.utc))}
