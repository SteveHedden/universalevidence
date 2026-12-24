"""Paging limits on the two actor list routes, with the store replaced by a fake."""
import importlib
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

actors = importlib.import_module("api.routes.actors")


@pytest.fixture
def client(monkeypatch):
    seen = []

    @contextmanager
    def reader():
        yield "connection"

    def lookup(conn, **kwargs):
        seen.append(kwargs)
        return {"items": []}

    monkeypatch.setattr(actors.store, "reader", reader)
    monkeypatch.setattr(actors.store, "lookup", lookup)
    app = FastAPI()
    app.include_router(actors.router)
    return TestClient(app), seen


@pytest.mark.parametrize("path", ["/actors/organizations", "/actors/unresolved-participants"])
def test_first_page_and_last_allowed_page_size_are_accepted(client, path):
    http, seen = client
    assert http.get(path, params={"offset": 0, "limit": 1}).status_code == 200
    assert http.get(path, params={"offset": 0, "limit": 100}).status_code == 200
    assert [(call["offset"], call["limit"]) for call in seen] == [(0, 1), (0, 100)]


@pytest.mark.parametrize("path", ["/actors/organizations", "/actors/unresolved-participants"])
@pytest.mark.parametrize("params", [{"offset": -1}, {"limit": 0}, {"limit": 101}])
def test_out_of_range_paging_is_refused_before_the_store_is_read(client, path, params):
    http, seen = client
    assert http.get(path, params=params).status_code == 422
    assert seen == []


def test_only_the_unresolved_route_asks_for_unresolved_participants(client):
    http, seen = client
    http.get("/actors/organizations")
    http.get("/actors/unresolved-participants")
    assert [call.get("unresolved", False) for call in seen] == [False, True]
