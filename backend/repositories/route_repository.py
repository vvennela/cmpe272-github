from backend.database import db
from backend.models.Route import RouteStop, ShuttleRoute
from backend.models.relationships import route_load_options


def list_routes(*, active_only=False, include_employees=False):
    """Return shuttle routes with shuttle, driver, hubs, stops, and riders eager-loaded."""
    stmt = db.select(ShuttleRoute).options(*route_load_options(include_employees=include_employees))
    if active_only:
        stmt = stmt.where(ShuttleRoute.is_active.is_(True))
    return db.session.execute(stmt.order_by(ShuttleRoute.departure_time, ShuttleRoute.id)).unique().scalars().all()


def get_route(route_id, *, include_employees=False):
    stmt = (
        db.select(ShuttleRoute)
        .options(*route_load_options(include_employees=include_employees))
        .where(ShuttleRoute.id == route_id)
    )
    return db.session.execute(stmt).unique().scalar_one_or_none()


def create_route(*, name=None, shuttle_id, driver_user_id=None, pickup_location_id,
                 destination_location_id=None, departure_time, arrival_time,
                 route_type="SHUTTLE", is_active=True, stops=()):
    route = ShuttleRoute(
        name=name,
        shuttle_id=shuttle_id,
        driver_user_id=driver_user_id,
        pickup_location_id=pickup_location_id,
        destination_location_id=destination_location_id,
        departure_time=departure_time,
        arrival_time=arrival_time,
        route_type=route_type,
        is_active=is_active,
    )
    db.session.add(route)
    db.session.flush()
    if stops:
        replace_stops(route, stops)
    return route


def replace_stops(route, stops):
    """Replace all ordered stops on a route cleanly within the active transaction."""
    # Clear existing stops and flush first so UNIQUE(shuttle_route_id, stop_order) never collides.
    route.stops.clear()
    db.session.flush()
    for index, stop_data in enumerate(stops, start=1):
        stop = RouteStop(
            shuttle_route_id=route.id,
            pickup_location_id=stop_data.get("pickup_location_id"),
            name=stop_data["name"],
            address=stop_data["address"],
            latitude=stop_data["latitude"],
            longitude=stop_data["longitude"],
            stop_order=stop_data.get("stop_order", index),
            arrival_time=stop_data.get("arrival_time"),
            departure_time=stop_data.get("departure_time"),
        )
        route.stops.append(stop)
    db.session.flush()
    return route
