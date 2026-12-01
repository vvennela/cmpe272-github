from werkzeug.security import check_password_hash, generate_password_hash

from backend.database import db


class User(db.Model):
    """Map the existing users table; passwords are set through set_password."""

    __tablename__ = "users"

    id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.Identity(),
        primary_key=True,
    )
    name = db.Column(db.Text, nullable=False)
    address = db.Column(db.Text, nullable=False)
    latitude = db.Column(db.Numeric(9, 7), nullable=True)
    longitude = db.Column(db.Numeric(10, 7), nullable=True)
    email = db.Column(db.Text, nullable=True)
    __table_args__ = (
        db.Index("users_email_unique", db.func.lower(email), unique=True),
        db.CheckConstraint("latitude IS NULL OR (latitude BETWEEN -90 AND 90)", name="users_lat_range"),
        db.CheckConstraint("longitude IS NULL OR (longitude BETWEEN -180 AND 180)", name="users_lng_range"),
    )
    password_hash = db.Column(db.Text, nullable=False)
    role = db.Column(
        db.Enum(
            "EMPLOYEE", "ADMIN", "DRIVER", name="user_role",
            validate_strings=True, create_constraint=True,
        ),
        nullable=False,
        default="EMPLOYEE",
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    def set_password(self, password):
        """Hash a password without keeping its plaintext on the model."""
        if not isinstance(password, str) or not password:
            raise ValueError("Password must be a non-empty string.")
        self.password_hash = generate_password_hash(password, method="scrypt")

    def check_password(self, password):
        """Return False for an incorrect password or an unusable stored hash."""
        if not isinstance(password, str) or not password or not self.password_hash:
            return False
        try:
            return check_password_hash(self.password_hash, password)
        except (ValueError, TypeError):
            return False
