"""Direct tests for iati_actors: writer, main, fetch_page and page."""
import importlib
import io
import json
from urllib.error import HTTPError, URLError

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
kit = importlib.import_module("round2_projects_iatikit")
actors = importlib.import_module("scripts.iati_actors")
AT = "2026-06-01T00:00:00+00:00"
KEY = "made-up-key-for-tests"


@pytest.fixture(autouse=True)
def fresh_taxonomy():
    actors.taxonomy.cache_clear()
    yield
    actors.taxonomy.cache_clear()


@pytest.fixture
def lab(tmp_path, monkeypatch):
    root = kit.lab(tmp_path, monkeypatch)
    (root / "vocabularies/agents.ttl").write_text(kit.PREFIXES)
    monkeypatch.setattr(actors, "ROOT", root)
    return root


def decision(source):
    return {"axis": "state", "concept": kit.STATE, "status": "accepted", "method": "source-text-review",
            "reviewer": "fixture reviewer", "reviewed_at": AT, "rationale": "made-up rationale",
            "support": [{"path": ["titles", 0, "narrative", 0, "text()"],
                         "value": source["titles"][0]["narrative"][0]["text()"]}]}


def seed(store):
    """Write one accepted activity inside its own population using the public writer."""
    doc = kit.activity_doc("XM-ACT-1", updated=AT)
    source = actors.normalize(doc, AT)["source"]
    with actors.writer(store) as conn:
        actors.update(conn, "XM-ACT-1", None, document=doc, retrieved_at=AT, complete=True,
                      decisions=[decision(source)])
        actors.save_population(conn, {"id": "pop", "state": kit.STATE, "activity_ids": ["XM-ACT-1"],
                                      "activity_cap": 25, "query_cap": 10, "truncated": False, "errors": [],
                                      "updated_at": AT, "scope": "made-up scope"})
    return doc


def test_writer_yields_an_initialized_store_and_persists_on_exit(tmp_path):
    store = tmp_path / "actors.ttl"
    with actors.writer(store) as conn:
        assert conn.schema == actors.SCHEMA
        assert (conn.workflow["actor_operations"], conn.workflow["actor_discovery"]) == ({}, {})
        conn.data["populations"]["p1"] = {"id": "p1"}
    with actors.reader(store) as again:
        assert again.data["populations"] == {"p1": {"id": "p1"}}


def test_writer_discards_changes_when_the_block_fails(tmp_path):
    store = tmp_path / "actors.ttl"
    with actors.writer(store):
        pass
    with pytest.raises(RuntimeError, match="^stop$"):
        with actors.writer(store) as conn:
            conn.data["populations"]["lost"] = {"id": "lost"}
            raise RuntimeError("stop")
    with actors.reader(store) as again:
        assert again.data["populations"] == {}


def test_writer_rejects_a_store_with_another_schema(tmp_path):
    store = tmp_path / "other.ttl"
    from scripts import rdf_store
    with rdf_store.transaction(store, "some-other-schema", lambda conn: Graph()):
        pass
    with pytest.raises(actors.StoreError):
        with actors.writer(store):
            pass


def test_writer_is_reentrant_across_sequential_uses(tmp_path):
    store = tmp_path / "actors.ttl"
    for number in range(3):
        with actors.writer(store) as conn:
            conn.data["populations"][f"p{number}"] = {"id": f"p{number}"}
    with actors.reader(store) as again:
        assert sorted(again.data["populations"]) == ["p0", "p1", "p2"]


def test_main_init_creates_a_store_and_prints_nothing(tmp_path, capsys):
    store = tmp_path / "actors.ttl"
    assert actors.main(["init", "--store", str(store)]) is None
    assert capsys.readouterr().out == ""
    assert store.exists()
    with actors.reader(store) as conn:
        assert conn.schema == actors.SCHEMA


def test_main_requires_a_store_argument(capsys):
    with pytest.raises(SystemExit) as stop:
        actors.main(["init"])
    assert stop.value.code == 2
    assert "--store" in capsys.readouterr().err


def test_main_detail_prints_the_activity_with_its_history(lab, tmp_path, capsys):
    store = tmp_path / "actors.ttl"
    seed(store)
    assert actors.main(["detail", "--store", str(store), "--id", "XM-ACT-1"]) is None
    printed = json.loads(capsys.readouterr().out)
    assert (printed["id"], printed["revision"] != "", printed["withdrawn"]) == ("XM-ACT-1", True, False)
    assert printed["historical_status_note"].startswith("Published status and dates;")
    assert [h["revision"] for h in printed["history"]] == [printed["revision"]]
    assert [m["concept"] for m in printed["mappings"]] == [kit.STATE]


def test_main_detail_of_an_unknown_activity_raises(lab, tmp_path):
    store = tmp_path / "actors.ttl"
    seed(store)
    with pytest.raises(KeyError, match="XM-MISSING"):
        actors.main(["detail", "--store", str(store), "--id", "XM-MISSING"])


def test_main_lookup_prints_organizations_for_the_state(lab, tmp_path, capsys):
    store = tmp_path / "actors.ttl"
    seed(store)
    actors.main(["lookup", "--store", str(store), "--state", kit.STATE, "--role", "4"])
    printed = json.loads(capsys.readouterr().out)
    assert [o["id"] for o in printed["results"]] == [actors.org_uri("XM-ORG-1")]
    assert printed["results"][0]["names"] == ["Example Implementer"]
    assert (printed["meta"]["matching_activity_count"], printed["meta"]["identified_organization_count"]) == (1, 1)


def test_main_lookup_without_state_or_intervention_is_rejected(lab, tmp_path):
    store = tmp_path / "actors.ttl"
    seed(store)
    with pytest.raises(ValueError, match="^State or Intervention URI required$"):
        actors.main(["lookup", "--store", str(store)])


def test_main_export_agents_writes_turtle_for_identified_participants(lab, tmp_path, capsys):
    store, out = tmp_path / "actors.ttl", tmp_path / "agents-out.ttl"
    seed(store)
    assert actors.main(["export-agents", "--store", str(store), "--output", str(out)]) is None
    assert capsys.readouterr().out == ""
    graph = Graph().parse(out)
    org = URIRef(actors.org_uri("XM-ORG-1"))
    assert (org, RDF.type, actors.PROV.Organization) in graph


def test_main_export_activities_includes_the_activity_and_its_role(lab, tmp_path):
    store, out = tmp_path / "actors.ttl", tmp_path / "activities-out.ttl"
    seed(store)
    actors.main(["export-activities", "--store", str(store), "--output", str(out)])
    graph = Graph().parse(out)
    activity = URIRef(actors.ACTIVITIES + "XM-ACT-1")
    assert (activity, RDF.type, actors.PROV.Activity) in graph
    (association,) = graph.objects(activity, actors.PROV.qualifiedAssociation)
    assert set(graph.objects(association, actors.PROV.agent)) == {URIRef(actors.org_uri("XM-ORG-1"))}
    assert set(graph.objects(association, actors.PROV.hadRole)) == {URIRef(actors.ACTIVITIES + "roles/4")}


def test_main_backup_copies_the_store_and_refuses_an_existing_target(lab, tmp_path):
    store, copy = tmp_path / "actors.ttl", tmp_path / "backup.ttl"
    seed(store)
    actors.main(["backup", "--store", str(store), "--output", str(copy)])
    with actors.reader(copy) as conn:
        assert sorted(conn.data["activities"]) == ["XM-ACT-1"]
    with pytest.raises(ValueError, match="^Backup destination must be new$"):
        actors.main(["backup", "--store", str(store), "--output", str(copy)])


def test_main_rejects_unknown_commands(capsys):
    with pytest.raises(SystemExit) as stop:
        actors.main(["erase", "--store", "x"])
    assert stop.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


class Reply:
    def __init__(self, body):
        self.body = body
        self.limit = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit):
        self.limit = limit
        return self.body


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("IATI_API_KEY", KEY)


def serve(monkeypatch, outcome):
    seen = []

    def urlopen(request, timeout):
        seen.append((request, timeout))
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return seen


def test_fetch_page_sends_the_query_with_the_key_header_and_parses_json(key, monkeypatch):
    reply = Reply(b'{"response": {"docs": [], "numFound": 0}}')
    seen = serve(monkeypatch, reply)
    assert actors.fetch_page('title_narrative:"a b"', 50, 25) == {"response": {"docs": [], "numFound": 0}}
    ((request, timeout),) = seen
    assert timeout == 30 and reply.limit == 20_000_001
    assert request.full_url == ("https://api.iatistandard.org/datastore/activity/select?"
                                "q=title_narrative%3A%22a+b%22&start=50&rows=25&fl=iati_identifier%2Ciati_json"
                                "&sort=iati_identifier+asc&wt=json")
    assert dict(request.header_items()) == {"Ocp-apim-subscription-key": KEY, "Accept": "application/json"}


def test_fetch_page_requires_the_key_before_any_request(monkeypatch):
    monkeypatch.delenv("IATI_API_KEY", raising=False)
    seen = serve(monkeypatch, Reply(b"{}"))
    with pytest.raises(ValueError, match="^IATI_API_KEY environment variable required$"):
        actors.fetch_page("q", 0, 1)
    monkeypatch.setenv("IATI_API_KEY", "")
    with pytest.raises(ValueError, match="^IATI_API_KEY environment variable required$"):
        actors.fetch_page("q", 0, 1)
    assert seen == []


@pytest.mark.parametrize("failure,message", [
    (HTTPError("https://example.invalid/", 500, "bad", {}, io.BytesIO(b"")), "http-error"),
    (URLError("down"), "network-error"),
    (TimeoutError(), "invalid-response"),
])
def test_fetch_page_maps_transport_failures_to_fixed_codes(key, monkeypatch, failure, message):
    serve(monkeypatch, failure)
    with pytest.raises(ValueError, match="^" + message + "$") as caught:
        actors.fetch_page("q", 0, 1)
    assert caught.value.__cause__ is None and KEY not in str(caught.value)


def test_fetch_page_rejects_bodies_that_are_not_json_or_too_large(key, monkeypatch):
    serve(monkeypatch, Reply(b"not json"))
    with pytest.raises(ValueError, match="^invalid-response$"):
        actors.fetch_page("q", 0, 1)
    serve(monkeypatch, Reply(b" " * 20_000_001))
    with pytest.raises(ValueError, match="^invalid-response$"):
        actors.fetch_page("q", 0, 1)


def test_fetch_page_accepts_a_body_of_exactly_the_limit(key, monkeypatch):
    serve(monkeypatch, Reply(b"[1]" + b" " * 19_999_997))
    assert actors.fetch_page("q", 0, 1) == [1]


def test_page_returns_docs_and_count():
    assert actors.page({"response": {"docs": [{"a": 1}], "numFound": 7}}) == ([{"a": 1}], 7)
    assert actors.page({"response": {"docs": [], "numFound": 0, "numFoundExact": True},
                        "responseHeader": {"status": 0, "partialResults": False}}) == ([], 0)


@pytest.mark.parametrize("response", [
    {"response": {"docs": [], "numFound": 0}, "responseHeader": {"partialResults": True}},
    {"response": {"docs": [], "numFound": 0}, "responseHeader": {"partialResults": "true"}},
    {"response": {"docs": [], "numFound": 0}, "responseHeader": {"status": 1}},
    {"response": {"docs": [], "numFound": 0, "numFoundExact": False}},
])
def test_page_rejects_incomplete_responses(response):
    with pytest.raises(ValueError, match="^incomplete-response$"):
        actors.page(response)


@pytest.mark.parametrize("response", [
    {}, {"response": []}, {"response": {"numFound": 1}}, {"response": {"docs": {}, "numFound": 1}},
    {"response": {"docs": []}}, {"response": {"docs": [], "numFound": "1"}},
])
def test_page_rejects_malformed_responses(response):
    with pytest.raises(ValueError, match="^invalid-response$"):
        actors.page(response)
