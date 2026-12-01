from backend.database import db


def effective_seats(physical_capacity, seat_limit):
    """Seats a route may sell: the vehicle's capacity, optionally lowered by a route seat limit."""
    return physical_capacity if seat_limit is None else min(physical_capacity, seat_limit)


class ShuttleRoute(db.Model):
    """Scheduled company shuttle route connecting a starting hub to a destination and stops."""

    __tablename__ = "shuttle_routes"

    id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.Identity(),
        primary_key=True,
    )
    name = db.Column(db.Text, nullable=True)
    shuttle_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("shuttles.id"),
        nullable=False,
    )
    seat_limit = db.Column(db.Integer, db.CheckConstraint("seat_limit > 0"), nullable=True)
    driver_user_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("users.id"),
        nullable=True,
    )
    pickup_location_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("pickup_locations.id"),
        nullable=False,
    )
    destination_location_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("pickup_locations.id"),
        nullable=True,
    )
    arrival_time = db.Column(db.Time, nullable=False)
    departure_time = db.Column(db.Time, nullable=False)
    route_type = db.Column(
        db.Enum(
            "BART", "BUS", "SHUTTLE", name="transit_route_type",
            validate_strings=True, create_constraint=True,
        ),
        nullable=False,
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    # Return the route's active capacity, capped by seat_limit when configured.
    @property
    def display_name(self):
        return self.name or f"Route {self.id}"

    @property
    def effective_capacity(self):
        return effective_seats(self.shuttle.capacity if self.shuttle else 0, self.seat_limit)


class RouteStop(db.Model):
    """Ordered intermediate or terminal stop belonging to a shuttle route."""

    __tablename__ = "route_stops"

    id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.Identity(),
        primary_key=True,
    )
    shuttle_route_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("shuttle_routes.id"),
        nullable=False,
    )
    pickup_location_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("pickup_locations.id"),
        nullable=True,
    )
    name = db.Column(db.Text, nullable=False)
    address = db.Column(db.Text, nullable=False)
    latitude = db.Column(db.Numeric(9, 7), nullable=False)
    longitude = db.Column(db.Numeric(10, 7), nullable=False)
    stop_order = db.Column(db.Integer, nullable=False)
    arrival_time = db.Column(db.Time, nullable=True)
    departure_time = db.Column(db.Time, nullable=True)

    __table_args__ = (
        db.CheckConstraint("stop_order > 0", name="route_stops_order_positive"),
        db.CheckConstraint("latitude BETWEEN -90 AND 90", name="route_stops_lat_range"),
        db.CheckConstraint("longitude BETWEEN -180 AND 180", name="route_stops_lng_range"),
        db.UniqueConstraint("shuttle_route_id", "stop_order", name="route_stops_route_order_unique"),
    )
