import math

import pytest


def ids(response):
    assert response.status_code == 200, response.text
    body = response.json()
    return [e["event_id"] for e in (body["items"] if isinstance(body, dict) else body)]


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("query, expected", [
    ("", [104, 103, 102, 101]),
    ("?sort=oldest", [101, 102, 103, 104]),
    ("?sort=strongest", [104, 103, 102, 101]),
    ("?sort=deepest", [104, 102, 101, 103]),
    ("?min_mag=3.1&max_mag=4.8", [103, 102]),
    ("?min_depth=70", [104, 102]),
    ("?max_depth=0", [103]),
    ("?start=2024-01-31&end=2024-01-31", [102]),  # the last day is included, the next midnight is not
    ("?end=2024-02-29", [102, 101]),
    ("?region=etna", [103]),
    ("?region=messina-strait", [102, 101]),
    ("?region=messina-strait&min_mag=3", [102]),  # combines with the other filters
    ("?region=aeolian-islands", []),
])
def test_filters_and_sorting(client, query, expected):
    assert ids(client.get(f"/earthquakes{query}")) == expected


def test_pagination_reports_the_full_total(client):
    response = client.get("/earthquakes?limit=2&offset=1")
    assert ids(response) == [103, 102]
    assert response.json()["total"] == 4


@pytest.mark.parametrize("path", [
    "/earthquakes?min_mag=abc", "/earthquakes?min_mag=nan", "/earthquakes?limit=0", "/earthquakes?limit=501",
    "/earthquakes?offset=-1", "/earthquakes?start=2024-13-01", "/earthquakes?sort=mag;DROP TABLE earthquakes",
    "/earthquakes/nearby?lat=38", "/earthquakes/nearby?lat=91&lon=15", "/earthquakes/99999999999999999999",
    "/stats/monthly", "/stats/gutenberg-richter", "/stats/by-region?start=yesterday",
    "/earthquakes?region=rome",
])
def test_invalid_requests_are_rejected(client, path):
    assert client.get(path).status_code == 422


def test_single_earthquake(client):
    body = client.get("/earthquakes/101").json()
    assert body["occurred_at"] == "2024-01-05T10:00:00.500000Z"
    assert client.get("/earthquakes/999").status_code == 404


def test_nearby_uses_the_real_distance(client):
    response = client.get("/earthquakes/nearby?lat=38.19&lon=15.55&radius_km=25")
    assert ids(response) == [102, 101]
    # 0.06 deg north and 0.05 deg east of Messina
    expected = math.hypot(0.06 * 111.19, 0.05 * 111.19 * math.cos(math.radians(38.22)))
    assert response.json()[0]["distance_km"] == pytest.approx(expected, abs=0.01)
    assert ids(client.get("/earthquakes/nearby?lat=38.19&lon=15.55&radius_km=7.9")) == [101]


def test_summary(client):
    body = client.get("/stats/summary").json()
    assert (body["earthquakes"], body["max_mag"], body["deeper_than_70km"]) == (4, 5.8, 2)


def test_summary_of_an_empty_database(client, db):
    db.execute("TRUNCATE earthquakes")
    body = client.get("/stats/summary").json()
    assert body["earthquakes"] == 0 and body["max_mag"] is None


def test_monthly_includes_empty_months(client):
    body = client.get("/stats/monthly?year=2024").json()
    assert [m["earthquakes"] for m in body] == [2, 0, 2] + [0] * 9
    assert body[0]["month"] == "2024-01-01" and body[1]["max_mag"] is None


def test_by_region(client):
    body = {r["region"]: r for r in client.get("/stats/by-region").json()}
    assert {name: r["earthquakes"] for name, r in body.items()} == {
        "Messina Strait": 2, "Etna": 1, "Aeolian Islands": 0}  # event 104 is outside every circle
    messina = body["Messina Strait"]
    assert (messina["max_mag"], messina["median_depth_km"], messina["deeper_than_70km"]) == (3.1, 45.0, 1)
    assert body["Aeolian Islands"]["max_mag"] is None and body["Aeolian Islands"]["deeper_than_70km"] == 0


def test_by_region_puts_the_busiest_first_and_filters_dates(client):
    assert [r["region"] for r in client.get("/stats/by-region").json()] == ["Messina Strait", "Etna", "Aeolian Islands"]
    body = client.get("/stats/by-region?start=2024-01-31&end=2024-01-31").json()
    assert [r["earthquakes"] for r in body] == [1, 0, 0]  # the last day is included


def test_region_filter_agrees_with_region_statistics(client):
    for row in client.get("/stats/by-region").json():
        slug = row["region"].lower().replace(" ", "-")
        assert client.get(f"/earthquakes?region={slug}").json()["total"] == row["earthquakes"]


def test_b_value_recovers_a_known_answer(client, db):
    # Build a catalog with exactly 10x fewer earthquakes per magnitude step, so b must be close to 1.
    db.execute("TRUNCATE earthquakes")
    mags = [round(2 + i / 10, 1) for i in range(31) for _ in range(round(2000 * 10 ** (-i / 10)))]
    with db.cursor() as cur:
        cur.executemany(
            "INSERT INTO earthquakes (event_id, occurred_at, lat, lon, depth_km, mag) VALUES (%s, '2024-06-01', 38, 15, 10, %s)",
            enumerate(mags, start=1))
    body = client.get("/stats/gutenberg-richter").json()
    assert body["completeness_magnitude"] == 2.2
    assert body["b_value"] == pytest.approx(1.0, abs=0.03)
