from datetime import datetime, timezone
from zoneinfo import ZoneInfo


PACIFIC = ZoneInfo("America/Los_Angeles")
MIN_TRANSFER_BUFFER_MINUTES = 4
MAX_WAIT_MINUTES = 60


def service_instant(service_date, local_clock):
    """Do transfer arithmetic on UTC instants, including on daylight-saving changeovers."""
    return datetime.combine(service_date, local_clock, PACIFIC).astimezone(timezone.utc)


def validate_transfer(arrival_time, next_departure_time, *, buffer_minutes=MIN_TRANSFER_BUFFER_MINUTES):
    """A connection needs enough time to board, with a wait of at most one hour."""
    if isinstance(arrival_time, datetime):
        seconds = (next_departure_time - arrival_time).total_seconds()
    else:
        # Accept same-day local timetable clocks for existing callers.
        day = datetime.today().date()
        seconds = (datetime.combine(day, next_departure_time) - datetime.combine(day, arrival_time)).total_seconds()
    if not buffer_minutes * 60 <= seconds <= MAX_WAIT_MINUTES * 60:
        return False, None
    return True, int(seconds // 60)


# Check whether an itinerary satisfies an optional arrive_by or depart_at cutoff.
def matches_time_constraint(itinerary_dep, itinerary_arr, *, target_time, time_mode):
    if target_time is None:
        return True
    if time_mode == "arrive_by":
        return itinerary_arr <= target_time
    return itinerary_dep >= target_time
