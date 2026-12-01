from backend.database import db


class PickupLocation(db.Model):
    """Administrator-configured pickup hub or company destination."""

    __tablename__ = "pickup_locations"

    id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.Identity(),
        primary_key=True,
    )
    type = db.Column(
        db.Enum(
            "COMPANY", "BART", "BUS_STOP", name="pickup_location_type",
            validate_strings=True, create_constraint=True,
        ),
        nullable=False,
    )
    parking_notes = db.Column(db.Text, nullable=True)
    bike_parking_notes = db.Column(db.Text, nullable=True)
    name = db.Column(db.Text, nullable=False)
    address = db.Column(db.Text, nullable=False)
    longitude = db.Column(db.Numeric(10, 7), nullable=False)
    latitude = db.Column(db.Numeric(9, 7), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (
        db.CheckConstraint("latitude BETWEEN -90 AND 90", name="pickup_locations_lat_range"),
        db.CheckConstraint("longitude BETWEEN -180 AND 180", name="pickup_locations_lng_range"),
    )
