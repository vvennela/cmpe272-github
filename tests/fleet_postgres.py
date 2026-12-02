"""Isolated real-schema PostgreSQL fixture for integration and browser tests."""

from contextlib import contextmanager
import os
from pathlib import Path
import unittest
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


@contextmanager
def fleet_database():
    """Yield an isolated SQLAlchemy URL; the supplied database's other schemas are untouched."""
    dsn = os.environ.get("FLEET_TEST_DATABASE_URL")
    if not dsn:
        raise unittest.SkipTest("Set FLEET_TEST_DATABASE_URL to run PostgreSQL integration tests")
    url = make_url(dsn)
    if url.get_backend_name() != "postgresql":
        raise ValueError("FLEET_TEST_DATABASE_URL must use PostgreSQL")
    schema = "fleet_test_" + uuid4().hex
    admin = create_engine(url)
    scoped_url = url.update_query_dict({"options": f"-csearch_path={schema}"})
    scoped_engine = create_engine(scoped_url)
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        try:
            schema_sql = Path(__file__).resolve().parents[1] / "database" / "schema.sql"
            with scoped_engine.begin() as connection:
                connection.exec_driver_sql(schema_sql.read_text())
                connection.exec_driver_sql((schema_sql.parent / "migrations/009_shuttle_utilization.sql").read_text())
            yield scoped_url.render_as_string(hide_password=False)
        finally:
            scoped_engine.dispose()
            with admin.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
    finally:
        admin.dispose()
