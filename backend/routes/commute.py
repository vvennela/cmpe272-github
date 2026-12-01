from flask import Blueprint, g

from backend.routes import json_body
from backend.routes.auth import login_required
from backend.services.commute_planner import plan_commute


commute_bp = Blueprint("commute", __name__, url_prefix="/api/commute")


# Plan and rank multimodal commute itineraries for the signed-in user.
@commute_bp.post("/plan")
@login_required
def plan():
    """Generate and rank multimodal commute itineraries for the signed-in employee."""
    return plan_commute(g.user, json_body())
