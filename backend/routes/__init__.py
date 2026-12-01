from flask import request
from werkzeug.exceptions import BadRequest


def json_body():
    """Parse and return a required JSON object request body."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise BadRequest("Expected a JSON object.")
    return body
