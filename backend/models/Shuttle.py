from backend.database import db


class Shuttle(db.Model):
    """Shuttle vehicle entity with passenger capacity and last reported GPS coordinates."""

    __tablename__ = "shuttles"

    id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.Identity(),
        primary_key=True,
    )
    name = db.Column(db.Text, nullable=True)
    capacity = db.Column(db.Integer, nullable=False)
    longitude = db.Column(db.Numeric(10, 7), nullable=False)
    latitude = db.Column(db.Numeric(9, 7), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    last_updated_at = db.Column(db.DateTime(timezone=True), nullable=True)

    __table_args__ = (
        db.CheckConstraint("capacity > 0", name="shuttles_capacity_positive"),
        db.CheckConstraint("latitude BETWEEN -90 AND 90", name="shuttles_lat_range"),
        db.CheckConstraint("longitude BETWEEN -180 AND 180", name="shuttles_lng_range"),
    )
