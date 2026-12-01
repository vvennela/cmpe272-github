from backend.database import db


class Company(db.Model):
    """Singleton company configuration row (id = 1) used as default work destination."""

    __tablename__ = "company"

    id = db.Column(db.Integer, primary_key=True, default=1)
    name = db.Column(db.String(255), nullable=False)
    address = db.Column(db.Text, nullable=False)
    latitude = db.Column(db.Numeric(9, 7), nullable=True)
    longitude = db.Column(db.Numeric(10, 7), nullable=True)

    __table_args__ = (
        db.CheckConstraint("id = 1", name="company_singleton_id"),
        db.CheckConstraint("latitude IS NULL OR (latitude BETWEEN -90 AND 90)", name="company_lat_range"),
        db.CheckConstraint("longitude IS NULL OR (longitude BETWEEN -180 AND 180)", name="company_lng_range"),
    )
