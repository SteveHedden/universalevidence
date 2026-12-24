"""The replay layer answers from stored files and sends nothing.

Every address here is made up (`.invalid` never resolves) and every stored
response is written by the test itself, so this file needs no recording and
makes no request.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
import requests
from requests.adapters import HTTPAdapter

import replay_layer
import scripts.compact_results as compact_results

REGISTRY = "https://registry.invalid/api/studies"
DATABASE = "http://database.invalid:3030/ue/query"
STATE = "https://universalevidence.com/vocab/states/Stunting"
GRAPH = "https://universalevidence.com/graph/test"


def _store(directory, method, url, body, payload, status=200):
    return replay_layer.write_response(
        directory, method, url, body, status, "application/json", json.dumps(payload).encode()
    )


async def _get(url, **kwargs):
    async with httpx.AsyncClient(timeout=1) as client:
        return await client.get(url, **kwargs)


def test_async_client_is_answered_from_the_stored_file(monkeypatch, tmp_path):
    _store(tmp_path, "GET", REGISTRY + "?b=2&a=1", None, {"studies": [{"id": "X1"}]})
    with replay_layer.replaying(monkeypatch, tmp_path) as layer:
        # Parameter order does not matter; the stored address is sorted.
        response = asyncio.run(_get(REGISTRY, params={"a": "1", "b": "2"}))
    assert response.status_code == 200
    assert response.json() == {"studies": [{"id": "X1"}]}
    assert response.headers["content-type"] == "application/json"
    assert [key["url"] for key in layer.served] == [REGISTRY + "?a=1&b=2"]
    assert layer.unused() == []


def test_a_request_with_no_stored_response_is_refused_and_fails_the_test(monkeypatch, tmp_path):
    _store(tmp_path, "GET", REGISTRY + "?a=1", None, {})
    with pytest.raises(AssertionError, match="no stored response: GET https://registry.invalid"):
        with replay_layer.replaying(monkeypatch, tmp_path) as layer:
            try:
                asyncio.run(_get(REGISTRY, params={"a": "2"}))
            except replay_layer.ReplayMiss:
                pass  # code under test often swallows upstream failures; the exit check still fails
    assert len(layer.missed) == 1 and layer.served == []
    assert layer.unused() == [path.name for path in tmp_path.glob("*.json")]


def test_the_body_decides_which_stored_response_answers_a_post(monkeypatch, tmp_path):
    _store(tmp_path, "POST", DATABASE, "query=ASK+%7B%7D", {"boolean": True})
    _store(tmp_path, "POST", DATABASE, "query=SELECT+1", {"results": {"bindings": []}})

    async def post(text):
        async with httpx.AsyncClient() as client:
            return await client.post(DATABASE, data={"query": text})

    with replay_layer.replaying(monkeypatch, tmp_path):
        assert asyncio.run(post("ASK {}")).json() == {"boolean": True}
        assert asyncio.run(post("SELECT 1")).json() == {"results": {"bindings": []}}


def test_the_plain_httpx_client_and_requests_are_covered_too(monkeypatch, tmp_path):
    _store(tmp_path, "GET", REGISTRY, None, {"via": "stored"})
    _store(tmp_path, "POST", DATABASE, "query=ASK+%7B%7D", {"boolean": False}, status=503)
    with replay_layer.replaying(monkeypatch, tmp_path) as layer:
        with httpx.Client() as client:
            assert client.get(REGISTRY).json() == {"via": "stored"}
        assert requests.get(REGISTRY, timeout=1).json() == {"via": "stored"}
        answer = requests.post(DATABASE, data={"query": "ASK {}"}, timeout=1)
        assert answer.status_code == 503 and answer.json() == {"boolean": False}
        with pytest.raises(requests.HTTPError):
            answer.raise_for_status()
    assert len(layer.served) == 3


def test_credential_like_parameters_are_left_out_of_the_stored_address(tmp_path):
    key = replay_layer.request_key("get", REGISTRY + "?q=x&api_key=VALUE&access_token=OTHER", None)
    assert "VALUE" not in key["url"] and "OTHER" not in key["url"]
    assert key == replay_layer.request_key("GET", REGISTRY + "?access_token=B&api_key=A&q=x", b"")
    path = _store(tmp_path, "GET", REGISTRY + "?q=x&api_key=VALUE", None, {})
    assert "VALUE" not in path.read_text()


def test_a_paging_token_stays_part_of_the_address(monkeypatch, tmp_path):
    first = replay_layer.request_key("GET", REGISTRY + "?q=x&pageToken=one", None)
    second = replay_layer.request_key("GET", REGISTRY + "?q=x&pageToken=two", None)
    assert first != second and "one" in first["url"]
    _store(tmp_path, "GET", REGISTRY + "?q=x&pageToken=one", None, {"page": 1})
    with replay_layer.replaying(monkeypatch, tmp_path) as layer:
        assert asyncio.run(_get(REGISTRY + "?q=x&pageToken=one")).json() == {"page": 1}
        with pytest.raises(replay_layer.ReplayMiss):
            asyncio.run(_get(REGISTRY + "?q=x&pageToken=two"))
        layer.missed.clear()


def test_bytes_that_are_not_text_survive_storage(monkeypatch, tmp_path):
    raw = bytes(range(256))
    replay_layer.write_response(tmp_path, "GET", REGISTRY, None, 200, "application/octet-stream", raw)
    with replay_layer.replaying(monkeypatch, tmp_path):
        assert asyncio.run(_get(REGISTRY)).content == raw


def test_a_misnamed_stored_file_is_reported(monkeypatch, tmp_path):
    path = _store(tmp_path, "GET", REGISTRY, None, {})
    path.rename(tmp_path / "renamed.json")
    with pytest.raises(ValueError, match="not named for the request"):
        replay_layer.install(monkeypatch, tmp_path)


def test_recording_writes_what_came_back_and_replay_then_serves_it(monkeypatch, tmp_path):
    calls = []

    async def pretend_network(self, request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"n": len(calls)}, request=request)

    def pretend_adapter(self, request, **kwargs):
        calls.append(request.url)
        return replay_layer._requests_answer(request, 200, "application/json", b'{"from": "adapter"}')

    # Stand-ins for the real send steps, so that recording has something to call.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", pretend_network)
    monkeypatch.setattr(HTTPAdapter, "send", pretend_adapter)
    with replay_layer.replaying(monkeypatch, tmp_path, recording=True) as layer:
        assert asyncio.run(_get(REGISTRY, headers={"Authorization": "Bearer VALUE"})).json() == {"n": 1}
        assert requests.get(DATABASE, timeout=1).json() == {"from": "adapter"}
    assert len(calls) == 2 and len(layer.written) == 2
    assert all("VALUE" not in path.read_text() for path in layer.written)

    with replay_layer.replaying(monkeypatch, tmp_path) as again:
        assert asyncio.run(_get(REGISTRY)).json() == {"n": 1}
        assert requests.get(DATABASE, timeout=1).json() == {"from": "adapter"}
    assert len(calls) == 2, "replay must not reach the send step"
    assert again.unused() == []


def test_a_real_reader_runs_against_stored_database_answers(monkeypatch, tmp_path):
    """The compact-results reader, unmodified, with both of its posts answered from files."""
    monkeypatch.setenv("UE_COMPACT_RESULTS_GRAPH", GRAPH)
    monkeypatch.setenv("FUSEKI_URL", DATABASE)
    query = SimpleNamespace(values={"state": [STATE], "intervention": []}, logic={"state": "or"})
    presence_check = (
        "PREFIX c: <https://universalevidence.com/compact-results/> "
        "ASK WHERE { GRAPH " + compact_results.iri(GRAPH) + " { "
        "?result a c:Result; c:row ?row; c:study ?study . "
        "?study c:metadata ?metadata . } }"
    )
    for text, payload in (
        (compact_results.select_query(query, GRAPH), {"results": {"bindings": []}}),
        (presence_check, {"boolean": True}),
    ):
        body = httpx.Request("POST", DATABASE, data={"query": text, "timeout": "2000"}).read()
        _store(tmp_path, "POST", DATABASE, body, payload)
    with replay_layer.replaying(monkeypatch, tmp_path) as layer:
        result = asyncio.run(compact_results.read_compact(query))
    assert result["status"] == "available" and result["rows"] == []
    assert len(layer.served) == 2 and layer.unused() == []
