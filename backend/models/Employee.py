from backend.database import db


class Employee(db.Model):
    """Links an employee user account to their assigned pickup hub and shuttle route."""

    __tablename__ = "employees"

    id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.Identity(),
        primary_key=True,
    )
    user_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("users.id"),
        nullable=False,
        unique=True,
    )
    pickup_location_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("pickup_locations.id"),
        nullable=True,
    )
    shuttle_route_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("shuttle_routes.id"),
        nullable=True,
    )
    # Company campus (COMPANY pickup location) the employee commutes to; None means the company default.
    office_location_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("pickup_locations.id"),
        nullable=True,
    )
