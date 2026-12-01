from backend.models.Company import Company
from backend.models.Employee import Employee
from backend.models.FleetPublication import FleetPublication
from backend.models.Location import PickupLocation
from backend.models.Route import RouteStop, ShuttleRoute
from backend.models.Shuttle import Shuttle
from backend.models.User import User
from backend.models.relationships import configure_relationships

configure_relationships()

__all__ = [
    "Company",
    "Employee",
    "FleetPublication",
    "PickupLocation",
    "RouteStop",
    "Shuttle",
    "ShuttleRoute",
    "User",
    "configure_relationships",
]
