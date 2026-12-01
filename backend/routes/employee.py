from flask import Blueprint, g, request
from werkzeug.exceptions import BadRequest, Forbidden, HTTPException

from backend.routes.auth import login_required, verify_csrf
from backend.services import employee_service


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
