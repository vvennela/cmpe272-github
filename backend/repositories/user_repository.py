from email_validator import EmailNotValidError, validate_email
from sqlalchemy.orm import joinedload, selectinload

from backend.database import db
from backend.models.Employee import Employee
from backend.models.User import User


# Validate and normalize an ASCII email address to lowercase.
def normalize_email(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 254:
        raise ValueError("Enter a valid email address.")
    try:
        result = validate_email(value.strip(), check_deliverability=False, allow_smtputf8=False)
        return result.ascii_email.lower()
    except EmailNotValidError as error:
        raise ValueError("Enter a valid email address.") from error


# Return a user row by primary key, or None if not found.
def get_by_id(user_id):
    return db.session.get(User, user_id)


# Look up a user case-insensitively by email address.
def get_by_email(email):
    if not email:
        return None
    return db.session.execute(
        db.select(User).where(db.func.lower(User.email) == email.strip().lower())
    ).scalar_one_or_none()


# Return all driver user accounts ordered by name, optionally restricted to active users.
def list_drivers(*, active_only=True):
    """Return users with the DRIVER role along with their driven routes."""
    stmt = db.select(User).options(selectinload(User.driven_routes)).where(User.role == "DRIVER")
    if active_only:
        stmt = stmt.where(User.is_active.is_(True))
    return db.session.execute(stmt.order_by(User.name, User.id)).scalars().all()


# Fetch a single driver account with their assigned routes eager-loaded.
def get_driver(user_id):
    stmt = (
        db.select(User)
        .options(selectinload(User.driven_routes))
        .where(User.id == user_id, User.role == "DRIVER")
    )
    return db.session.execute(stmt).scalar_one_or_none()


# Load a user along with their employee profile, assigned pickup location, and shuttle route.
def get_user_with_employee(user_id):
    stmt = (
        db.select(User)
        .options(
            joinedload(User.employee).joinedload(Employee.pickup_location),
            joinedload(User.employee).joinedload(Employee.office),
            joinedload(User.employee).joinedload(Employee.shuttle_route),
        )
        .where(User.id == user_id)
    )
    return db.session.execute(stmt).unique().scalar_one_or_none()


# Create and flush a new user account, hashing the password when supplied.
def create_user(*, name, address, email=None, password=None, role="EMPLOYEE", latitude=None, longitude=None, is_active=True):
    user = User(
        name=name,
        address=address,
        email=email,
        role=role,
        latitude=latitude,
        longitude=longitude,
        is_active=is_active,
    )
    if password is not None:
        user.set_password(password)
    db.session.add(user)
    db.session.flush()
    return user


def create_employee_account(*, name, address, email, password, latitude=None, longitude=None):
    """Create an EMPLOYEE user with its (unassigned) employee record; callers commit or roll back."""
    user = create_user(name=name, address=address, email=email, password=password,
                       role="EMPLOYEE", latitude=latitude, longitude=longitude)
    db.session.add(Employee(user_id=user.id))
    db.session.flush()
    return user
