from datetime import datetime, timezone

from flask import Blueprint, g

from backend.routes import json_body
from backend.routes.auth import login_required, require_csrf
from backend.services import employee_service


employee_bp = Blueprint("employee", __name__, url_prefix="/api/employee")


@employee_bp.get("/profile")
@login_required
def get_profile():
    return employee_service.get_employee_dashboard_state(g.user)


@employee_bp.put("/home-address")
@login_required
def put_home_address():
    require_csrf()
    return employee_service.update_home_address(g.user, json_body())


@employee_bp.get("/arrival-alert")
@login_required
def arrival_alert():
    return {"alert": employee_service.arrival_alert(g.user, datetime.now(timezone.utc))}
