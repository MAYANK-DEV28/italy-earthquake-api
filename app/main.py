"""Italy Earthquake API: query INGV earthquakes in Sicily and Calabria."""

import math
from contextlib import asynccontextmanager
from datetime import date
from typing import Iterator, List, Literal, Optional

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.database import database_url, init_schema
from app.schemas import (Earthquake, EarthquakePage, GutenbergRichter, MonthlyCount, NearbyEarthquake, RegionStats,
                         Summary)

COLUMNS = "event_id, occurred_at, lat, lon, depth_km, mag, mag_type, location"
# Only these fixed strings can reach ORDER BY; user input never becomes part of the SQL text.
SORTS = {
    "newest": "occurred_at DESC, event_id DESC",
    "oldest": "occurred_at ASC, event_id ASC",
    "strongest": "mag DESC, event_id DESC",
    "deepest": "depth_km DESC, event_id DESC",
}
MIN_EVENTS_FOR_B_VALUE = 50
# The same circles as in the Italy Earthquake Analysis notebook: (name, latitude, longitude, radius in km).
REGIONS = [
    ("Etna", 37.75, 14.99, 25),
    ("Messina Strait", 38.20, 15.60, 25),
    ("Aeolian Islands", 38.55, 14.95, 35),
]
REGION_CIRCLES = {name.lower().replace(" ", "-"): circle for name, *circle in REGIONS}


def distance_sql(lat: str, lon: str) -> str:
    """SQL for the great-circle (haversine) distance in km from an earthquake to a point.

    The arguments are fixed SQL expressions from this file, such as a parameter placeholder, never user input.
    """
    return (f"2 * 6371 * ASIN(SQRT(LEAST(1, POWER(SIN(RADIANS(lat - {lat}) / 2), 2) "
            f"+ COS(RADIANS({lat})) * COS(RADIANS(lat)) * POWER(SIN(RADIANS(lon - {lon}) / 2), 2))))")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Open the connection pool at startup and close it at shutdown."""
    with ConnectionPool(database_url(), min_size=1, max_size=10,
                        kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"}) as pool:
        with pool.connection() as conn:
            init_schema(conn)
        app.state.pool = pool
        yield


app = FastAPI(
    title="Italy Earthquake API",
    description="Earthquakes of magnitude 2.0+ in Sicily, Calabria and nearby seas since 2005. Data: INGV (CC BY 4.0).",
    version="1.0.0",
    lifespan=lifespan,
)


def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    """Lend one pooled connection to a request."""
    with request.app.state.pool.connection() as conn:
        yield conn


@app.get("/health", tags=["service"])
def health(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    """Check that the API can reach the database."""
    conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/earthquakes", response_model=EarthquakePage, tags=["earthquakes"])
def list_earthquakes(
    start: Optional[date] = Query(None, description="First day, UTC (YYYY-MM-DD)"),
    end: Optional[date] = Query(None, description="Last day, UTC, included"),
    min_mag: Optional[float] = Query(None, ge=0, le=10),
    max_mag: Optional[float] = Query(None, ge=0, le=10),
    min_depth: Optional[float] = Query(None, ge=-10, le=1000, description="km"),
    max_depth: Optional[float] = Query(None, ge=-10, le=1000, description="km"),
    region: Optional[Literal["etna", "messina-strait", "aeolian-islands"]] = Query(
        None, description="Only one area, the same circles as /stats/by-region"),
    sort: Literal["newest", "oldest", "strongest", "deepest"] = "newest",
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=1_000_000),
    conn: psycopg.Connection = Depends(get_conn),
) -> dict:
    """List earthquakes with optional filters, sorting and pagination."""
    filters = {
        "occurred_at >= %(start)s::date": start,
        "occurred_at < %(end)s::date + 1": end,
        "mag >= %(min_mag)s": min_mag,
        "mag <= %(max_mag)s": max_mag,
        "depth_km >= %(min_depth)s": min_depth,
        "depth_km <= %(max_depth)s": max_depth,
        distance_sql("%(region_lat)s", "%(region_lon)s") + " <= %(region_radius)s": region,
    }
    where = " AND ".join(sql for sql, value in filters.items() if value is not None) or "TRUE"
    params = {"start": start, "end": end, "min_mag": min_mag, "max_mag": max_mag,
              "min_depth": min_depth, "max_depth": max_depth, "limit": limit, "offset": offset}
    if region:
        params["region_lat"], params["region_lon"], params["region_radius"] = REGION_CIRCLES[region]
    total = conn.execute(f"SELECT COUNT(*) AS n FROM earthquakes WHERE {where}", params).fetchone()["n"]
    items = conn.execute(
        f"SELECT {COLUMNS} FROM earthquakes WHERE {where} "
        f"ORDER BY {SORTS[sort]} LIMIT %(limit)s OFFSET %(offset)s", params).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@app.get("/earthquakes/nearby", response_model=List[NearbyEarthquake], tags=["earthquakes"])
def nearby_earthquakes(
    lat: float = Query(..., ge=35, le=42, examples=[38.19]),
    lon: float = Query(..., ge=11, le=19, examples=[15.55]),
    radius_km: float = Query(25, gt=0, le=300),
    min_mag: float = Query(2.0, ge=0, le=10),
    limit: int = Query(50, ge=1, le=500),
    conn: psycopg.Connection = Depends(get_conn),
) -> list:
    """Find earthquakes around a point, strongest first.

    A latitude/longitude box narrows the search using the index. The exact
    great-circle (haversine) distance is then calculated only for those rows.
    """
    dlat = radius_km / 111.0
    dlon = radius_km / (111.0 * math.cos(math.radians(lat + dlat)))
    return conn.execute(
        f"""
        SELECT * FROM (
            SELECT {COLUMNS},
                   {distance_sql("%(lat)s", "%(lon)s")} AS distance_km
            FROM earthquakes
            WHERE lat BETWEEN %(lat)s - %(dlat)s AND %(lat)s + %(dlat)s
              AND lon BETWEEN %(lon)s - %(dlon)s AND %(lon)s + %(dlon)s
              AND mag >= %(min_mag)s
        ) AS candidates
        WHERE distance_km <= %(radius)s
        ORDER BY mag DESC, distance_km, event_id
        LIMIT %(limit)s
        """,
        {"lat": lat, "lon": lon, "dlat": dlat, "dlon": dlon, "radius": radius_km, "min_mag": min_mag, "limit": limit},
    ).fetchall()


@app.get("/earthquakes/{event_id}", response_model=Earthquake, tags=["earthquakes"])
def get_earthquake(event_id: int = Path(..., ge=1, le=2**63 - 1),
                   conn: psycopg.Connection = Depends(get_conn)) -> dict:
    """Get one earthquake by its INGV event id."""
    row = conn.execute(f"SELECT {COLUMNS} FROM earthquakes WHERE event_id = %s", (event_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Earthquake not found")
    return row


@app.get("/stats/summary", response_model=Summary, tags=["statistics"])
def summary(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    """Headline numbers for the whole catalog."""
    return conn.execute(
        """
        SELECT COUNT(*) AS earthquakes, MIN(occurred_at) AS first_event, MAX(occurred_at) AS last_event,
               MAX(mag) AS max_mag, ROUND(AVG(mag)::numeric, 2) AS average_mag, MAX(depth_km) AS deepest_km,
               COUNT(*) FILTER (WHERE depth_km > 70) AS deeper_than_70km
        FROM earthquakes
        """).fetchone()


@app.get("/stats/monthly", response_model=List[MonthlyCount], tags=["statistics"])
def monthly(year: int = Query(..., ge=2005, le=2100),
            conn: psycopg.Connection = Depends(get_conn)) -> list:
    """Earthquakes per month for one year. Months without earthquakes are returned as 0."""
    return conn.execute(
        """
        SELECT m::date AS month, COUNT(e.event_id) AS earthquakes, MAX(e.mag) AS max_mag
        FROM generate_series(make_date(%(year)s, 1, 1)::timestamptz, make_date(%(year)s, 12, 1), '1 month') AS m
        LEFT JOIN earthquakes e ON e.occurred_at >= m AND e.occurred_at < m + INTERVAL '1 month'
        GROUP BY m ORDER BY m
        """, {"year": year}).fetchall()


@app.get("/stats/by-region", response_model=List[RegionStats], tags=["statistics"])
def by_region(
    start: Optional[date] = Query(None, description="First day, UTC (YYYY-MM-DD)"),
    end: Optional[date] = Query(None, description="Last day, UTC, included"),
    conn: psycopg.Connection = Depends(get_conn),
) -> list:
    """Compare Etna, the Messina Strait and the Aeolian Islands, busiest first.

    Each region is a circle around a center point. A region without earthquakes is returned with a count of 0.
    """
    names, lats, lons, radii = zip(*REGIONS)
    return conn.execute(
        f"""
        SELECT r.region, r.center_lat, r.center_lon, r.radius_km,
               COUNT(e.event_id) AS earthquakes, MAX(e.mag) AS max_mag,
               ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY e.depth_km))::numeric, 1) AS median_depth_km,
               COUNT(*) FILTER (WHERE e.depth_km > 70) AS deeper_than_70km
        FROM UNNEST(%(names)s::text[], %(lats)s::float8[], %(lons)s::float8[], %(radii)s::float8[])
             AS r(region, center_lat, center_lon, radius_km)
        LEFT JOIN earthquakes e
            ON {distance_sql("r.center_lat", "r.center_lon")} <= r.radius_km
           AND (%(start)s::date IS NULL OR e.occurred_at >= %(start)s::date)
           AND (%(end)s::date IS NULL OR e.occurred_at < %(end)s::date + 1)
        GROUP BY r.region, r.center_lat, r.center_lon, r.radius_km
        ORDER BY earthquakes DESC, r.region
        """,
        {"names": list(names), "lats": list(lats), "lons": list(lons), "radii": list(radii), "start": start, "end": end},
    ).fetchall()


@app.get("/stats/gutenberg-richter", response_model=GutenbergRichter, tags=["statistics"])
def gutenberg_richter(
    start: date = Query(date(2005, 1, 1)),
    end: Optional[date] = Query(None, description="Last day, UTC, included"),
    conn: psycopg.Connection = Depends(get_conn),
) -> dict:
    """Estimate the Gutenberg-Richter b-value (Aki-Utsu maximum likelihood) for a period.

    The completeness magnitude is the most common magnitude + 0.2 (maximum-curvature method).
    """
    row = conn.execute(
        """
        WITH period AS (
            SELECT mag FROM earthquakes
            WHERE occurred_at >= %(start)s::date AND (%(end)s::date IS NULL OR occurred_at < %(end)s::date + 1)
        ), completeness AS (
            SELECT ROUND(mag::numeric, 1) + 0.2 AS mc
            FROM period GROUP BY ROUND(mag::numeric, 1) ORDER BY COUNT(*) DESC, 1 LIMIT 1
        )
        SELECT mc, COUNT(*) AS n, AVG(mag) AS mean_mag
        FROM period, completeness WHERE mag::numeric >= mc GROUP BY mc
        """, {"start": start, "end": end}).fetchone()
    if row is None or row["n"] < MIN_EVENTS_FOR_B_VALUE:
        raise HTTPException(422, f"Not enough earthquakes in this period (need {MIN_EVENTS_FOR_B_VALUE})")
    mc, n = float(row["mc"]), row["n"]
    b = math.log10(math.e) / (row["mean_mag"] - (mc - 0.05))  # 0.05 = half of the 0.1 magnitude step
    return {"completeness_magnitude": mc, "b_value": round(b, 3),
            "standard_error": round(b / math.sqrt(n), 3), "events_used": n}
