from dataclasses import dataclass

from backend.repositories import company_repository, location_repository, route_repository
from backend.services.geo import distance_km
from backend.services.integrations import bart_adapter


@dataclass
class BoardingPoint:
    """An administrator-configured location or stop where a shuttle can be boarded."""

    route: object
    location_id: int
    name: str
    address: str
    lat: float
    lng: float
    stop_order: int
    departure_time: object
    arrival_time: object


@dataclass
class CommuteContext:
    home_coords: dict
    home_address: str
    work_coords: dict
    work_name: str
    work_address: str
    configured_hubs: list
    active_routes: list
    home_bart_stations: list
    hub_bart_connections: list


def discover_candidates(home_coords, home_address, *, max_hub_walk_km=2.5, max_bart_hub_km=3.0):
    """Gather feasible company hubs, shuttle routes, and nearby BART connections."""
    company = company_repository.get_company()
    if company is None or company.latitude is None or company.longitude is None:
        raise ValueError("Company work destination and coordinates are not configured yet.")

    work_coords = {"lat": float(company.latitude), "lng": float(company.longitude)}
    locations = [loc for loc in location_repository.list_locations(active_only=True) if loc.type != "COMPANY"]
    routes = route_repository.list_routes(active_only=True)

    # Rank configured hubs by straight-line distance from employee home.
    hub_distances = []
    for loc in locations:
        loc_coords = {"lat": float(loc.latitude), "lng": float(loc.longitude)}
        dist = distance_km(home_coords, loc_coords)
        hub_distances.append((dist, loc))
    hub_distances.sort(key=lambda pair: pair[0])

    # Discover BART stations near home and near each active configured pickup hub.
    home_bart_stations = bart_adapter.nearest_stations(home_coords, max_distance_km=25.0, limit=3)

    hub_bart_connections = []
    for _, hub in hub_distances:
        hub_coords = {"lat": float(hub.latitude), "lng": float(hub.longitude)}
        nearby_barts = bart_adapter.nearest_stations(hub_coords, max_distance_km=max_bart_hub_km, limit=2)
        for bart_dist, station in nearby_barts:
            hub_bart_connections.append({
                "hub": hub,
                "hubCoords": hub_coords,
                "station": station,
                "stationCoords": {"lat": station.lat, "lng": station.lng},
                "stationToHubKm": bart_dist,
            })

    return CommuteContext(
        home_coords=home_coords,
        home_address=home_address,
        work_coords=work_coords,
        work_name=company.name,
        work_address=company.address,
        configured_hubs=[hub for _, hub in hub_distances],
        active_routes=routes,
        home_bart_stations=home_bart_stations,
        hub_bart_connections=hub_bart_connections,
    )
