"""Load earthquakes from INGV into PostgreSQL.

    python -m app.ingest                      # first run: everything since 2005; later runs: only recent events
    python -m app.ingest --since 2024-01-01   # re-load from a given date
    python -m app.ingest --file events.txt    # load a saved INGV text file (no internet needed)
"""

import argparse
import csv
import io
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

import httpx
import psycopg

from app.database import database_url, init_schema

INGV_URL = "https://webservices.ingv.it/fdsnws/event/1/query"
REGION = {"minlat": 36.0, "maxlat": 40.1, "minlon": 12.0, "maxlon": 17.2}  # Sicily, Calabria, nearby seas
MIN_MAGNITUDE = 2.0
FIRST_DAY = datetime(2005, 1, 1, tzinfo=timezone.utc)
OVERLAP = timedelta(days=30)  # INGV revises recent events, so each run re-reads the last month
CHUNK = timedelta(days=365)   # small enough to stay under the service's 10,000-event limit
MAX_ATTEMPTS = 4

UPSERT = """
INSERT INTO earthquakes (event_id, occurred_at, lat, lon, depth_km, mag, mag_type, location)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (event_id) DO UPDATE SET
    occurred_at = EXCLUDED.occurred_at, lat = EXCLUDED.lat, lon = EXCLUDED.lon,
    depth_km = EXCLUDED.depth_km, mag = EXCLUDED.mag,
    mag_type = EXCLUDED.mag_type, location = EXCLUDED.location
"""


def parse_events(text: str) -> List[Tuple]:
    """Turn INGV's pipe-separated text into database rows, keeping only real earthquakes."""
    rows = []
    for r in csv.DictReader(io.StringIO(text), delimiter="|", quoting=csv.QUOTE_NONE):
        if r["EventType"] != "earthquake":  # skip quarry blasts, explosions, eruptions
            continue
        if not all(r[c] for c in ("Latitude", "Longitude", "Depth/Km", "Magnitude")):
            continue
        rows.append((
            int(r["#EventID"]),
            datetime.fromisoformat(r["Time"]).replace(tzinfo=timezone.utc),
            float(r["Latitude"]), float(r["Longitude"]), float(r["Depth/Km"]), float(r["Magnitude"]),
            r["MagType"] or None, r["EventLocationName"] or None,
        ))
    return rows


def date_chunks(start: datetime, end: datetime) -> Iterator[Tuple[datetime, datetime]]:
    """Split a long period into smaller ones that INGV can answer in a single request."""
    while start < end:
        stop = min(start + CHUNK, end)
        yield start, stop
        start = stop


def fetch(client: httpx.Client, start: datetime, end: datetime) -> str:
    """Download one period, retrying with increasing waits if the service or network fails."""
    params = {
        **REGION, "minmag": MIN_MAGNITUDE, "format": "text",
        "starttime": start.strftime("%Y-%m-%dT%H:%M:%S"), "endtime": end.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = client.get(INGV_URL, params=params)
            if response.status_code == 204:  # valid request, no events
                return ""
            response.raise_for_status()
            return response.text
        except httpx.HTTPError as error:
            bad_request = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500 \
                and error.response.status_code != 429
            if bad_request or attempt == MAX_ATTEMPTS:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def save(conn: psycopg.Connection, rows: List[Tuple]) -> int:
    """Insert or update rows in one transaction and return how many were written."""
    if rows:
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany(UPSERT, rows)
    return len(rows)


def start_date(conn: psycopg.Connection) -> datetime:
    """Continue from the newest stored event (minus an overlap), or start from 2005."""
    newest = conn.execute("SELECT MAX(occurred_at) FROM earthquakes").fetchone()[0]
    return max(FIRST_DAY, newest - OVERLAP) if newest else FIRST_DAY


def run(since: Optional[datetime] = None, file: Optional[Path] = None) -> int:
    """Run the ingest and return the number of rows written."""
    with psycopg.connect(database_url(), autocommit=True) as conn:
        init_schema(conn)
        if file:
            total = save(conn, parse_events(file.read_text(encoding="utf-8")))
        else:
            total = 0
            with httpx.Client(timeout=120) as client:
                for start, end in date_chunks(since or start_date(conn), datetime.now(timezone.utc)):
                    written = save(conn, parse_events(fetch(client, start, end)))
                    total += written
                    print(f"{start:%Y-%m-%d} to {end:%Y-%m-%d}: {written} earthquakes", flush=True)
    print(f"Done: {total} rows inserted or updated")
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="Load INGV earthquakes into PostgreSQL")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--since", type=lambda s: datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc),
                        help="re-load from this date (YYYY-MM-DD)")
    source.add_argument("--file", type=Path, help="load a saved INGV text file instead of downloading")
    args = parser.parse_args()
    run(args.since, args.file)


if __name__ == "__main__":
    main()
