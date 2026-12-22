from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import ingest
from tests.conftest import SAMPLE

START, END = datetime(2024, 1, 1, tzinfo=timezone.utc), datetime(2024, 2, 1, tzinfo=timezone.utc)


def mock_client(*statuses):
    """A client that answers with each status in turn, plus the list of requests it received."""
    answers, seen = iter(statuses), []

    def handler(request):
        seen.append(request)
        return httpx.Response(next(answers), text="data")
    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_parser_keeps_only_complete_earthquakes():
    rows = ingest.parse_events(SAMPLE.read_text())
    assert [r[0] for r in rows] == [101, 102, 103, 104]  # no quarry blast, no event without depth
    assert rows[0][1] == datetime(2024, 1, 5, 10, 0, 0, 500000, tzinfo=timezone.utc)
    assert rows[3][7] is None


def test_empty_response_gives_no_rows():
    assert ingest.parse_events("") == []


def test_chunks_cover_the_period_without_gaps():
    chunks = list(ingest.date_chunks(START, START + timedelta(days=800)))
    assert len(chunks) == 3
    assert chunks[0][0] == START and chunks[-1][1] == START + timedelta(days=800)
    assert all(a[1] == b[0] for a, b in zip(chunks, chunks[1:]))


def test_fetch_retries_server_errors(monkeypatch):
    monkeypatch.setattr(ingest.time, "sleep", lambda _: None)
    client, seen = mock_client(503, 429, 200)
    assert ingest.fetch(client, START, END) == "data"
    assert len(seen) == 3


def test_fetch_does_not_retry_a_bad_request():
    client, seen = mock_client(400)
    with pytest.raises(httpx.HTTPStatusError):
        ingest.fetch(client, START, END)
    assert len(seen) == 1


def test_fetch_handles_no_events():
    client, _ = mock_client(204)
    assert ingest.fetch(client, START, END) == ""


def test_import_twice_creates_no_duplicates_and_applies_revisions(db):
    rows = ingest.parse_events(SAMPLE.read_text())
    ingest.save(db, rows)
    ingest.save(db, [rows[0][:5] + (2.9,) + rows[0][6:]] + rows[1:])
    assert db.execute("SELECT COUNT(*) FROM earthquakes").fetchone()[0] == 4
    assert db.execute("SELECT mag FROM earthquakes WHERE event_id = 101").fetchone()[0] == 2.9


def test_next_run_continues_from_the_newest_event(db):
    assert ingest.start_date(db) == ingest.FIRST_DAY
    ingest.save(db, ingest.parse_events(SAMPLE.read_text()))
    assert ingest.start_date(db) == datetime(2024, 3, 2, 12, tzinfo=timezone.utc) - ingest.OVERLAP
