from math import asin, cos, radians, sin, sqrt


def distance_km(origin, target):
    """Return great-circle distance in kilometers between two {lat, lng} dicts."""
    lat1, lat2 = radians(float(origin["lat"])), radians(float(target["lat"]))
    half_lng = radians(float(target["lng"]) - float(origin["lng"])) / 2
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin(half_lng) ** 2
    return 12742 * asin(sqrt(min(1, h)))


def is_preferred_pickup(name, distance):
    """Sunnyvale Transit Center serves homes within a one-mile radius."""
    return name.strip().casefold() == "sunnyvale transit center" and distance <= 1.609344


def pickup_rank(name, distance):
    return (not is_preferred_pickup(name, distance), distance)


def parse_lat_lng(lat_raw, lng_raw, *, required=True):
    """Validate latitude and longitude inputs and return floats or (None, None)."""
    lat_empty = lat_raw is None or (isinstance(lat_raw, str) and not lat_raw.strip())
    lng_empty = lng_raw is None or (isinstance(lng_raw, str) and not lng_raw.strip())
    if lat_empty and lng_empty:
        if required:
            raise ValueError("Latitude and longitude are required.")
        return None, None
    if lat_empty or lng_empty:
        raise ValueError("Provide both latitude and longitude.")
    if isinstance(lat_raw, bool) or isinstance(lng_raw, bool):
        raise ValueError("Coordinates must be valid numbers.")
    try:
        lat = float(lat_raw)
        lng = float(lng_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("Coordinates must be valid numbers.") from exc
    if not (-90 <= lat <= 90):
        raise ValueError("Latitude must be between -90 and 90.")
    if not (-180 <= lng <= 180):
        raise ValueError("Longitude must be between -180 and 180.")
    return round(lat, 7), round(lng, 7)
