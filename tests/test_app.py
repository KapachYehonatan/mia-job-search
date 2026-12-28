"""Tests of the page's server."""
import pytest

from src import leads, store
from src.app import create_app
from tests.test_search import found

HEADERS = {"X-App": "1"}


@pytest.fixture
def client(tmp_path):
    connection = store.connect(tmp_path / "test.db")
    connection.execute("INSERT INTO searches VALUES (datetime('now', 'localtime'), 'done')")
    leads.save(connection, found("A", "כותב/ת תוכן", "https://a.com/1"))
    leads.save(connection, found("B", "Writer", "https://b.com/2"))
    return create_app(tmp_path / "test.db").test_client()


def test_english_jobs_come_first(client):
    state = client.get("/api/state").json
    assert [job["title"] for job in state["leads"]] == ["Writer", "כותב/ת תוכן"]
    assert state["searched_today"] and state["search"] == "idle"
    assert not any(job["fresh"] for job in state["leads"])  # on the first search everything is new


def test_remove_and_undo(client):
    key = client.get("/api/state").json["leads"][0]["key"]
    client.post("/api/lead", json={"key": key, "state": "removed"}, headers=HEADERS)
    assert len(client.get("/api/state").json["leads"]) == 1
    client.post("/api/lead", json={"key": key, "state": "new"}, headers=HEADERS)
    assert len(client.get("/api/state").json["leads"]) == 2


def test_requests_from_other_sites_are_refused(client):
    assert client.post("/api/lead", json={"key": "x", "state": "removed"}).status_code == 403
    assert client.get("/api/state", headers={"Host": "evil.com"}).status_code == 403
