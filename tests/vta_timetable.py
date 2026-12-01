"""Independent service-day timetable reference for the live rider acceptance checks."""
import csv
from datetime import datetime, time, timedelta
from io import BytesIO, TextIOWrapper
from urllib.request import urlopen
from zipfile import ZipFile

from backend.services.commute_planner.transfer_validator import PACIFIC


# VTA route 60, from Winchester Station to Winchester & Williams.
ORIGIN_ID = "5397"
HUB_ID = "2095"


def _rows(feed, table):
    with feed.open(table + ".txt") as file, TextIOWrapper(file, encoding="utf-8-sig") as text:
        yield from csv.DictReader(text)


def tomorrow_morning_bus():
    day = datetime.now(PACIFIC).date() + timedelta(days=1)
    date_string = day.strftime("%Y%m%d")
    with urlopen("https://gtfs.vta.org/gtfs_vta.zip", timeout=20) as response:
        archive = BytesIO(response.read())
    with ZipFile(archive) as feed:
        services = {
            row["service_id"] for row in _rows(feed, "calendar")
            if row["start_date"] <= date_string <= row["end_date"]
            and row[day.strftime("%A").lower()] == "1"
        }
        for row in _rows(feed, "calendar_dates"):
            if row["date"] == date_string:
                if row["exception_type"] == "1":
                    services.add(row["service_id"])
                else:
                    services.discard(row["service_id"])
        trips = {row["trip_id"]: {} for row in _rows(feed, "trips")
                 if row["route_id"] == "60" and row["service_id"] in services and row["direction_id"] == "0"}
        for row in _rows(feed, "stop_times"):
            if row["trip_id"] in trips and row["stop_id"] in (ORIGIN_ID, HUB_ID):
                trips[row["trip_id"]][row["stop_id"]] = row
        options = [
            (trip[ORIGIN_ID]["departure_time"], trip[HUB_ID]["arrival_time"])
            for trip in trips.values()
            if ORIGIN_ID in trip and HUB_ID in trip and "07:00:00" <= trip[ORIGIN_ID]["departure_time"] < "12:00:00"
        ]
        if not options:
            raise AssertionError(f"VTA has no matching morning Route 60 trip on {day}.")
        departure, arrival = min(options)
        stops = {row["stop_id"]: row for row in _rows(feed, "stops") if row["stop_id"] in (ORIGIN_ID, HUB_ID)}
    return (stops[ORIGIN_ID], stops[HUB_ID], datetime.combine(day, time.fromisoformat(departure), PACIFIC),
            datetime.combine(day, time.fromisoformat(arrival), PACIFIC))
