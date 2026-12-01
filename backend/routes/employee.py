from datetime import datetime, timedelta, timezone

from flask import Blueprint, g, request
from werkzeug.exceptions import BadRequest, Forbidden, HTTPException

from backend.routes.auth import login_required, verify_csrf
from backend.models import Employee
from backend.database import db
from backend.services import employee_service
from backend.services.shuttle_tracking import STALE_AFTER
from backend.services.integrations.transit_adapter import estimate_segment


employee_bp = Blueprint("employee", __name__, url_prefix="/api/employee")


@employee_bp.errorhandler(HTTPException)
def employee_api_error(error):
    return {"error": error.description}, error.code


@employee_bp.get("/profile")
@login_required
def get_profile():
    return employee_service.get_employee_dashboard_state(g.user)


@employee_bp.put("/home-address")
@login_required
def put_home_address():
    if not verify_csrf():
        raise Forbidden("Invalid or missing CSRF token.")
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise BadRequest("Expected a JSON object.")
    return employee_service.update_home_address(g.user, body)

@employee_bp.get("/arrival-alert")
@login_required
def arrival_alert():
    """Only the signed-in rider's assigned vehicle and pickup can generate an alert."""
    emp = db.session.scalar(db.select(Employee).where(Employee.user_id == g.user.id))
    route = emp.shuttle_route if emp else None
    hub = emp.pickup_location if emp else None
    if not route or not route.is_active or not hub or not hub.is_active:
        return {"alert": None}
    shuttle = route.shuttle
    if shuttle.tracking_route_id is not None and shuttle.tracking_route_id != route.id:
        return {"alert": None}
    reported = shuttle.last_updated_at
    if not shuttle.is_active or not reported:
        return {"alert": None}
    if reported.tzinfo is None:
        reported = reported.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - reported
    freshness = STALE_AFTER if shuttle.tracking_route_id is not None else timedelta(minutes=5)
    if age < timedelta(0) or age >= freshness:
        return {"alert": None}
    segment = estimate_segment(
        "DRIVE", {"lat": shuttle.latitude, "lng": shuttle.longitude},
        {"lat": hub.latitude, "lng": hub.longitude}, shuttle.name, hub.name,
    )
    if segment.duration_minutes > 5:
        return {"alert": None}
    return {"alert": {"shuttle": shuttle.name or f"Shuttle {shuttle.id}", "hub": hub.name,
                      "minutes": segment.duration_minutes, "reportedAt": reported.isoformat()}}
