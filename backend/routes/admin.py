from flask import Blueprint, g, render_template, request
from werkzeug.exceptions import BadRequest, Forbidden, HTTPException

from backend.routes.auth import roles_required, verify_csrf
from backend.services import admin_service, fleet_planning, gps_tracking


admin_bp = Blueprint("admin", __name__)


# Parse and enforce a JSON object body for admin API requests.
def _json_body():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise BadRequest("Expected a JSON object.")
    return body


# Reject mutating admin/driver requests lacking a valid session CSRF token.
def _require_csrf():
    if not verify_csrf():
        raise Forbidden("Invalid or missing CSRF token.")


# Serialize HTTPExceptions as JSON payloads for /api/ endpoints under admin_bp.
@admin_bp.errorhandler(HTTPException)
def admin_api_error(error):
    if request.path.startswith("/api/"):
        return {"error": error.description}, error.code
    return error


@admin_bp.get("/driver/tracking")
@roles_required("DRIVER", "ADMIN")
def driver_tracking():
    """Render the driver GPS sharing interface scoped to the caller's active routes."""
    return render_template("driver_tracking.html", routes=gps_tracking.available_routes(g.user))


@admin_bp.get("/admin")
@roles_required("ADMIN")
def admin_portal():
    """Render the operations administration portal."""
    return render_template("admin.html")


# Return the configured company work destination.
@admin_bp.get("/api/admin/company")
@roles_required("ADMIN")
def get_company():
    return {"company": admin_service.get_company()}


# Create or update the company work destination settings.
@admin_bp.put("/api/admin/company")
@roles_required("ADMIN")
def put_company():
    _require_csrf()
    return {"company": admin_service.update_company(_json_body())}


# List all driver accounts along with active state and assigned routes.
@admin_bp.get("/api/admin/drivers")
@roles_required("ADMIN")
def get_drivers():
    return {"drivers": admin_service.list_drivers()}


# Create a new shuttle driver user account.
@admin_bp.post("/api/admin/drivers")
@roles_required("ADMIN")
def post_driver():
    _require_csrf()
    return {"driver": admin_service.create_driver(_json_body())}, 201


# Update a driver account's details or active status.
@admin_bp.patch("/api/admin/drivers/<int:user_id>")
@roles_required("ADMIN")
def patch_driver(user_id):
    _require_csrf()
    return {"driver": admin_service.update_driver(user_id, _json_body())}


# Permanently delete an unassigned driver account by user ID.
@admin_bp.delete("/api/admin/drivers/<int:user_id>")
@roles_required("ADMIN")
def delete_driver(user_id):
    _require_csrf()
    admin_service.delete_driver(user_id)
    return {"deleted": True}


# List employee accounts matching an optional search query.
@admin_bp.get("/api/admin/employees")
@roles_required("ADMIN")
def get_employees():
    return {"employees": admin_service.list_employees(search=request.args.get("q"))}


# Create a new employee user account and initial rider profile.
@admin_bp.post("/api/admin/employees")
@roles_required("ADMIN")
def post_employee():
    _require_csrf()
    return {"employee": admin_service.create_employee(_json_body())}, 201


# Fetch a single employee's profile and shuttle assignment.
@admin_bp.get("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def get_employee(user_id):
    return {"employee": admin_service.get_employee(user_id)}


# Update an employee's home details, activation flag, or hub/route assignment.
@admin_bp.patch("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def patch_employee(user_id):
    _require_csrf()
    return {"employee": admin_service.update_employee(user_id, _json_body())}


# Permanently delete an employee account by user ID.
@admin_bp.delete("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def delete_employee(user_id):
    _require_csrf()
    admin_service.delete_employee(user_id)
    return {"deleted": True}


# List all configured shuttle vehicles.
@admin_bp.get("/api/admin/shuttles")
@roles_required("ADMIN")
def get_shuttles():
    return {"shuttles": admin_service.list_shuttles()}


# Register a new shuttle vehicle.
# Register a new shuttle vehicle.
@admin_bp.post("/api/admin/shuttles")
@roles_required("ADMIN")
def post_shuttle():
    _require_csrf()
    return {"shuttle": admin_service.create_shuttle(_json_body())}, 201


# Update shuttle metadata, active state, capacity, or manual position.
@admin_bp.patch("/api/admin/shuttles/<int:shuttle_id>")
@roles_required("ADMIN")
def patch_shuttle(shuttle_id):
    _require_csrf()
    return {"shuttle": admin_service.update_shuttle(shuttle_id, _json_body())}


# Delete an unassigned shuttle vehicle.
@admin_bp.delete("/api/admin/shuttles/<int:shuttle_id>")
@roles_required("ADMIN")
def delete_shuttle(shuttle_id):
    _require_csrf()
    admin_service.delete_shuttle(shuttle_id)
    return {"deleted": True}


# Record a manual admin coordinate update or live driver GPS trip event.
@admin_bp.post("/api/admin/shuttles/<int:shuttle_id>/position")
@roles_required("ADMIN", "DRIVER")
def post_shuttle_position(shuttle_id):
    _require_csrf()
    return {"shuttle": admin_service.update_shuttle_position(shuttle_id, _json_body(), g.user)}


# List all configured pickup hubs and company destination locations.
@admin_bp.get("/api/admin/locations")
@roles_required("ADMIN")
def get_locations():
    return {"locations": admin_service.list_locations()}


# Create a new pickup hub or company office location.
@admin_bp.post("/api/admin/locations")
@roles_required("ADMIN")
def post_location():
    _require_csrf()
    return {"location": admin_service.create_location(_json_body())}, 201


# Update pickup hub details, coordinates, parking notes, or active status.
@admin_bp.patch("/api/admin/locations/<int:location_id>")
@roles_required("ADMIN")
def patch_location(location_id):
    _require_csrf()
    return {"location": admin_service.update_location(location_id, _json_body())}


# Delete an unused pickup location.
@admin_bp.delete("/api/admin/locations/<int:location_id>")
@roles_required("ADMIN")
def delete_location(location_id):
    _require_csrf()
    admin_service.delete_location(location_id)
    return {"deleted": True}


# List all shuttle routes and their ordered intermediate stops.
@admin_bp.get("/api/admin/routes")
@roles_required("ADMIN")
def get_routes():
    return {"routes": admin_service.list_routes()}


# Create a new shuttle route with capacity and schedule validation.
@admin_bp.post("/api/admin/routes")
@roles_required("ADMIN")
def post_route():
    _require_csrf()
    return {"route": admin_service.create_route(_json_body())}, 201


# Update a shuttle route's schedule, stops, driver, or active status.
@admin_bp.patch("/api/admin/routes/<int:route_id>")
@roles_required("ADMIN")
def patch_route(route_id):
    _require_csrf()
    return {"route": admin_service.update_route(route_id, _json_body())}


# Delete a shuttle route after clearing any rider assignments.
@admin_bp.delete("/api/admin/routes/<int:route_id>")
@roles_required("ADMIN")
def delete_route(route_id):
    _require_csrf()
    admin_service.delete_route(route_id)
    return {"deleted": True}


# Return company, shuttle, and route occupancy summary for the admin dashboard.
@admin_bp.get("/api/admin/monitoring")
@roles_required("ADMIN")
def get_monitoring():
    return admin_service.monitoring_overview()


# Return active employees, shuttles, and offices for the fleet planning workflow.
@admin_bp.get("/api/admin/fleet-plans/inputs")
@roles_required("ADMIN")
def fleet_inputs():
    return fleet_planning.inputs()


# Compute candidate fleet plans without persisting database changes.
@admin_bp.post("/api/admin/fleet-plans/preview")
@roles_required("ADMIN")
def preview_fleet():
    _require_csrf()
    return fleet_planning.preview(_json_body())


# Persist routes and rider assignments from a selected preview plan.
@admin_bp.post("/api/admin/fleet-plans/publish")
@roles_required("ADMIN")
def publish_fleet():
    _require_csrf()
    return fleet_planning.publish(_json_body())
