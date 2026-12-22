"""Tests use a real PostgreSQL. TEST_DATABASE_URL must point to a throwaway database: its table is emptied."""

import os
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

SAMPLE = Path(__file__).parent / "fixtures" / "ingv_sample.txt"


@pytest.fixture
def db(monkeypatch):
    """An empty test database."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("Set TEST_DATABASE_URL to a throwaway PostgreSQL database (see README)")
    monkeypatch.setenv("DATABASE_URL", url)
    from app.database import init_schema
    with psycopg.connect(url, autocommit=True) as conn:
        init_schema(conn)
        conn.execute("TRUNCATE earthquakes")
        yield conn


@pytest.fixture
def client(db):
    """An API client on top of the four earthquakes in the sample file."""
    from app import ingest, main
    ingest.run(file=SAMPLE)
    with TestClient(main.app) as test_client:
        yield test_client
