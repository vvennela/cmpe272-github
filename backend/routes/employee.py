from datetime import datetime, timedelta, timezone
from math import ceil

from flask import Blueprint, g, request
from werkzeug.exceptions import BadRequest, Forbidden, HTTPException, NotFound

from backend.routes.auth import login_required, verify_csrf
from backend.models import Employee
from backend.database import db
from backend.services import employee_service
from backend.services.shuttle_tracking import get_pickup_eta, utc
from backend.services.integrations.transit_adapter import estimate_segment


employee_bp = Blueprint("employee", __name__, url_prefix="/api/employee")


# Serialize Flask HTTPException responses as JSON for the employee API.
@employee_bp.errorhandler(HTTPException)
def employee_api_error(error):
    return {"error": error.description}, error.code


# Parse JSON request body and verify CSRF token for mutating employee endpoints.
def _json_with_csrf():
    if not verify_csrf():
        raise Forbidden("Invalid or missing CSRF token.")
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise BadRequest("Expected a JSON object.")
    return body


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
    return employee_service.update_profile(g.user, _json_with_csrf())


@employee_bp.put("/home-address")
@login_required
def put_home_address():
    """Update the signed-in employee's saved home address and coordinates."""
    return employee_service.update_home_address(g.user, _json_with_csrf())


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
    reported = utc(shuttle.last_updated_at)
    now = datetime.now(timezone.utc)
    if not shuttle.is_active or not reported or reported > now:
        return {"alert": None}
    alert = {"shuttle": shuttle.name or f"Shuttle {shuttle.id}", "hub": hub.name}
    if shuttle.tracking_route_id is None:
        # Position-only devices do not report a trip or stop progress.
        if now - reported >= timedelta(minutes=5):
            return {"alert": None}
        minutes = estimate_segment(
            "DRIVE", {"lat": shuttle.latitude, "lng": shuttle.longitude},
            {"lat": hub.latitude, "lng": hub.longitude}, shuttle.name, hub.name,
        ).duration_minutes
    else:
        try:
            eta = get_pickup_eta(route.id, hub.id, now)
        except NotFound:
            return {"alert": None}
        if eta["status"] == "arrived":
            minutes = 0

        elif eta["status"] == "live":
            arrival_at = eta.get("arrivalAt")
            if arrival_at is None:
                return {"alert": None}
            
            arrival_time = utc(arrival_at)
            if arrival_time is None:
                return {"alert": None}
            minutes = ceil(
                (arrival_time - now).total_seconds() / 60
            )
        else:
            return {"alert": None}
        reported = utc(eta["updatedAt"])
    if minutes > 5:
        return {"alert": None}
    if reported is None:
        return {"alert": None}
    return {"alert": {**alert, "minutes": minutes, "reportedAt": reported.isoformat()}}
