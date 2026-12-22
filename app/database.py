"""Database settings and schema setup."""

import os
from pathlib import Path

import psycopg

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "db" / "schema.sql"
SCHEMA_LOCK_ID = 190808  # arbitrary; stops the API and the ingest job creating tables at the same moment


def database_url() -> str:
    """Return the PostgreSQL connection string from the environment."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set, e.g. postgresql://user:password@localhost:5432/quakes")
    return url


def init_schema(conn: psycopg.Connection) -> None:
    """Create the table and indexes if they do not exist yet."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK_ID,))
        conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
