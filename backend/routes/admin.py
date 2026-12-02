from flask import Blueprint, abort, current_app, g, render_template, request

from backend.repositories import employee_repository
from backend.routes import json_body
from backend.routes.auth import require_csrf, roles_required
from backend.services import admin_service, demo_gps, demo_motion, fleet_planning, gps_report, gps_tracking
from backend.routes.demo import demo_enabled


admin_bp = Blueprint("admin", __name__)


# Render the driver GPS sharing interface scoped to the caller's active routes.
@admin_bp.get("/driver/tracking")
@roles_required("DRIVER", "ADMIN")
def driver_tracking():
    """Render the driver GPS sharing interface scoped to the caller's active routes."""
    return render_template("driver_tracking.html", routes=gps_tracking.available_routes(g.user))


# Render the operations administration portal.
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
    require_csrf()
    return {"company": admin_service.update_company(json_body())}


# List all driver accounts along with active state and assigned routes.
@admin_bp.get("/api/admin/drivers")
@roles_required("ADMIN")
def get_drivers():
    return {"drivers": admin_service.list_drivers()}


# Create a new shuttle driver user account.
@admin_bp.post("/api/admin/drivers")
@roles_required("ADMIN")
def post_driver():
    require_csrf()
    return {"driver": admin_service.create_driver(json_body())}, 201


# Update a driver account's details or active status.
@admin_bp.patch("/api/admin/drivers/<int:user_id>")
@roles_required("ADMIN")
def patch_driver(user_id):
    require_csrf()
    return {"driver": admin_service.update_driver(user_id, json_body())}


# Permanently delete an unassigned driver account by user ID.
@admin_bp.delete("/api/admin/drivers/<int:user_id>")
@roles_required("ADMIN")
def delete_driver(user_id):
    require_csrf()
    admin_service.delete_driver(user_id)
    return {"deleted": True}


# List employee accounts matching an optional search query.
@admin_bp.get("/api/admin/employees")
@roles_required("ADMIN")
def get_employees():
    return {"employees": admin_service.list_employees(search=request.args.get("q"))}


@admin_bp.get("/api/admin/employee-locations")
@roles_required("ADMIN")
def employee_locations():
    return {"locations": employee_repository.map_locations()}, 200, {"Cache-Control": "private, no-store"}


# Create a new employee user account and initial rider profile.
@admin_bp.post("/api/admin/employees")
@roles_required("ADMIN")
def post_employee():
    require_csrf()
    return {"employee": admin_service.create_employee(json_body())}, 201


# Fetch a single employee's profile and shuttle assignment.
@admin_bp.get("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def get_employee(user_id):
    return {"employee": admin_service.get_employee(user_id)}


# Update an employee's home details, activation flag, or hub/route assignment.
@admin_bp.patch("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def patch_employee(user_id):
    require_csrf()
    return {"employee": admin_service.update_employee(user_id, json_body())}


# Permanently delete an employee account by user ID.
@admin_bp.delete("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def delete_employee(user_id):
    require_csrf()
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
    require_csrf()
    return {"shuttle": admin_service.create_shuttle(json_body())}, 201


# Update shuttle metadata, active state, capacity, or manual position.
@admin_bp.patch("/api/admin/shuttles/<int:shuttle_id>")
@roles_required("ADMIN")
def patch_shuttle(shuttle_id):
    require_csrf()
    return {"shuttle": admin_service.update_shuttle(shuttle_id, json_body())}


# Delete an unassigned shuttle vehicle.
@admin_bp.delete("/api/admin/shuttles/<int:shuttle_id>")
@roles_required("ADMIN")
def delete_shuttle(shuttle_id):
    require_csrf()
    admin_service.delete_shuttle(shuttle_id)
    return {"deleted": True}


# Record a manual admin coordinate update or live driver GPS trip event.
@admin_bp.post("/api/admin/shuttles/<int:shuttle_id>/position")
@roles_required("ADMIN", "DRIVER")
def post_shuttle_position(shuttle_id):
    require_csrf()
    return {"shuttle": admin_service.update_shuttle_position(shuttle_id, json_body(), g.user)}


# List all configured pickup hubs and company destination locations.
@admin_bp.get("/api/admin/locations")
@roles_required("ADMIN")
def get_locations():
    return {"locations": admin_service.list_locations()}


# Create a new pickup hub or company office location.
@admin_bp.post("/api/admin/locations")
@roles_required("ADMIN")
def post_location():
    require_csrf()
    return {"location": admin_service.create_location(json_body())}, 201


# Update pickup hub details, coordinates, parking notes, or active status.
@admin_bp.patch("/api/admin/locations/<int:location_id>")
@roles_required("ADMIN")
def patch_location(location_id):
    require_csrf()
    return {"location": admin_service.update_location(location_id, json_body())}


# Delete an unused pickup location.
@admin_bp.delete("/api/admin/locations/<int:location_id>")
@roles_required("ADMIN")
def delete_location(location_id):
    require_csrf()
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
    require_csrf()
    return {"route": admin_service.create_route(json_body())}, 201


# Update a shuttle route's schedule, stops, driver, or active status.
@admin_bp.patch("/api/admin/routes/<int:route_id>")
@roles_required("ADMIN")
def patch_route(route_id):
    require_csrf()
    return {"route": admin_service.update_route(route_id, json_body())}


# Delete a shuttle route after clearing any rider assignments.
@admin_bp.delete("/api/admin/routes/<int:route_id>")
@roles_required("ADMIN")
def delete_route(route_id):
    require_csrf()
    admin_service.delete_route(route_id)
    return {"deleted": True}


# Return company, shuttle, and route occupancy summary for the admin dashboard.
@admin_bp.get("/api/admin/monitoring")
@roles_required("ADMIN")
def get_monitoring():
    return admin_service.monitoring_overview()


@admin_bp.get("/api/admin/routes/<int:route_id>/report")
@roles_required("ADMIN")
def get_route_report(route_id):
    if demo_enabled(current_app.config):
        demo_motion.tick()
    return gps_report.route_report(route_id), 200, {"Cache-Control": "no-store"}


@admin_bp.post("/api/admin/demo/gps")
@roles_required("ADMIN")
def simulate_gps():
    """Demo builds only: write fresh simulated GPS reports for every in-service route."""
    if not demo_enabled(current_app.config):
        abort(404)
    require_csrf()
    return demo_gps.simulate()


# Return active employees, shuttles, and offices for the fleet planning workflow.
@admin_bp.get("/api/admin/fleet-plans/inputs")
@roles_required("ADMIN")
def fleet_inputs():
    return fleet_planning.inputs()


# Compute candidate fleet plans without persisting database changes.
@admin_bp.post("/api/admin/fleet-plans/preview")
@roles_required("ADMIN")
def preview_fleet():
    require_csrf()
    return fleet_planning.preview(json_body())


# Persist routes and rider assignments from a selected preview plan.
@admin_bp.post("/api/admin/fleet-plans/publish")
@roles_required("ADMIN")
def publish_fleet():
    require_csrf()
    return fleet_planning.publish(json_body())
