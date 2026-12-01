from datetime import datetime, timedelta


MIN_TRANSFER_BUFFER_MINUTES = 4
MAX_WAIT_MINUTES = 60


def time_to_minutes(t):
    return t.hour * 60 + t.minute


def add_minutes(t, minutes):
    dt = datetime.combine(datetime.today(), t) + timedelta(minutes=minutes)
    return dt.time().replace(second=0, microsecond=0)


def subtract_minutes(t, minutes):
    dt = datetime.combine(datetime.today(), t) - timedelta(minutes=minutes)
    return dt.time().replace(second=0, microsecond=0)


def validate_transfer(arrival_time, next_departure_time, *, buffer_minutes=MIN_TRANSFER_BUFFER_MINUTES):
    """Check whether arrival + transfer buffer precedes next_departure within a reasonable wait."""
    arr_min = time_to_minutes(arrival_time)
    dep_min = time_to_minutes(next_departure_time)
    wait = dep_min - arr_min
    if wait < buffer_minutes:
        return False, None
    if wait > MAX_WAIT_MINUTES:
        return False, None
    return True, wait


def matches_time_constraint(itinerary_dep, itinerary_arr, *, target_time, time_mode):
    """Validate desired arrival or departure time constraint."""
    if target_time is None:
        return True
    dep_m = time_to_minutes(itinerary_dep)
    arr_m = time_to_minutes(itinerary_arr)
    target_m = time_to_minutes(target_time)
    if time_mode == "arrive_by":
        return arr_m <= target_m
    return dep_m >= target_m
