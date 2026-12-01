from datetime import datetime, timezone

from backend.database import db
from backend.models.Shuttle import Shuttle
from backend.models.relationships import shuttle_load_options


def list_shuttles(*, active_only=False):
    """Return shuttles with assigned routes and drivers eager-loaded."""
    stmt = db.select(Shuttle).options(*shuttle_load_options())
    if active_only:
        stmt = stmt.where(Shuttle.is_active.is_(True))
    return db.session.execute(stmt.order_by(Shuttle.id)).unique().scalars().all()


# Fetch a single shuttle with its routes and drivers eager-loaded.
def get_shuttle(shuttle_id):
    stmt = (
        db.select(Shuttle)
        .options(*shuttle_load_options())
        .where(Shuttle.id == shuttle_id)
    )
    return db.session.execute(stmt).unique().scalar_one_or_none()


# Create and flush a new shuttle vehicle record with an initial timestamped position.
def create_shuttle(*, name=None, capacity, latitude, longitude, is_active=True, last_updated_at=None):
    shuttle = Shuttle(
        name=name,
        capacity=capacity,
        latitude=latitude,
        longitude=longitude,
        is_active=is_active,
        last_updated_at=last_updated_at or datetime.now(timezone.utc),
    )
    db.session.add(shuttle)
    db.session.flush()
    return shuttle


# Update a shuttle's coordinates and last_updated_at timestamp in the active session.
def update_shuttle_position(shuttle, *, latitude, longitude, updated_at=None):
    shuttle.latitude = latitude
    shuttle.longitude = longitude
    shuttle.last_updated_at = updated_at or datetime.now(timezone.utc)
    db.session.flush()
    return shuttle
