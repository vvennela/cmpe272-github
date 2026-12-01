from abc import ABC, abstractmethod


class RankingStrategy(ABC):
    """Strategy interface for ordering feasible multimodal commute itineraries."""

    name = "fastest"

    # Return the tuple used by sorted() to rank candidate itineraries under this strategy.
    @abstractmethod
    def sort_key(self, itinerary):
        raise NotImplementedError


class FastestStrategy(RankingStrategy):
    name = "fastest"

    # Prioritize lowest total travel duration, breaking ties by transfers then walk distance.
    def sort_key(self, itinerary):
        return (
            itinerary.total_duration_minutes,
            itinerary.transfer_count,
            itinerary.walking_distance_meters,
        )


class FewestTransfersStrategy(RankingStrategy):
    name = "fewest_transfers"

    # Prioritize fewest transfers, breaking ties by total duration then walk distance.
    def sort_key(self, itinerary):
        return (
            itinerary.transfer_count,
            itinerary.total_duration_minutes,
            itinerary.walking_distance_meters,
        )


class LeastWalkingStrategy(RankingStrategy):
    name = "least_walking"

    # Prioritize shortest walking distance, breaking ties by total duration then transfers.
    def sort_key(self, itinerary):
        return (
            itinerary.walking_distance_meters,
            itinerary.total_duration_minutes,
            itinerary.transfer_count,
        )


STRATEGIES = {
    "fastest": FastestStrategy(),
    "fewest_transfers": FewestTransfersStrategy(),
    "least_walking": LeastWalkingStrategy(),
}


def rank_itineraries(itineraries, preference="fastest"):
    """Rank feasible itineraries without mutating itinerary generation logic."""
    strategy = STRATEGIES.get(preference)
    if strategy is None:
        raise ValueError("preference must be fastest, fewest_transfers, or least_walking.")
    ordered = sorted(itineraries, key=strategy.sort_key)
    for index, itinerary in enumerate(ordered, start=1):
        itinerary.rank = index
    return ordered
