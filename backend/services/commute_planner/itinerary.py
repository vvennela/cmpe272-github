from dataclasses import dataclass, field
from typing import Optional


@dataclass
class CommuteLeg:
    """Base component for a single segment inside a multimodal commute itinerary."""

    mode: str
    origin: dict
    destination: dict
    duration_minutes: int
    distance_meters: int
    departure_time: Optional[str] = None
    arrival_time: Optional[str] = None
    departure_at: Optional[str] = None
    arrival_at: Optional[str] = None
    instructions: list[str] = field(default_factory=list)
    polyline: Optional[str] = None
    is_scheduled: bool = False
    line_name: Optional[str] = None
    shuttle_id: Optional[int] = None
    route_id: Optional[int] = None
    available_seats: Optional[int] = None
    source: str = "internal"
    warning: Optional[str] = None
    internal_transfers: int = 0

    # Serialize leg mode, geometry, schedule flags, and provider metadata for API responses.
    def to_dict(self):
        return {
            "mode": self.mode,
            "origin": self.origin,
            "destination": self.destination,
            "durationMinutes": self.duration_minutes,
            "distanceMeters": self.distance_meters,
            "departureTime": self.departure_time,
            "arrivalTime": self.arrival_time,
            "departureAt": self.departure_at,
            "arrivalAt": self.arrival_at,
            "timeKind": "scheduled" if self.is_scheduled else "estimated",
            "isScheduled": self.is_scheduled,
            "instructions": self.instructions,
            "polyline": self.polyline,
            "lineName": self.line_name,
            "shuttleId": self.shuttle_id,
            "routeId": self.route_id,
            "availableSeats": self.available_seats,
            "source": self.source,
            "warning": self.warning,
        }


class WalkLeg(CommuteLeg):
    # Construct a pedestrian leg with mode fixed to WALK.
    def __init__(self, **kwargs):
        super().__init__(mode="WALK", **kwargs)


class BusLeg(CommuteLeg):
    # Construct a public bus transit leg with mode fixed to BUS.
    def __init__(self, **kwargs):
        super().__init__(mode="BUS", **kwargs)


class BartLeg(CommuteLeg):
    # Construct a BART rail transit leg with mode fixed to BART.
    def __init__(self, **kwargs):
        super().__init__(mode="BART", **kwargs)


class ShuttleLeg(CommuteLeg):
    # Construct a company shuttle leg with mode fixed to SHUTTLE.
    def __init__(self, **kwargs):
        super().__init__(mode="SHUTTLE", **kwargs)


class DriveLeg(CommuteLeg):
    # Construct a personal driving leg with mode fixed to DRIVE.
    def __init__(self, **kwargs):
        super().__init__(mode="DRIVE", **kwargs)


@dataclass
class Itinerary:
    """Composite multimodal commute made up of ordered CommuteLeg segments."""

    scenario: str
    legs: list[CommuteLeg]
    waiting_minutes: int = 0
    total_duration_minutes: int = 0
    walking_distance_meters: int = 0
    transfer_count: int = 0
    warnings: list[str] = field(default_factory=list)
    rank: int = 0

    # Derive total duration, walk distance, transfer count, and unique warnings from legs.
    def __post_init__(self):
        # Compute aggregate metrics from constituent legs and wait time.
        in_vehicle_and_walk = sum(leg.duration_minutes for leg in self.legs)
        self.total_duration_minutes = in_vehicle_and_walk + max(0, self.waiting_minutes)
        self.walking_distance_meters = sum(leg.distance_meters for leg in self.legs if leg.mode == "WALK")
        # Count transitions between motorized/shuttle/transit legs or distinct non-walk legs minus 1.
        non_walk = [leg for leg in self.legs if leg.mode != "WALK"]
        self.transfer_count = max(0, len(non_walk) - 1) + sum(leg.internal_transfers for leg in non_walk)
        for leg in self.legs:
            if leg.warning and leg.warning not in self.warnings:
                self.warnings.append(leg.warning)

    # Return the formatted local departure clock string of the first leg.
    @property
    def departure_time(self):
        return self.legs[0].departure_time if self.legs else None

    # Return the formatted local arrival clock string of the final leg.
    @property
    def arrival_time(self):
        return self.legs[-1].arrival_time if self.legs else None

    # Serialize the ranked itinerary summary and ordered legs for the commute API.
    def to_dict(self):
        return {
            "rank": self.rank,
            "scenario": self.scenario,
            "departureTime": self.departure_time,
            "arrivalTime": self.arrival_time,
            "totalDurationMinutes": self.total_duration_minutes,
            "waitingMinutes": self.waiting_minutes,
            "totalDistanceMeters": sum(leg.distance_meters for leg in self.legs),
            "walkingDistanceMeters": self.walking_distance_meters,
            "transferCount": self.transfer_count,
            "hasEstimatedSegments": any(not leg.is_scheduled for leg in self.legs),
            "warnings": self.warnings,
            "legs": [leg.to_dict() for leg in self.legs],
        }
