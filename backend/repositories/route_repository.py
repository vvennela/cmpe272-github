from sqlalchemy import text

from backend.database import db
from backend.models.Route import RouteStop, ShuttleRoute
from backend.models.relationships import route_load_options


def list_routes(*, active_only=False, include_employees=False):
    """Return shuttle routes with shuttle, driver, hubs, stops, and riders eager-loaded."""
    stmt = db.select(ShuttleRoute).options(*route_load_options(include_employees=include_employees))
    if active_only:
        stmt = stmt.where(ShuttleRoute.is_active.is_(True))
    return db.session.execute(stmt.order_by(ShuttleRoute.departure_time, ShuttleRoute.id)).unique().scalars().all()


# Fetch a single shuttle route with its hubs, shuttle, driver, stops, and optional riders.
def get_route(route_id, *, include_employees=False):
    stmt = (
        db.select(ShuttleRoute)
        .options(*route_load_options(include_employees=include_employees))
        .where(ShuttleRoute.id == route_id)
    )
    return db.session.execute(stmt).unique().scalar_one_or_none()


# Create and flush a shuttle route and any ordered intermediate stops.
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


# Execute a route SQL query with mapped_stops CTE so hub-linked stops reflect live hub coordinates.
def route_rows(sql, **params):
    # Linked stops follow edits to their pickup hub. Older, unlinked stops
    # carry their own name and coordinates.
    return db.session.execute(text("""
        WITH mapped_stops AS (
            SELECT t.id, t.shuttle_route_id, t.pickup_location_id, t.stop_order, t.arrival_time, t.departure_time,
                   COALESCE(h.name, t.name) AS name, COALESCE(h.latitude, t.latitude) AS latitude,
                   COALESCE(h.longitude, t.longitude) AS longitude
              FROM route_stops t LEFT JOIN pickup_locations h ON h.id = t.pickup_location_id
        )
    """ + sql), params).mappings()


# Load the active route, shuttle GPS state, and ordered stop coordinates needed for ETA lookup.
def tracking_snapshot(route_id):
    return route_rows("""
        SELECT r.id AS route_id, r.departure_time, r.pickup_location_id,
               s.id, s.latitude, s.longitude, s.last_updated_at, s.tracking_started_at,
               s.tracking_route_id, s.last_stop_order, s.last_stop_at,
               h.name, h.latitude AS hub_lat, h.longitude AS hub_lng,
               t.stop_order, t.pickup_location_id AS stop_hub_id, t.name AS stop_name,
               t.latitude AS stop_lat, t.longitude AS stop_lng, t.arrival_time, t.departure_time AS stop_departure
          FROM shuttle_routes r JOIN shuttles s ON s.id = r.shuttle_id
          JOIN pickup_locations h ON h.id = r.pickup_location_id
          LEFT JOIN mapped_stops t ON t.shuttle_route_id = r.id
         WHERE r.id = :id AND r.is_active AND s.is_active AND h.is_active
         ORDER BY t.stop_order
    """, id=route_id).all()
