"""Plan morning shuttle routes from employee homes to the office."""
from functools import cache
from itertools import pairwise

from backend.services.geo import distance_km, is_preferred_pickup
from backend.services.integrations.transit_adapter import estimate_segment


# Format integer minutes after midnight as an HH:MM clock string.
def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def latest_slot(duration, deadline, earliest, busy):
    """Fit a contiguous trip before the deadline around existing daily services."""
    finish = deadline
    for start, end in reversed(busy):
        if start < finish and finish - duration < end:
            finish = start
    return finish if finish - duration >= earliest else None


# Generate candidate hub visit orders when inserting a rider's hub into a route.
def pickup_orders(order, hub):
    if hub in order:
        yield order
        return
    for index in range(len(order) + 1):
        yield order[:index] + [hub] + order[index:]


# Score adding a rider to a vehicle trip according to the active optimization priority.
def trip_score(strategy, trip, current, walk):
    driving = trip["driveMinutes"] - current.get("driveMinutes", 0)
    commute = trip["rideMinutes"] - current.get("rideMinutes", 0) + walk
    if strategy == "compact":
        return (not current, driving, commute, -trip["capacity"])
    if strategy == "direct":
        return (commute, driving, not current)
    if strategy == "parallel":
        return (bool(current), commute, driving)
    return (walk, commute, driving)


# Aggregate served count and average walk/ride/drive durations across planned trips.
def plan_metrics(trips, served, unassigned):
    walking = sum(trip["walkMinutes"] for trip in trips)
    riding = sum(trip["rideMinutes"] for trip in trips)
    return {
        "served": served, "unassigned": unassigned, "vehicles": len(trips),
        "avgWalkMinutes": round(walking / served, 1) if served else 0,
        "avgRideMinutes": round(riding / served, 1) if served else 0,
        "avgCommuteMinutes": round((walking + riding) / served, 1) if served else 0,
        "driveMinutes": sum(trip["driveMinutes"] for trip in trips),
    }


class FleetOptimizer:
    # Initialize optimizer caches and precompute employee walking options to hubs.
    def __init__(self, snapshot, settings):
        self.settings = settings
        self.riders = {row["id"]: row for row in snapshot["riders"]}
        self.vehicles = snapshot["vehicles"]
        self.hubs = {row["id"]: row for row in snapshot["hubs"]}
        self.destination = snapshot["destination"]
        self.walks = {}
        self.demand = self._measure_demand()
        # Cache only for this preview, including its selected office and hub coordinates.
        self.drive = cache(self._drive)
        self.occupied = cache(self._occupied)

    # Summarize employee demand by nearest hub and identify underserved or un-geocoded riders.
    def _measure_demand(self):
        groups = {h: {"id": h, "name": row["name"], "count": 0, "underserved": 0}
                  for h, row in self.hubs.items()}
        underserved, missing = [], []
        for uid, rider in self.riders.items():
            self.walks[uid] = {}
            person = {"id": uid, "name": rider["name"]}
            home = rider["position"]
            if home is None:
                missing.append(person)
                continue
            distances = {h: distance_km(home, row["position"]) for h, row in self.hubs.items()}
            preferred = [h for h, km in distances.items() if is_preferred_pickup(self.hubs[h]["name"], km)]
            ranked = sorted(preferred or self.hubs, key=lambda h: (distances[h], h))
            nearest = ranked[0] if ranked else None
            if nearest is not None:
                groups[nearest]["count"] += 1
            for h in ranked:
                walk = estimate_segment("WALK", home, self.hubs[h]["position"], "", "").duration_minutes
                if walk > self.settings["maxWalkMinutes"]:
                    break
                self.walks[uid][h] = walk
            if not self.walks[uid]:
                if nearest is not None:
                    groups[nearest]["underserved"] += 1
                underserved.append({
                    **person, "area": f'{home["lat"]:.2f}, {home["lng"]:.2f}',
                    "nearestHub": self.hubs[nearest]["name"] if nearest is not None else None,
                    "reason": "No pickup hub within the walking limit.",
                })
        return {"hubs": list(groups.values()), "underserved": underserved, "missingCoordinates": missing}

    # Estimate driving minutes from hub a to hub b (or office destination when b is None).
    def _drive(self, a, b):
        start = self.hubs[a]["position"]
        end = (self.destination if b is None else self.hubs[b])["position"]
        return estimate_segment("DRIVE", start, end, "", "").duration_minutes

    def _occupied(self, vehicle_id, first_hub):
        """Reserve time to reposition around other services with known endpoints."""
        vehicle = next(v for v in self.vehicles if v["id"] == vehicle_id)
        # Estimate deadhead repositioning minutes between two map coordinates.
        def transfer(a, b):
            if a is None or b is None or a == b:
                return 0
            return estimate_segment("DRIVE", a, b, "", "").duration_minutes

        occupied = []
        for booking in vehicle["busy"]:
            start = booking["start"] - transfer(self.destination["position"], booking["origin"])
            end = booking["end"] + transfer(booking["terminal"], self.hubs[first_hub]["position"])
            if end - start >= 1440:
                return [(0, 1440)]
            # These are repeating daily services, so yesterday's repositioning
            # and the time needed to reach tomorrow's trip can cross midnight.
            for offset in (-1440, 0, 1440):
                left, right = max(0, start + offset), min(1440, end + offset)
                if left < right:
                    occupied.append((left, right))
        return sorted(occupied)

    # Schedule an ordered stop list ending before deadline and compute walk/ride metrics.
    def _schedule(self, vehicle, order, riders_at, deadline):
        legs = [self.drive(a, b) for a, b in pairwise((*order, None))]
        # One minute of boarding time at each intermediate pickup, after its arrival.
        drive = sum(legs)
        duration = drive + len(order) - 1
        arrival = latest_slot(duration, deadline, self.settings["startMinute"], self.occupied(vehicle["id"], order[0]))
        if arrival is None:
            return None
        minute = arrival - duration
        stops = []
        total_ride = total_walk = 0
        for index, hub in enumerate(order):
            riders = riders_at[hub]
            total_ride += len(riders) * (arrival - minute)
            total_walk += sum(self.walks[uid][hub] for uid in riders)
            stops.append({"hubId": hub, "name": self.hubs[hub]["name"],
                          "departure": clock(minute), "riderIds": sorted(riders)})
            minute += legs[index] + 1
        return {"shuttleId": vehicle["id"], "shuttleName": vehicle["name"],
                "capacity": vehicle["limit"], "arrival": clock(arrival),
                "departure": stops[0]["departure"], "stops": stops, "driveMinutes": drive,
                "rideMinutes": total_ride, "walkMinutes": total_walk}

    # Yield feasible trips adding rider_id to vehicle at any walkable hub except blocked_hub.
    def _pickup_options(self, rider_id, vehicle, current, blocked_hub):
        stops = {stop["hubId"]: stop["riderIds"] for stop in current.get("stops", [])}
        passengers = [uid for group in stops.values() for uid in group]
        if len(passengers) >= vehicle["limit"]:
            return

        deadline = min(self.riders[uid]["deadline"] for uid in [*passengers, rider_id])
        order = list(stops)
        for hub, walk in self.walks[rider_id].items():
            if hub == blocked_hub:
                continue
            boarding = {**stops, hub: [*stops.get(hub, []), rider_id]}
            for path in pickup_orders(order, hub):
                trip = self._schedule(vehicle, path, boarding, deadline)
                if trip is not None:
                    yield trip, walk

    # Choose the lowest-scoring feasible trip for rider_id across all vehicles.
    def _best_trip(self, rider_id, routes, strategy, blocked_hub):
        best = None
        best_score = None
        for vehicle in self.vehicles:
            current = routes.get(vehicle["id"], {})
            for trip, walk in self._pickup_options(rider_id, vehicle, current, blocked_hub):
                score = trip_score(strategy, trip, current, walk)
                if best_score is None or score < best_score:
                    best, best_score = trip, score
        return best

    # Explain why a rider could not be placed on any scheduled shuttle trip.
    def _unassigned_reason(self, rider_id, blocked_hub):
        if self.riders[rider_id]["position"] is None:
            return "Missing home coordinates."
        hubs = self.walks[rider_id]
        if not hubs:
            return "No pickup hub within the walking limit."
        if len(hubs) == 1 and blocked_hub in hubs:
            return "This option omits the rider's only walkable hub."
        return "No available seat or route within the selected time window."

    # Greedily build a complete fleet plan for a given scoring strategy.
    def _build(self, strategy, blocked_hub=None):
        routes = {}
        unassigned = []
        # Give riders with fewer pickup options first choice, then use arrival deadlines.
        roster = sorted(self.riders, key=lambda uid: (len(self.walks[uid]), self.riders[uid]["deadline"], uid))
        for uid in roster:
            trip = self._best_trip(uid, routes, strategy, blocked_hub)
            if trip is None:
                unassigned.append({"id": uid, "name": self.riders[uid]["name"],
                                   "reason": self._unassigned_reason(uid, blocked_hub)})
            else:
                routes[trip["shuttleId"]] = trip

        trips = list(routes.values())
        return {"routes": trips, "unassigned": unassigned,
                "metrics": plan_metrics(trips, len(roster) - len(unassigned), len(unassigned))}

    # Generate distinct candidate fleet plans across multiple optimization trade-offs.
    def alternatives(self):
        plans = []

        # Append a generated plan only if its routes differ from previously kept options.
        def add(strategy, label, blocked=None):
            plan = self._build(strategy, blocked)
            if any(p["routes"] == plan["routes"] for p in plans):
                return
            if plan["routes"] or not plans:
                plans.append({**plan, "label": label})

        add("compact", "Consolidated service")
        add("direct", "Shorter rider trips")
        add("walk", "Closer pickups")
        if len(plans) == 1 and len(self.vehicles) > 1:
            add("parallel", "Distributed service")
        if len(plans) == 1 and plans[0]["routes"]:
            # Explore a different hub layout if the three priorities converge.
            for hub in sorted({s["hubId"] for t in plans[0]["routes"] for s in t["stops"]}):
                if len(plans) > 1:
                    break
                add("compact", f'Alternative to {self.hubs[hub]["name"]}', hub)
        return plans
