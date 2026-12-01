"""Deterministic morning fleet plans using the commute planner's distance-based estimates."""
from functools import cache
from itertools import pairwise

from backend.services.geo import distance_km
from backend.services.integrations.transit_adapter import estimate_segment


def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def latest_slot(duration, deadline, earliest, busy):
    """Fit a contiguous trip before the deadline around existing daily services."""
    finish = deadline
    for start, end in reversed(busy):
        if start < finish and finish - duration < end:
            finish = start
    return finish if finish - duration >= earliest else None


class FleetOptimizer:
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
            ranked = sorted(self.hubs, key=lambda h: (distance_km(home, self.hubs[h]["position"]), h))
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

    def _drive(self, a, b):
        start = self.hubs[a]["position"]
        end = (self.destination if b is None else self.hubs[b])["position"]
        return estimate_segment("DRIVE", start, end, "", "").duration_minutes

    def _occupied(self, vehicle_id, first_hub):
        """Reserve time to reposition around other services with known endpoints."""
        vehicle = next(v for v in self.vehicles if v["id"] == vehicle_id)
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

    def _build(self, strategy, blocked_hub=None):
        routes = {}
        unassigned = []
        # Allocate riders with the fewest feasible hubs and earliest deadlines first.
        roster = sorted(self.riders, key=lambda u: (len(self.walks[u]), self.riders[u]["deadline"], u))
        for uid in roster:
            best = None
            best_score = None
            for vehicle in self.vehicles:
                old = routes.get(vehicle["id"], {})
                stops = old.get("stops", [])
                assigned = {s["hubId"]: s["riderIds"] for s in stops}
                aboard = [u for ids in assigned.values() for u in ids]
                if len(aboard) >= vehicle["limit"]:
                    continue
                deadline = min(self.riders[u]["deadline"] for u in [*aboard, uid])
                order = list(assigned)
                for h in self.walks[uid]:
                    if h == blocked_hub:
                        continue
                    boarding = {**assigned, h: [*assigned.get(h, []), uid]}
                    orders = [order] if h in assigned else (
                        order[:i] + [h] + order[i:] for i in range(len(order) + 1)
                    )
                    for path in orders:
                        candidate = self._schedule(vehicle, path, boarding, deadline)
                        if candidate is None:
                            continue
                        driving = candidate["driveMinutes"] - old.get("driveMinutes", 0)
                        passenger = (candidate["rideMinutes"] - old.get("rideMinutes", 0)
                                     + self.walks[uid][h])
                        if strategy == "compact":
                            score = (not old, driving, passenger, -vehicle["limit"])
                        elif strategy == "direct":
                            score = (passenger, driving, not old)
                        elif strategy == "parallel":
                            score = (bool(old), passenger, driving)
                        else:
                            score = (self.walks[uid][h], passenger, driving)
                        if best_score is None or score < best_score:
                            best, best_score = candidate, score
            if best is not None:
                routes[best["shuttleId"]] = best
                continue
            reason = "No available seat or route within the selected time window."
            if self.riders[uid]["position"] is None:
                reason = "Missing home coordinates."
            elif not self.walks[uid]:
                reason = "No pickup hub within the walking limit."
            elif blocked_hub in self.walks[uid] and len(self.walks[uid]) == 1:
                reason = "This option omits the rider's only walkable hub."
            unassigned.append({"id": uid, "name": self.riders[uid]["name"], "reason": reason})
        trips = list(routes.values())
        served = len(roster) - len(unassigned)
        return {"routes": trips, "unassigned": unassigned, "metrics": {
            "served": served, "unassigned": len(unassigned), "vehicles": len(trips),
            "avgWalkMinutes": round(sum(t["walkMinutes"] for t in trips) / served, 1) if served else 0,
            "avgRideMinutes": round(sum(t["rideMinutes"] for t in trips) / served, 1) if served else 0,
            "avgCommuteMinutes": round(sum(t["walkMinutes"] + t["rideMinutes"] for t in trips) / served, 1) if served else 0,
            "driveMinutes": sum(t["driveMinutes"] for t in trips),
        }}

    def alternatives(self):
        plans = []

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
