"""Direct tests for search_results.registry_search, _parse_assets and fetch_results."""

from __future__ import annotations

import asyncio
import importlib

import httpx
import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import SKOS

v2 = importlib.import_module("scripts.query_v2")
sr = importlib.import_module("search_results")
bare_query_v2 = importlib.import_module("query_v2")

SEARCH_URL = "https://example.invalid/search"
STATE = "https://example.invalid/state/s1"
INTERVENTION = "https://example.invalid/intervention/i1"


class FakeResponse:
    def __init__(self, payload, error=None):
        self._payload = payload
        self._error = error

    def raise_for_status(self):
        if self._error:
            raise self._error

    def json(self):
        return self._payload


def install_client(monkeypatch, response):
    events = []

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            events.append(("init", kwargs))

        async def __aenter__(self):
            events.append(("enter",))
            return self

        async def __aexit__(self, *exc):
            events.append(("exit",))

        async def get(self, url, params=None):
            events.append(("get", url, params))
            return response

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    return events


def test_registry_search_uses_configured_search_url(monkeypatch):
    events = install_client(monkeypatch, FakeResponse({"results": [{"study_id": "NCT99999991"}]}))
    result = asyncio.run(sr.registry_search(STATE, INTERVENTION, {"search_url": SEARCH_URL}))
    assert result == {"results": [{"study_id": "NCT99999991"}]}
    assert events == [
        ("init", {"timeout": 12}),
        ("enter",),
        ("get", SEARCH_URL, {"state": STATE, "intervention": INTERVENTION}),
        ("exit",),
    ]


def test_registry_search_propagates_http_errors(monkeypatch):
    install_client(monkeypatch, FakeResponse({}, error=httpx.ConnectError("refused")))
    with pytest.raises(httpx.ConnectError):
        asyncio.run(sr.registry_search(STATE, INTERVENTION, {"search_url": SEARCH_URL}))


def test_registry_search_without_url_runs_in_process_query(monkeypatch):
    seen = []

    async def fake_execute(query):
        seen.append(("execute", query))
        return type("Result", (), {"payload": {"results": []}})()

    def fake_canonical(params, extra):
        seen.append(("canonical", params, extra))
        return "query-object"

    monkeypatch.setattr(bare_query_v2, "canonical_query", fake_canonical)
    monkeypatch.setattr(bare_query_v2, "execute_query_v2", fake_execute)
    result = asyncio.run(sr.registry_search(STATE, INTERVENTION, {}))
    assert result == {"results": []}
    assert seen == [
        ("canonical", {"state": [STATE], "intervention": [INTERVENTION]}, {}),
        ("execute", "query-object"),
    ]


def write_ttl(path, subject, label):
    graph = Graph()
    graph.add((URIRef(subject), SKOS.prefLabel, Literal(label)))
    graph.serialize(path, format="turtle")
    return str(path)


@pytest.fixture
def asset_config(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "load_rules", lambda path: {"source": str(path), "rules": ["r1"]})
    return {
        "crosswalk": write_ttl(tmp_path / "xw.ttl", "https://example.invalid/c/xw", "crosswalk"),
        "taxonomy": [
            write_ttl(tmp_path / "t1.ttl", "https://example.invalid/c/t1", "first"),
            write_ttl(tmp_path / "t2.ttl", "https://example.invalid/c/t2", "second"),
        ],
        "rules": str(tmp_path / "rules.ttl"),
        "intervention_crosswalk": write_ttl(tmp_path / "ixw.ttl", "https://example.invalid/c/ixw", "ixw"),
        "interventions": write_ttl(tmp_path / "iv.ttl", "https://example.invalid/c/iv", "iv"),
    }


def labels(graph):
    return sorted((str(s), str(o)) for s, _, o in graph.triples((None, SKOS.prefLabel, None)))


def test_parse_assets_returns_five_assets_in_order(asset_config, tmp_path):
    crosswalk, taxonomy, rules, intervention_crosswalk, interventions = sr._parse_assets(asset_config)
    assert labels(crosswalk) == [("https://example.invalid/c/xw", "crosswalk")]
    assert labels(taxonomy) == [
        ("https://example.invalid/c/t1", "first"),
        ("https://example.invalid/c/t2", "second"),
    ]
    assert rules == {"source": str(tmp_path / "rules.ttl"), "rules": ["r1"]}
    assert labels(intervention_crosswalk) == [("https://example.invalid/c/ixw", "ixw")]
    assert labels(interventions) == [("https://example.invalid/c/iv", "iv")]


def test_parse_assets_with_no_taxonomy_files_gives_empty_graph(asset_config):
    asset_config["taxonomy"] = []
    assert len(sr._parse_assets(asset_config)[1]) == 0


def test_parse_assets_missing_file_raises(asset_config, tmp_path):
    asset_config["interventions"] = str(tmp_path / "absent.ttl")
    with pytest.raises(FileNotFoundError):
        sr._parse_assets(asset_config)


def test_fetch_results_fetches_then_queries_under_lock(monkeypatch):
    events = []

    class FakeLiveClient:
        def __init__(self, **kwargs):
            events.append(("init", kwargs))

        def get(self, sid):
            events.append(("get", sid, sr._RDF_LOCK.locked()))

    def fake_query(ids, crosswalk, taxonomy, rules, client):
        events.append(("query", ids, crosswalk, taxonomy, rules, type(client).__name__, sr._RDF_LOCK.locked()))
        return {"failures": []}

    monkeypatch.setattr(sr, "LiveClient", FakeLiveClient)
    monkeypatch.setattr(sr, "query_studies", fake_query)
    result = sr.fetch_results("NCT99999991", "xw", "tax", "rules", 7)
    assert result == {"failures": []}
    assert events == [
        ("init", {"max_requests": 1, "timeout": 7}),
        ("get", "NCT99999991", False),
        ("query", ["NCT99999991"], "xw", "tax", "rules", "FakeLiveClient", True),
    ]
    assert sr._RDF_LOCK.locked() is False


def test_fetch_results_network_error_stops_before_query(monkeypatch):
    class FailingClient:
        def __init__(self, **kwargs):
            pass

        def get(self, sid):
            raise OSError("down")

    monkeypatch.setattr(sr, "LiveClient", FailingClient)
    monkeypatch.setattr(sr, "query_studies", lambda *a: pytest.fail("query must not run"))
    with pytest.raises(OSError, match="down"):
        sr.fetch_results("NCT99999991", "xw", "tax", "rules", 7)
