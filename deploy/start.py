"""Initialize a new deployment database and serve Flask."""
import os
from pathlib import Path

import psycopg2

if not os.environ.get("SESSION_SECRET"):
    raise SystemExit("Set SESSION_SECRET before starting the service")
with psycopg2.connect(os.environ["DATABASE_URL"]) as connection:
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(2720601)")
        cur.execute("SELECT to_regclass('public.users')")
        if cur.fetchone()[0] is None:
            cur.execute(Path("database/schema.sql").read_text())
        # Existing databases must have every migration in database/migrations applied;
        # probe the newest schema objects so a missing migration fails at startup.
        cur.execute("SELECT plan_id FROM fleet_publications LIMIT 0")  # 004
        cur.execute("SELECT seat_limit FROM shuttle_routes LIMIT 0")  # 005
        cur.execute("SELECT tracking_route_id, last_stop_order FROM shuttles LIMIT 0")  # 006
        cur.execute("SELECT office_location_id FROM employees LIMIT 0")  # 008
        cur.execute("SELECT to_regclass('public.shuttle_utilization')")
        if cur.fetchone()[0] is None:
            cur.execute(Path("database/migrations/009_shuttle_utilization.sql").read_text())
connection.close()
# Choose the PostgreSQL driver installed by the application for SQLAlchemy.
scheme, separator, address = os.environ["DATABASE_URL"].partition("://")
if scheme in {"postgres", "postgresql"}:
    os.environ["DATABASE_URL"] = "postgresql+psycopg2" + separator + address
os.execlp("gunicorn", "gunicorn", "--bind", "0.0.0.0:" + os.getenv("PORT", "8080"),
          "--workers", "1", "--threads", "4", "backend.app:app")
