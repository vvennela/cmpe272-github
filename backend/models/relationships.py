from sqlalchemy.orm import joinedload, selectinload

from backend.database import db
from backend.models.Employee import Employee
from backend.models.Location import PickupLocation
from backend.models.Route import RouteStop, ShuttleRoute
from backend.models.Shuttle import Shuttle
from backend.models.User import User

_configured = False


def configure_relationships():
    """Attach bidirectional SQLAlchemy relationships across domain models once."""
    global _configured
    if _configured:
        return
    _configured = True

    # User <-> Employee (1:1) and User <-> ShuttleRoute as driver (1:N).
    User.employee = db.relationship(
        Employee,
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    User.driven_routes = db.relationship(
        ShuttleRoute,
        back_populates="driver",
        foreign_keys=[ShuttleRoute.driver_user_id],
    )

    Employee.user = db.relationship(User, back_populates="employee")
    Employee.pickup_location = db.relationship(
        PickupLocation,
        back_populates="employees",
        foreign_keys=[Employee.pickup_location_id],
    )
    Employee.shuttle_route = db.relationship(
        ShuttleRoute,
        back_populates="employees",
        foreign_keys=[Employee.shuttle_route_id],
    )
    Employee.office = db.relationship(
        PickupLocation,
        back_populates="office_employees",
        foreign_keys=[Employee.office_location_id],
    )

    # Shuttle <-> ShuttleRoute (1:N).
    Shuttle.routes = db.relationship(
        ShuttleRoute,
        back_populates="shuttle",
        foreign_keys=[ShuttleRoute.shuttle_id],
    )

    # PickupLocation <-> ShuttleRoute (origin and destination) and RouteStop.
    PickupLocation.origin_routes = db.relationship(
        ShuttleRoute,
        back_populates="pickup_location",
        foreign_keys=[ShuttleRoute.pickup_location_id],
    )
    PickupLocation.destination_routes = db.relationship(
        ShuttleRoute,
        back_populates="destination_location",
        foreign_keys=[ShuttleRoute.destination_location_id],
    )
    PickupLocation.employees = db.relationship(
        Employee,
        back_populates="pickup_location",
        foreign_keys=[Employee.pickup_location_id],
    )
    PickupLocation.office_employees = db.relationship(
        Employee,
        back_populates="office",
        foreign_keys=[Employee.office_location_id],
    )
    PickupLocation.route_stops = db.relationship(
        RouteStop,
        back_populates="pickup_location",
        foreign_keys=[RouteStop.pickup_location_id],
    )

    # ShuttleRoute <-> Shuttle, Driver, Locations, Ordered Stops, and Employees.
    ShuttleRoute.shuttle = db.relationship(
        Shuttle,
        back_populates="routes",
        foreign_keys=[ShuttleRoute.shuttle_id],
    )
    ShuttleRoute.driver = db.relationship(
        User,
        back_populates="driven_routes",
        foreign_keys=[ShuttleRoute.driver_user_id],
    )
    ShuttleRoute.pickup_location = db.relationship(
        PickupLocation,
        back_populates="origin_routes",
        foreign_keys=[ShuttleRoute.pickup_location_id],
    )
    ShuttleRoute.destination_location = db.relationship(
        PickupLocation,
        back_populates="destination_routes",
        foreign_keys=[ShuttleRoute.destination_location_id],
    )
    ShuttleRoute.stops = db.relationship(
        RouteStop,
        back_populates="shuttle_route",
        order_by=RouteStop.stop_order,
        cascade="all, delete-orphan",
    )
    ShuttleRoute.employees = db.relationship(
        Employee,
        back_populates="shuttle_route",
        foreign_keys=[Employee.shuttle_route_id],
    )

    RouteStop.shuttle_route = db.relationship(
        ShuttleRoute,
        back_populates="stops",
        foreign_keys=[RouteStop.shuttle_route_id],
    )
    RouteStop.pickup_location = db.relationship(
        PickupLocation,
        back_populates="route_stops",
        foreign_keys=[RouteStop.pickup_location_id],
    )


def route_load_options(*, include_employees=False):
    """Return joinedload for single parents and selectinload for route collections."""
    options = [
        joinedload(ShuttleRoute.shuttle),
        joinedload(ShuttleRoute.driver),
        joinedload(ShuttleRoute.pickup_location),
        joinedload(ShuttleRoute.destination_location),
        selectinload(ShuttleRoute.stops).joinedload(RouteStop.pickup_location),
    ]
    if include_employees:
        options.append(selectinload(ShuttleRoute.employees).joinedload(Employee.user))
    else:
        options.append(selectinload(ShuttleRoute.employees))
    return tuple(options)


def employee_load_options():
    """Return joinedload options for an employee's user, hub, and route details."""
    return (
        joinedload(Employee.user),
        joinedload(Employee.pickup_location),
        joinedload(Employee.office),
        joinedload(Employee.shuttle_route).joinedload(ShuttleRoute.shuttle),
        joinedload(Employee.shuttle_route).joinedload(ShuttleRoute.driver),
        joinedload(Employee.shuttle_route).joinedload(ShuttleRoute.pickup_location),
        joinedload(Employee.shuttle_route).joinedload(ShuttleRoute.destination_location),
        joinedload(Employee.shuttle_route).selectinload(ShuttleRoute.stops),
    )


def shuttle_load_options():
    """Return selectinload options for shuttles and their assigned routes."""
    return (
        selectinload(Shuttle.routes).joinedload(ShuttleRoute.driver),
        selectinload(Shuttle.routes).joinedload(ShuttleRoute.pickup_location),
        selectinload(Shuttle.routes).joinedload(ShuttleRoute.destination_location),
        selectinload(Shuttle.routes).selectinload(ShuttleRoute.employees),
    )
