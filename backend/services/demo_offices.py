"""Office destinations and employee rosters for the two local demos."""
from flask import current_app

from backend.database import db
from backend.models import Employee, PickupLocation, User
from backend.services.fleet_capacity import lock_fleet_writes
from backend.services.geo import distance_km

# These are example workplaces. Homes in the small demo sit by its two existing pickup hubs.
CAMPUSES = (
    ("San Francisco office", "California St & Davis St, San Francisco, CA", 37.7932, -122.3974,
     "demo.sf-office@example.test", "Sunnyvale Transit Center"),
    ("Oakland office", "Broadway & 14th St, Oakland, CA", 37.8043, -122.2712,
     "demo.oakland-office@example.test", "Berryessa / North San José"),
)
SAMPLE_PASSWORD_HASH = "!mock-account-no-login!"


def position(place):
    return {"lat": place.latitude, "lng": place.longitude}


def nearby_sample_employees():
    query = (db.select(Employee, User)
             .join(User, User.id == Employee.user_id)
             .where(User.role == "EMPLOYEE", User.is_active, User.password_hash == SAMPLE_PASSWORD_HASH,
                    User.email.like("employee-%@bayarea.example.test"), User.latitude.is_not(None),
                    User.longitude.is_not(None), Employee.shuttle_route_id.is_(None),
                    Employee.office_location_id.is_(None)))
    hubs = db.session.scalars(db.select(PickupLocation).where(
        PickupLocation.type != "COMPANY", PickupLocation.is_active)).all()
    # 1.8 km straight-line is the planner's default 30-minute walk with its sidewalk detour.
    return [(employee, position(user)) for employee, user in db.session.execute(query)
            if any(distance_km(position(user), position(hub)) <= 1.8 for hub in hubs)]


def add_class_rider(campus, email, hub_name):
    if db.session.scalar(db.select(User.id).filter_by(email=email)) is not None:
        return
    hub = db.session.scalar(db.select(PickupLocation).where(
        PickupLocation.name == hub_name, PickupLocation.type != "COMPANY", PickupLocation.is_active)
        .order_by(PickupLocation.id).limit(1))
    if hub is None:
        return
    user = User(name=campus.name + " demo rider", address="Sample residence near " + hub.name,
                latitude=hub.latitude, longitude=hub.longitude, email=email,
                password_hash=SAMPLE_PASSWORD_HASH, role="EMPLOYEE")
    db.session.add(user)
    db.session.flush()
    db.session.add(Employee(user_id=user.id, office_location_id=campus.id))


def seed_offices():
    class_demo = current_app.config.get("DEMO_MODE")
    if not (class_demo or current_app.config.get("DEMO_ACCESS")):
        return
    lock_fleet_writes()
    if not class_demo and db.session.scalar(db.select(User.id).where(
            User.email == "employee-0001@bayarea.example.test", User.password_hash == SAMPLE_PASSWORD_HASH)) is None:
        return

    candidates = None
    for name, address, latitude, longitude, email, hub_name in CAMPUSES:
        existing = db.select(PickupLocation.id).where(
            PickupLocation.type == "COMPANY", (PickupLocation.name == name) | (PickupLocation.address == address))
        if db.session.scalar(existing.limit(1)) is not None:
            continue
        campus = PickupLocation(type="COMPANY", name=name, address=address, latitude=latitude, longitude=longitude)
        db.session.add(campus)
        db.session.flush()
        if class_demo:
            add_class_rider(campus, email, hub_name)
        else:
            if candidates is None:
                candidates = nearby_sample_employees()
            candidates.sort(key=lambda row: (distance_km(row[1], position(campus)), row[0].id))
            for employee, _ in candidates[:8]:
                employee.office_location_id = campus.id
            candidates = candidates[8:]
