from backend.database import db


class FleetPublication(db.Model):
    """Receipt for retrying the publication of a specific reviewed fleet plan."""

    __tablename__ = "fleet_publications"

    plan_id = db.Column(db.String(64), primary_key=True)
    settings_hash = db.Column(db.String(64), nullable=False)
    result = db.Column(db.JSON, nullable=False)
