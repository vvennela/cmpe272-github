from flask import Blueprint, g, request
from werkzeug.exceptions import BadRequest, HTTPException

from backend.routes.auth import login_required
from backend.services.commute_planner import plan_commute


commute_bp = Blueprint("commute", __name__, url_prefix="/api/commute")


# Serialize Flask HTTPException responses as JSON for the commute API.
@commute_bp.errorhandler(HTTPException)
def commute_api_error(error):
    return {"error": error.description}, error.code


@commute_bp.post("/plan")
@login_required
def plan():
    """Generate and rank multimodal commute itineraries for the signed-in employee."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise BadRequest("Expected a JSON object.")
    return plan_commute(g.user, body)
