from datetime import date, datetime, time

from werkzeug.exceptions import BadRequest

from backend.repositories import company_repository
from backend.services.commute_planner.candidate_discovery import discover_candidates
from backend.services.commute_planner.itinerary_generator import generate_itineraries
from backend.services.commute_planner.scoring_engine import STRATEGIES, rank_itineraries
from backend.services.commute_planner.transfer_validator import PACIFIC
from backend.services.geo import parse_lat_lng
from backend.services.integrations import transit_adapter


VALID_MODES = {"WALK", "BUS", "BART", "SHUTTLE", "DRIVE"}


# Parse optional HH:MM or HH:MM:SS target departure/arrival time input.
def _parse_clock_time(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise BadRequest("Time must be formatted as HH:MM.")
    parts = value.strip().split(":")
    if len(parts) not in (2, 3):
        raise BadRequest("Time must be formatted as HH:MM.")
    try:
        return time(int(parts[0]), int(parts[1]))
    except ValueError as exc:
        raise BadRequest("Invalid time value.") from exc


def plan_commute(user, data):
    """Coordinate candidate discovery, leg generation, validation, and ranking."""
    origin_payload = data.get("origin") or {}
    origin_address = user.address
    origin_coords = None

    if isinstance(origin_payload, dict) and (origin_payload.get("lat") is not None or origin_payload.get("lng") is not None):
        try:
            lat, lng = parse_lat_lng(origin_payload.get("lat"), origin_payload.get("lng"), required=True)
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc
        origin_coords = {"lat": lat, "lng": lng}
        origin_address = origin_payload.get("address") or user.address
    elif isinstance(origin_payload, dict) and origin_payload.get("address"):
        origin_address = origin_payload["address"].strip()
        geo = transit_adapter.geocode(origin_address)
        if geo:
            origin_coords = {"lat": geo["lat"], "lng": geo["lng"]}
    elif user.latitude is not None and user.longitude is not None:
        origin_coords = {"lat": float(user.latitude), "lng": float(user.longitude)}
    elif user.address:
        geo = transit_adapter.geocode(user.address)
        if geo:
            origin_coords = {"lat": geo["lat"], "lng": geo["lng"]}

    if origin_coords is None:
        raise BadRequest("Save your home coordinates or provide origin lat/lng to plan your commute.")

    time_mode = data.get("timeMode", "arrive_by")
    if time_mode not in ("arrive_by", "depart_at"):
        raise BadRequest("timeMode must be arrive_by or depart_at.")

    service_date = datetime.now(PACIFIC).date()
    if "serviceDate" in data:
        try:
            raw_date = data["serviceDate"]
            service_date = date.fromisoformat(raw_date)
            if service_date.isoformat() != raw_date:
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise BadRequest("serviceDate must be a calendar date formatted as YYYY-MM-DD.") from exc

    target_time = _parse_clock_time(data.get("targetTime"))
    preference = data.get("preference", "fastest")
    if preference not in STRATEGIES:
        raise BadRequest("preference must be fastest, fewest_transfers, or least_walking.")

    raw_modes = data.get("modes") or ["WALK", "BUS", "BART", "SHUTTLE"]
    if not isinstance(raw_modes, list) or not raw_modes:
        raise BadRequest("modes must be a non-empty list of transportation modes.")
    allowed_modes = {str(m).upper() for m in raw_modes}
    if not allowed_modes.issubset(VALID_MODES):
        raise BadRequest("Unsupported mode in modes list.")

    company = company_repository.get_company()
    if company is None or company.latitude is None or company.longitude is None:
        raise BadRequest("Company work destination coordinates are not configured by an administrator yet.")

    ctx = discover_candidates(origin_coords, origin_address)
    itineraries = generate_itineraries(
        ctx,
        target_time=target_time,
        time_mode=time_mode,
        allowed_modes=allowed_modes,
        service_date=service_date,
    )
    ranked = rank_itineraries(itineraries, preference=preference)

    limitations = []
    if not ctx.active_routes:
        limitations.append("No active company shuttle routes are configured.")
    elif not ranked:
        limitations.append(
            "No feasible multimodal itineraries matched your arrival/departure window and walking/transfer limits."
        )

    return {
        "origin": {"address": origin_address, **origin_coords},
        "destination": {
            "name": ctx.work_name,
            "address": ctx.work_address,
            **ctx.work_coords,
        },
        "preference": preference,
        "timeMode": time_mode,
        "serviceDate": service_date.isoformat(),
        "timeZone": PACIFIC.key,
        "targetTime": target_time.strftime("%H:%M") if target_time else None,
        "itineraries": [item.to_dict() for item in ranked],
        "limitations": limitations,
    }
