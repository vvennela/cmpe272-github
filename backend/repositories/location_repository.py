from sqlalchemy.orm import selectinload

from backend.database import db
from backend.models.Location import PickupLocation


def list_locations(*, active_only=True, location_type=None):
    """Return configured pickup locations ordered by name."""
    stmt = db.select(PickupLocation).options(
        selectinload(PickupLocation.origin_routes),
        selectinload(PickupLocation.destination_routes),
    )
    if active_only:
        stmt = stmt.where(PickupLocation.is_active.is_(True))
    if location_type:
        stmt = stmt.where(PickupLocation.type == location_type)
    return db.session.execute(stmt.order_by(PickupLocation.name, PickupLocation.id)).scalars().all()


# Fetch a single pickup location with its linked routes, employees, and route stops preloaded.
def get_location(location_id):
    stmt = (
        db.select(PickupLocation)
        .options(
            selectinload(PickupLocation.origin_routes),
            selectinload(PickupLocation.destination_routes),
            selectinload(PickupLocation.employees),
            selectinload(PickupLocation.office_employees),
            selectinload(PickupLocation.route_stops),
        )
        .where(PickupLocation.id == location_id)
    )
    return db.session.execute(stmt).scalar_one_or_none()


# Create and flush a new pickup or destination location record.
def create_location(*, type, name, address, latitude, longitude, parking_notes=None, bike_parking_notes=None, is_active=True):
    location = PickupLocation(
        type=type,
        name=name,
        address=address,
        latitude=latitude,
        longitude=longitude,
        parking_notes=parking_notes,
        bike_parking_notes=bike_parking_notes,
        is_active=is_active,
    )
    db.session.add(location)
    db.session.flush()
    return location
