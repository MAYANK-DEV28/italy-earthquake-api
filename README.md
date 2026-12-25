# Italy Earthquake API

[![CI](https://github.com/MAYANK-DEV28/italy-earthquake-api/actions/workflows/ci.yml/badge.svg)](https://github.com/MAYANK-DEV28/italy-earthquake-api/actions/workflows/ci.yml)

A REST API for earthquakes of magnitude 2.0+ in **Sicily, Calabria and the nearby seas since 2005**. A pipeline downloads the official catalog from **INGV** (Istituto Nazionale di Geofisica e Vulcanologia), stores it in **PostgreSQL**, and **FastAPI** serves it with filters, distance search and statistics.

It is the engineering companion to my [Italy Earthquake Analysis](https://github.com/MAYANK-DEV28/italy-earthquake-analysis) notebook.

```mermaid
flowchart LR
    A[INGV web service] -->|download, retry| B[Ingest job]
    B -->|clean, upsert| C[(PostgreSQL)]
    C --> D[FastAPI]
    D -->|JSON| E[Client or browser]
```

## Quick start

You only need [Docker](https://docs.docker.com/get-docker/).

```bash
git clone https://github.com/MAYANK-DEV28/italy-earthquake-api.git
cd italy-earthquake-api
docker compose up --build -d --wait api   # start the database and the API
docker compose run --rm ingest            # download the earthquakes from INGV
```

Then open **http://localhost:8000/docs** for interactive documentation. Run the ingest command again at any time to add new earthquakes.

## Endpoints

| Endpoint | Returns |
|---|---|
| `GET /earthquakes` | Earthquakes filtered by date, magnitude, depth and region (`etna`, `messina-strait`, `aeolian-islands`), with sorting and pagination |
| `GET /earthquakes/{event_id}` | One earthquake |
| `GET /earthquakes/nearby` | Earthquakes within a radius of a point, strongest first |
| `GET /stats/summary` | Totals, largest magnitude, deepest event |
| `GET /stats/monthly?year=2012` | Count and largest magnitude per month |
| `GET /stats/by-region` | Etna, Messina Strait and Aeolian Islands compared, for any period |
| `GET /stats/gutenberg-richter` | Gutenberg–Richter *b*-value for any period |
| `GET /health` | Whether the API can reach the database |

**Example:** the strongest earthquake within 25 km of Messina

```bash
curl "http://localhost:8000/earthquakes/nearby?lat=38.19&lon=15.55&radius_km=25&limit=1"
```

```json
[{"event_id": 1242871, "occurred_at": "2012-08-28T23:12:15.470000Z", "lat": 38.2052, "lon": 15.7282,
  "depth_km": 48.9, "mag": 4.5, "mag_type": "Mw", "location": "1 km SW San Roberto (RC)", "distance_km": 15.66}]
```

(`distance_km` is shortened here.)

**Example:** three areas compared, `GET /stats/by-region?end=2024-12-31`

| Region | Circle | Earthquakes | Largest | Median depth | Deeper than 70 km |
|---|---|---|---|---|---|
| Etna | 25 km | 2,523 | 4.9 | 12.3 km | 1 |
| Aeolian Islands | 35 km | 1,184 | 4.7 | 117.2 km | 675 |
| Messina Strait | 25 km | 419 | 4.5 | 65.4 km | 191 |

Etna is busy but shallow. More than half of the Aeolian earthquakes are deeper than 70 km. The circles have different sizes, so compare the counts with care.

## Design decisions

- **Safe to re-run.** The INGV event id is the primary key and the ingest uses `INSERT ... ON CONFLICT DO UPDATE`, so repeating it never creates duplicates.
- **Incremental.** After the first run, only recent events are downloaded. Each run re-reads the last 30 days because INGV revises magnitudes and locations after publishing them.
- **Handles failures.** Temporary network or server errors are retried with increasing waits. Each period is saved in its own transaction.
- **Plain SQL.** Queries are written by hand. All user input is passed as parameters, never pasted into the SQL text.
- **Fast distance search.** A latitude/longitude box narrows the search first, then the exact haversine distance is calculated for the remaining rows.

## Does it give the right answers?

For 2005–2024 the API returns the same numbers as the separate pandas analysis:

| | API (SQL) | Notebook (pandas) |
|---|---|---|
| Earthquakes | 15,232 | 15,232 |
| Events used for the *b*-value | 10,662 | 10,662 |
| Etna / Aeolian Islands / Messina Strait | 2,523 / 1,184 / 419 | 2,523 / 1,184 / 419 |
| *b*-value | 0.989 ± 0.010 | 0.99 ± 0.01 |

## Tests

The tests run against a real PostgreSQL. **Use a throwaway database: its earthquakes table is emptied.**

```bash
docker run --rm -d --name quakes-test -e POSTGRES_PASSWORD=test -p 5433:5432 postgres:16-alpine
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql://postgres:test@localhost:5433/postgres pytest
docker stop quakes-test
```

GitHub Actions runs the tests on every push, then builds the Docker image, starts the whole stack and queries it.

## Project structure

```text
app/main.py        API endpoints and SQL queries
app/ingest.py      download, clean and store the INGV data
app/database.py    connection settings and schema setup
app/schemas.py     response models
db/schema.sql      table, constraints and indexes
tests/             tests for the ingest and the API
```

## Limitations

- Events that INGV deletes after publication stay in the database. Revisions older than 30 days are only picked up with `ingest --since YYYY-MM-DD`.
- Different magnitude scales (ML, Md, Mw) are treated as one.
- There is no authentication or rate limiting. Add both before exposing the API to the internet.
- It describes past earthquakes. It is not a warning or prediction system.

## Credits

Earthquake data: INGV, Istituto Nazionale di Geofisica e Vulcanologia (CC BY 4.0). Code: MIT License.
