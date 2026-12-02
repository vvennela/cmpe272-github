from sqlalchemy import or_
from sqlalchemy.orm import joinedload
from werkzeug.exceptions import BadRequest

from backend.database import db
from backend.models.Employee import Employee
from backend.models.Route import ShuttleRoute
from backend.models.User import User
from backend.models.relationships import employee_load_options
from backend.services.fleet_capacity import check_assignment_capacity, lock_fleet_writes


def list_employees(*, search=None, include_inactive=True):
    """Return EMPLOYEE users with eager-loaded hub and route assignments."""
    stmt = (
        db.select(User)
        .options(
            joinedload(User.employee).joinedload(Employee.pickup_location),
            joinedload(User.employee).joinedload(Employee.office),
            joinedload(User.employee).joinedload(Employee.shuttle_route).joinedload(ShuttleRoute.shuttle),
            joinedload(User.employee).joinedload(Employee.shuttle_route).joinedload(ShuttleRoute.driver),
        )
        .where(User.role == "EMPLOYEE")
    )
    if not include_inactive:
        stmt = stmt.where(User.is_active.is_(True))
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                User.name.ilike(term),
                User.email.ilike(term),
                User.address.ilike(term),
            )
        )
    return db.session.execute(stmt.order_by(User.name, User.id)).unique().scalars().all()


def coverage_workers():
    query = (db.select(User.latitude, User.longitude, Employee.pickup_location_id, Employee.shuttle_route_id)
             .outerjoin(Employee, Employee.user_id == User.id)
             .where(User.role == "EMPLOYEE", User.is_active.is_(True)).order_by(User.name, User.id))
    return [{"latitude": float(lat) if lat is not None else None,
             "longitude": float(lng) if lng is not None else None,
             "pickupLocationId": hub_id, "shuttleRouteId": route_id}
            for lat, lng, hub_id, route_id in db.session.execute(query)]


def map_locations():
    coordinates = db.select(User.latitude, User.longitude).where(
        User.role == "EMPLOYEE", User.latitude.is_not(None), User.longitude.is_not(None),
    ).order_by(User.id)
    return [{"lat": float(lat), "lng": float(lng)} for lat, lng in db.session.execute(coordinates)]


def get_employee_by_user_id(user_id):
    """Fetch an Employee assignment record with user, hub, and route eager-loaded."""
    stmt = (
        db.select(Employee)
        .options(*employee_load_options())
        .where(Employee.user_id == user_id)
    )
    return db.session.execute(stmt).unique().scalar_one_or_none()


# Fetch an employee profile for user_id, creating one if missing.
def get_or_create_employee(user_id):
    employee = get_employee_by_user_id(user_id)
    if employee is None:
        employee = Employee(user_id=user_id)
        db.session.add(employee)
        db.session.flush()
    return employee


# Assign an employee to a pickup location and shuttle route after verifying seat capacity.
def assign_employee(user_id, *, pickup_location_id=None, shuttle_route_id=None):
    lock_fleet_writes()
    employee = get_or_create_employee(user_id)
    if shuttle_route_id is not None:
        route = db.session.get(ShuttleRoute, shuttle_route_id)
        if route is None:
            raise BadRequest("Selected shuttle route does not exist.")
        check_assignment_capacity(route, employee)
    employee.pickup_location_id = pickup_location_id
    employee.shuttle_route_id = shuttle_route_id
    db.session.flush()
    return employee
