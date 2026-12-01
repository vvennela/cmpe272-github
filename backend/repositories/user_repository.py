from sqlalchemy.orm import joinedload, selectinload

from backend.database import db
from backend.models.Employee import Employee
from backend.models.User import User


def get_by_id(user_id):
    return db.session.get(User, user_id)


def get_by_email(email):
    if not email:
        return None
    return db.session.execute(
        db.select(User).where(db.func.lower(User.email) == email.strip().lower())
    ).scalar_one_or_none()


def list_drivers(*, active_only=True):
    """Return users with the DRIVER role along with their driven routes."""
    stmt = db.select(User).options(selectinload(User.driven_routes)).where(User.role == "DRIVER")
    if active_only:
        stmt = stmt.where(User.is_active.is_(True))
    return db.session.execute(stmt.order_by(User.name, User.id)).scalars().all()


def get_user_with_employee(user_id):
    stmt = (
        db.select(User)
        .options(
            joinedload(User.employee).joinedload(Employee.pickup_location),
            joinedload(User.employee).joinedload(Employee.shuttle_route),
        )
        .where(User.id == user_id)
    )
    return db.session.execute(stmt).unique().scalar_one_or_none()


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
