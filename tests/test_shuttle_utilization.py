from datetime import date, time, timedelta
from types import SimpleNamespace
import unittest

from sqlalchemy import text

from backend.app import create_app
from backend.database import db
from backend.services.admin_service import fleet_analytics
from backend.services.utilization import export_rows, history, schedule_profile
from fleet_postgres import fleet_database


class UtilizationHistoryTest(unittest.TestCase):
    def setUp(self):
        url = self.enterContext(fleet_database())
        self.app = create_app({"SQLALCHEMY_DATABASE_URI": url, "SECRET_KEY": "history-test", "TESTING": True})
        self.enterContext(self.app.app_context())
        self.addCleanup(db.engine.dispose)

    def test_changes_record_without_opening_dashboard_and_survive_route_deletion(self):
        db.session.execute(text("""
            INSERT INTO pickup_locations(name,type,address,latitude,longitude) VALUES ('West','BUS_STOP','West',37,-122);
            INSERT INTO shuttles(name,capacity,latitude,longitude) VALUES ('Green',10,37,-122), ('Blue',5,37,-122);
            INSERT INTO shuttle_routes(shuttle_id,pickup_location_id,arrival_time,departure_time,route_type)
              VALUES (1,1,'08:00','07:00','SHUTTLE'),(2,1,'09:00','08:00','SHUTTLE');
            INSERT INTO users(name,address,password_hash,role) VALUES ('Rider','West','unused','EMPLOYEE');
            INSERT INTO employees(user_id,shuttle_route_id) VALUES (1,1);
        """))
        db.session.commit()
        def today_counts():
            return [tuple(row) for row in db.session.execute(text(
                "SELECT capacity, assigned FROM shuttle_utilization ORDER BY shuttle_id"))]
        self.assertEqual(today_counts(), [(10, 1), (5, 0)])
        db.session.execute(text("UPDATE employees SET shuttle_route_id=2"))
        db.session.execute(text("UPDATE shuttle_routes SET seat_limit=3 WHERE id=2"))
        db.session.commit()
        self.assertEqual(today_counts(), [(10, 0), (3, 1)])
        db.session.execute(text("UPDATE pickup_locations SET is_active=false"))
        self.assertEqual(today_counts(), [(0, 0), (0, 0)])
        self.assertEqual(fleet_analytics()["routes"], [])
        db.session.rollback()
        self.assertEqual(today_counts(), [(10, 0), (3, 1)])
        db.session.execute(text("DELETE FROM shuttle_routes WHERE id=1"))
        db.session.commit()
        self.assertEqual(today_counts(), [(0, 0), (3, 1)])

    def test_seats_count_per_trip_and_follow_vehicle_reassignment(self):
        db.session.execute(text("""
            INSERT INTO pickup_locations(name,type,address,latitude,longitude)
              VALUES ('North','BUS_STOP','North',37,-122);
            INSERT INTO shuttles(name,capacity,latitude,longitude)
              VALUES ('Green',10,37,-122), ('Blue',5,37,-122);
            INSERT INTO shuttle_routes(shuttle_id,pickup_location_id,arrival_time,departure_time,route_type,seat_limit)
              VALUES (1,1,'08:00','07:00','SHUTTLE',NULL),(1,1,'11:00','10:00','SHUTTLE',8);
            INSERT INTO users(name,address,password_hash,role) VALUES ('Rider','North','unused','EMPLOYEE');
            INSERT INTO employees(user_id,shuttle_route_id) VALUES (1,2);
        """))
        self.assertEqual(history(7)["shuttles"][0]["capacity"], 18)
        db.session.execute(text("UPDATE shuttle_routes SET shuttle_id=2 WHERE id=2"))
        db.session.execute(text("UPDATE shuttles SET capacity=4, name='Bay Shuttle' WHERE id=2"))
        by_id = {row["id"]: row for row in history(7)["shuttles"]}
        self.assertEqual((by_id[1]["capacity"], by_id[1]["assigned"]), (10, 0))
        self.assertEqual((by_id[2]["name"], by_id[2]["capacity"], by_id[2]["assigned"]), ("Bay Shuttle", 4, 1))
        db.session.execute(text("UPDATE shuttles SET is_active=false WHERE id=1"))
        db.session.execute(text("UPDATE shuttle_routes SET is_active=false WHERE id=2"))
        self.assertEqual(fleet_analytics()["routes"], [])
        self.assertEqual(history(7)["shuttles"], [])

    def test_daily_trends_keep_last_known_schedule_and_exclude_days_before_tracking(self):
        start = date(2026, 11, 20)
        db.session.execute(text("""
            INSERT INTO shuttle_utilization(shuttle_id,service_date,shuttle_name,capacity,assigned)
            VALUES (1,:start,'Green',10,2),(2,:start,'Blue',4,4),(1,:change,'Green',10,8),
                   (2,:end,'Blue',0,0)
        """), {"start": start, "change": start + timedelta(days=2), "end": start + timedelta(days=3)})
        db.session.commit()
        end = start + timedelta(days=3)
        fleet = history(30, today=end)
        self.assertEqual(fleet["since"], start.isoformat())
        self.assertEqual([(d["capacity"], d["assigned"]) for d in fleet["trend"]], [(14,6),(14,6),(14,12),(10,8)])
        blue = history(2, shuttle_id=2, today=end)
        self.assertEqual([(d["capacity"], d["assigned"]) for d in blue["trend"]], [(4,4),(0,0)])
        green = next(s for s in fleet["shuttles"] if s["id"] == 1)
        self.assertEqual((green["days"], green["capacity"], green["assigned"]), (4,40,20))
        self.assertEqual(export_rows(2, shuttle_id=2, today=end),
                         [((end - timedelta(days=1)).isoformat(), 2, "Blue", 4, 4, 0)])
        self.assertEqual(export_rows(2, shuttle_id=99, today=end), [])
        exported = export_rows(30, today=end)
        for day in fleet["trend"]:
            seats = [row for row in exported if row[0] == day["date"]]
            self.assertEqual(sum(row[3] for row in seats), day["capacity"])
            self.assertEqual(sum(row[4] for row in seats), day["assigned"])
        self.assertEqual(self.app.test_client().get('/api/admin/analytics/utilization').status_code, 401)


class ScheduleProfileTest(unittest.TestCase):
    def test_midnight_and_overlapping_runs_count_physical_shuttles_once(self):
        def trip(shuttle, start, end):
            return SimpleNamespace(shuttle_id=shuttle, departure_time=time(start), arrival_time=time(end))

        routes = [trip(1, 23, 2), trip(1, 1, 3), trip(2, 1, 2), trip(1, 3, 4)]
        result = schedule_profile(routes, "2026-12-01")
        self.assertEqual(result["peak"], 2)
        self.assertEqual([(p["minute"], p["shuttles"]) for p in result["points"]],
                         [(0, 1), (60, 2), (120, 1), (240, 0), (1380, 1), (1440, 0)])
        self.assertEqual(schedule_profile(routes, result["date"], 1)["peak"], 1)
        self.assertEqual(schedule_profile(routes, result["date"], 3)["points"], [])
