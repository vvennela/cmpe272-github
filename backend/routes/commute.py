from flask import Blueprint, g
from werkzeug.exceptions import HTTPException

from backend.routes import json_body
from backend.routes.auth import login_required
from backend.services.commute_planner import plan_commute


commute_bp = Blueprint("commute", __name__, url_prefix="/api/commute")


@commute_bp.errorhandler(HTTPException)
def commute_api_error(error):
    return {"error": error.description}, error.code


@commute_bp.post("/plan")
@login_required
def plan():
    return plan_commute(g.user, json_body())
