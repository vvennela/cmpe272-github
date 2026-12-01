from flask import Blueprint, g, render_template, request

from backend.routes import json_body
from backend.routes.auth import require_csrf, roles_required
from backend.services import admin_service, fleet_planning, gps_tracking


admin_bp = Blueprint("admin", __name__)


@admin_bp.get("/driver/tracking")
@roles_required("DRIVER", "ADMIN")
def driver_tracking():
    return render_template("driver_tracking.html", routes=gps_tracking.available_routes(g.user))


@admin_bp.get("/admin")
@roles_required("ADMIN")
def admin_portal():
    return render_template("admin.html")


@admin_bp.get("/api/admin/company")
@roles_required("ADMIN")
def get_company():
    return {"company": admin_service.get_company()}


@admin_bp.put("/api/admin/company")
@roles_required("ADMIN")
def put_company():
    require_csrf()
    return {"company": admin_service.update_company(json_body())}


@admin_bp.get("/api/admin/drivers")
@roles_required("ADMIN")
def get_drivers():
    return {"drivers": admin_service.list_drivers()}


@admin_bp.get("/api/admin/employees")
@roles_required("ADMIN")
def get_employees():
    return {"employees": admin_service.list_employees(search=request.args.get("q"))}


@admin_bp.post("/api/admin/employees")
@roles_required("ADMIN")
def post_employee():
    require_csrf()
    return {"employee": admin_service.create_employee(json_body())}, 201


@admin_bp.get("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def get_employee(user_id):
    return {"employee": admin_service.get_employee(user_id)}


@admin_bp.patch("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def patch_employee(user_id):
    require_csrf()
    return {"employee": admin_service.update_employee(user_id, json_body())}


@admin_bp.delete("/api/admin/employees/<int:user_id>")
@roles_required("ADMIN")
def delete_employee(user_id):
    require_csrf()
    admin_service.delete_employee(user_id)
    return {"deleted": True}


@admin_bp.get("/api/admin/shuttles")
@roles_required("ADMIN")
def get_shuttles():
    return {"shuttles": admin_service.list_shuttles()}


@admin_bp.post("/api/admin/shuttles")
@roles_required("ADMIN")
def post_shuttle():
    require_csrf()
    return {"shuttle": admin_service.create_shuttle(json_body())}, 201


@admin_bp.patch("/api/admin/shuttles/<int:shuttle_id>")
@roles_required("ADMIN")
def patch_shuttle(shuttle_id):
    require_csrf()
    return {"shuttle": admin_service.update_shuttle(shuttle_id, json_body())}


@admin_bp.delete("/api/admin/shuttles/<int:shuttle_id>")
@roles_required("ADMIN")
def delete_shuttle(shuttle_id):
    require_csrf()
    admin_service.delete_shuttle(shuttle_id)
    return {"deleted": True}


@admin_bp.post("/api/admin/shuttles/<int:shuttle_id>/position")
@roles_required("ADMIN", "DRIVER")
def post_shuttle_position(shuttle_id):
    require_csrf()
    return {"shuttle": admin_service.update_shuttle_position(shuttle_id, json_body(), g.user)}


@admin_bp.get("/api/admin/locations")
@roles_required("ADMIN")
def get_locations():
    return {"locations": admin_service.list_locations()}


@admin_bp.post("/api/admin/locations")
@roles_required("ADMIN")
def post_location():
    require_csrf()
    return {"location": admin_service.create_location(json_body())}, 201


@admin_bp.patch("/api/admin/locations/<int:location_id>")
@roles_required("ADMIN")
def patch_location(location_id):
    require_csrf()
    return {"location": admin_service.update_location(location_id, json_body())}


@admin_bp.delete("/api/admin/locations/<int:location_id>")
@roles_required("ADMIN")
def delete_location(location_id):
    require_csrf()
    admin_service.delete_location(location_id)
    return {"deleted": True}


@admin_bp.get("/api/admin/routes")
@roles_required("ADMIN")
def get_routes():
    return {"routes": admin_service.list_routes()}


@admin_bp.post("/api/admin/routes")
@roles_required("ADMIN")
def post_route():
    require_csrf()
    return {"route": admin_service.create_route(json_body())}, 201


@admin_bp.patch("/api/admin/routes/<int:route_id>")
@roles_required("ADMIN")
def patch_route(route_id):
    require_csrf()
    return {"route": admin_service.update_route(route_id, json_body())}


@admin_bp.delete("/api/admin/routes/<int:route_id>")
@roles_required("ADMIN")
def delete_route(route_id):
    require_csrf()
    admin_service.delete_route(route_id)
    return {"deleted": True}


@admin_bp.get("/api/admin/monitoring")
@roles_required("ADMIN")
def get_monitoring():
    return admin_service.monitoring_overview()


@admin_bp.get("/api/admin/fleet-plans/inputs")
@roles_required("ADMIN")
def fleet_inputs():
    return fleet_planning.inputs()


@admin_bp.post("/api/admin/fleet-plans/preview")
@roles_required("ADMIN")
def preview_fleet():
    require_csrf()
    return fleet_planning.preview(json_body())


@admin_bp.post("/api/admin/fleet-plans/publish")
@roles_required("ADMIN")
def publish_fleet():
    require_csrf()
    return fleet_planning.publish(json_body())
