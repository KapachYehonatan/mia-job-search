"""Tests of the page's server."""
import re

import pytest

from src import leads, store
from src.app import create_app, wait_until_closed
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


def test_an_open_page_keeps_the_app_in_use(client):
    in_use = client.application.in_use
    assert not in_use()
    page = client.get("/alive")
    assert in_use()
    page.close()
    assert not in_use()


def test_app_stops_after_the_page_is_closed_but_not_when_it_is_reloaded():
    states = [False, True, False, True]  # not opened yet, open, reloading, open; closed from then on
    wait_until_closed(lambda: states.pop(0) if states else False, grace=1)
    assert not states


def test_every_drawing_on_the_page_exists(client):
    drawings = set(re.findall(r"/static/[\w.]+", client.get("/").text))
    assert drawings and all(client.get(path).status_code == 200 for path in drawings)
