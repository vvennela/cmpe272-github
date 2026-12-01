"""Preview and publish fleet plans."""
import hashlib
import json
import re
from datetime import time

from sqlalchemy.orm import joinedload, selectinload
from werkzeug.exceptions import BadRequest, Conflict

from backend.database import db
from backend.models import Company, Employee, PickupLocation, Shuttle, ShuttleRoute, User
from backend.models.FleetPublication import FleetPublication
from backend.repositories import route_repository
from backend.services.fleet_capacity import daily_intervals, lock_fleet_writes
from backend.services.fleet_optimizer import FleetOptimizer


def _digest(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _ids(data, key):
    values = data.get(key)
    if not isinstance(values, list) or not values:
        raise BadRequest(f"Select at least one item for {key}.")
    if any(type(value) is not int or not 0 < value < 2**63 for value in values):
        raise BadRequest(f"Invalid identifier in {key}.")
    if len(values) != len(set(values)):
        raise BadRequest(f"Duplicate identifier in {key}.")
    return sorted(values)


def _minute(value):
    if not isinstance(value, str) or not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise BadRequest("Enter times as HH:MM on the same service day.")
    h, m = map(int, value.split(":"))
    return 60 * h + m


def _overrides(data, key, ids):
    values = data.get(key, {})
    if not isinstance(values, dict) or not values.keys() <= {str(i) for i in ids}:
        raise BadRequest(f"{key} must refer to selected IDs.")
    return values


def settings(data):
    roster, fleet = _ids(data, "employeeIds"), _ids(data, "shuttleIds")
    start, end = _minute(data.get("earliestPickup")), _minute(data.get("arriveBy"))
    if end <= start:
        raise BadRequest("Office arrival must follow the earliest pickup.")
    overrides = _overrides(data, "arrivalOverrides", roster)
    deadlines = {uid: _minute(value) for uid, value in overrides.items()}
    if any(deadline > end for deadline in deadlines.values()):
        raise BadRequest("Employee arrival deadlines cannot be later than the office arrival time.")
    if any(deadline <= start for deadline in deadlines.values()):
        raise BadRequest("Employee arrival deadlines must follow the earliest pickup.")
    limits = _overrides(data, "seatLimits", fleet)
    if any(type(value) is not int or value < 1 for value in limits.values()):
        raise BadRequest("Available seats must be positive whole numbers.")
    walk = data.get("maxWalkMinutes")
    if type(walk) is not int or not 1 <= walk <= 1440:
        raise BadRequest("Walking limit must be between 1 and 1440 minutes.")
    office = data.get("destinationId")
    if office is not None and (type(office) is not int or not 0 < office < 2**63):
        raise BadRequest("Select a valid office.")
    return {"employeeIds": roster, "shuttleIds": fleet, "destinationId": office,
            "startMinute": start, "endMinute": end, "deadlines": deadlines,
            "seatLimits": limits, "maxWalkMinutes": walk}


def _position(row):
    if row.latitude is None or row.longitude is None:
        return None
    return {"lat": float(row.latitude), "lng": float(row.longitude)}


def _location(row):
    return {"id": row.id, "name": row.name, "address": row.address, "position": _position(row)}


def _roster():
    return db.select(User).where(User.role == "EMPLOYEE", User.is_active.is_(True)).order_by(User.id)


def _fleet():
    return db.select(Shuttle).where(Shuttle.is_active.is_(True)).order_by(Shuttle.id)


def inputs():
    people = db.session.scalars(_roster())
    vehicles = db.session.scalars(_fleet())
    offices = db.session.scalars(db.select(PickupLocation).filter_by(type="COMPANY", is_active=True)
                                .order_by(PickupLocation.name, PickupLocation.id))
    company = db.session.get(Company, 1)
    return {"employees": [{"id": p.id, "name": p.name} for p in people],
            "shuttles": [{"id": s.id, "name": s.name or f"Shuttle {s.id}", "capacity": s.capacity}
                         for s in vehicles],
            "destinations": [{"id": p.id, "name": p.name} for p in offices],
            "company": {"name": company.name} if company and _position(company) else None}


def _vehicle_bookings(shuttle_ids):
    trips = db.select(ShuttleRoute).where(
        ShuttleRoute.is_active.is_(True), ShuttleRoute.shuttle_id.in_(shuttle_ids)
    ).options(joinedload(ShuttleRoute.pickup_location), joinedload(ShuttleRoute.destination_location),
              selectinload(ShuttleRoute.stops)).order_by(ShuttleRoute.id)
    bookings = {sid: [] for sid in shuttle_ids}
    for trip in db.session.scalars(trips):
        terminal = trip.destination_location or (trip.stops[-1] if trip.stops else None)
        for start, end in daily_intervals(trip.departure_time, trip.arrival_time):
            bookings[trip.shuttle_id].append({
                "start": start // 60_000_000, "end": (end + 59_999_999) // 60_000_000,
                "origin": _position(trip.pickup_location), "terminal": _position(terminal) if terminal else None,
            })
    return bookings


def _office(office_id):
    if office_id is None:
        office = db.session.get(Company, 1)
        if office is None or _position(office) is None:
            raise BadRequest("Configure company coordinates or select a campus destination.")
    else:
        office = db.session.get(PickupLocation, office_id)
        if office is None or office.type != "COMPANY" or not office.is_active:
            raise BadRequest("Select an active company destination.")
    return {**_location(office), "id": office_id}


def _selected_riders(cfg):
    roster = db.session.execute(
        _roster().add_columns(Employee.pickup_location_id, Employee.shuttle_route_id)
        .outerjoin(Employee, Employee.user_id == User.id).where(User.id.in_(cfg["employeeIds"]))
    )
    return [{"id": p.id, "name": p.name, "position": _position(p),
               "assignment": [hub_id, route_id],
               "deadline": cfg["deadlines"].get(str(p.id), cfg["endMinute"])}
              for p, hub_id, route_id in roster]


def _selected_vehicles(cfg):
    busy = _vehicle_bookings(cfg["shuttleIds"])
    vehicles = []
    for s in db.session.scalars(_fleet().where(Shuttle.id.in_(cfg["shuttleIds"]))):
        limit = cfg["seatLimits"].get(str(s.id), s.capacity)
        if limit > s.capacity:
            raise BadRequest("Available seats cannot exceed the shuttle's physical capacity.")
        vehicles.append({"id": s.id, "name": s.name or f"Shuttle {s.id}", "limit": limit,
                         "capacity": s.capacity, "busy": busy[s.id]})
    return vehicles


def _snapshot(cfg):
    destination = _office(cfg["destinationId"])
    riders = _selected_riders(cfg)
    vehicles = _selected_vehicles(cfg)
    hubs = db.session.scalars(db.select(PickupLocation).where(
        PickupLocation.is_active.is_(True), PickupLocation.type != "COMPANY"
    ).order_by(PickupLocation.id))
    if len(riders) != len(cfg["employeeIds"]) or len(vehicles) != len(cfg["shuttleIds"]):
        raise BadRequest("The roster and fleet must contain active employees and vehicles.")
    return {"destination": destination, "hubs": [_location(h) for h in hubs],
            "riders": riders, "vehicles": vehicles}


def _preview(cfg, snapshot):
    planner = FleetOptimizer(snapshot, cfg)
    plans = planner.alternatives()
    version = _digest([cfg, snapshot])
    for plan in plans:
        plan["id"] = _digest([version, plan])
    return {"destination": snapshot["destination"], "demand": planner.demand, "plans": plans}


def preview(body):
    cfg = settings(body)
    return _preview(cfg, _snapshot(cfg))


def _persist_route(trip, hubs, office):
    def stop_row(location, arrival, departure):
        return {"pickup_location_id": location["id"], "name": location["name"],
                "address": location["address"], "latitude": location["position"]["lat"],
                "longitude": location["position"]["lng"], "arrival_time": arrival,
                "departure_time": departure}

    pickups = trip["stops"]
    stops = []
    for stop in pickups[1:]:
        departure = time.fromisoformat(stop["departure"])
        previous = departure.hour * 60 + departure.minute - 1
        stops.append(stop_row(hubs[stop["hubId"]], time(previous // 60, previous % 60), departure))
    arrival = time.fromisoformat(trip["arrival"])
    stops.append(stop_row(office, arrival, None))
    return route_repository.create_route(
        name=f'{trip["shuttleName"]} to {office["name"]}', shuttle_id=trip["shuttleId"],
        pickup_location_id=pickups[0]["hubId"], destination_location_id=office["id"],
        departure_time=time.fromisoformat(trip["departure"]), arrival_time=arrival, stops=stops,
    )


def _selected_plan(cfg, plan_id):
    try:
        snapshot = _snapshot(cfg)
    except BadRequest as error:
        raise Conflict("Planning inputs changed. Generate fresh plans.") from error
    plan = next((p for p in _preview(cfg, snapshot)["plans"] if p["id"] == plan_id), None)
    if plan is None:
        raise Conflict("The network or roster changed. Generate fresh plans.")
    if not plan["routes"]:
        raise Conflict("No feasible trips to publish.")
    return plan, snapshot


def _assign_riders(route_id, stops, employees):
    for stop in stops:
        for uid in stop["riderIds"]:
            employee = employees.get(uid)
            if employee is None:
                employee = Employee(user_id=uid)
                db.session.add(employee)
            employee.pickup_location_id = stop["hubId"]
            employee.shuttle_route_id = route_id


def _publish_routes(plan, snapshot, employee_ids):
    hubs = {h["id"]: h for h in snapshot["hubs"]}
    employees = {e.user_id: e for e in db.session.scalars(
        db.select(Employee).where(Employee.user_id.in_(employee_ids))
    )}
    for unserved in plan["unassigned"]:
        employee = employees.get(unserved["id"])
        if employee is not None:
            employee.pickup_location_id = None
            employee.shuttle_route_id = None
    capacities = {v["id"]: v["capacity"] for v in snapshot["vehicles"]}
    route_ids = []
    for trip in plan["routes"]:
        route = _persist_route(trip, hubs, snapshot["destination"])
        if trip["capacity"] < capacities[route.shuttle_id]:
            route.seat_limit = trip["capacity"]
        route_ids.append(route.id)
        _assign_riders(route.id, trip["stops"], employees)
    return route_ids


def publish(body):
    cfg = settings(body)
    plan_id = body.get("planId")
    if not isinstance(plan_id, str) or not re.fullmatch("[0-9a-f]{64}", plan_id):
        raise BadRequest("Choose a generated plan to publish.")
    lock_fleet_writes()
    receipt = db.session.get(FleetPublication, plan_id)
    settings_hash = _digest(cfg)
    if receipt is not None:
        if receipt.settings_hash != settings_hash:
            raise Conflict("The selected plan does not match the planning inputs.")
        return receipt.result
    plan, snapshot = _selected_plan(cfg, plan_id)
    route_ids = _publish_routes(plan, snapshot, cfg["employeeIds"])
    result = {"routeIds": route_ids, "served": plan["metrics"]["served"]}
    db.session.add(FleetPublication(plan_id=plan_id, settings_hash=settings_hash, result=result))
    db.session.commit()
    return result
