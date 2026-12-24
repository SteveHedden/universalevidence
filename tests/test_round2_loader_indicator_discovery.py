"""Direct tests for live_indicator_discovery with faked identities and a faked registry client."""

from __future__ import annotations

import asyncio
import importlib
import json
import time
from types import SimpleNamespace
from urllib.parse import quote

import httpx
import pytest

v2 = importlib.import_module("scripts.query_v2")
lid = importlib.import_module("live_indicator_discovery")
live_result_identity = importlib.import_module("live_result_identity")
live_results = importlib.import_module("live_results")
live_result_rules = importlib.import_module("live_result_rules")
query_runtime = importlib.import_module("query_runtime")

STATE = "https://example.invalid/state/s1"
OTHER_STATE = "https://example.invalid/state/s2"
REGISTRY = "https://clinicaltrials.gov/api/v2/studies"


def key(record_id):
    return "ctgov-indicator:v1|" + quote(json.dumps({"record_id": record_id}))


def make_query(values=None, logic=None):
    query = SimpleNamespace(values={"state": [STATE]} if values is None else values)
    if logic is not None:
        query.logic = logic
    return query


@pytest.fixture
def identity_env(monkeypatch):
    env = {"mappings": {}, "definitions": {}}
    monkeypatch.setattr(live_result_identity, "identities", lambda: (env["mappings"], env["definitions"]))
    monkeypatch.setattr(
        live_results, "relevant", lambda row, targets: bool(set(row.get("states", [])) & set(targets))
    )
    return env


def test_candidate_ids_selects_relevant_valid_sorted_unique(identity_env):
    identity_env["mappings"] = {
        key("NCT99999993"): {"def-a"},
        key("NCT99999991"): {"def-a"},
        key("NCT99999992"): {"def-b"},
        key("NCT99999994"): {"def-a", "def-b"},
        key("NCT99999995"): {"def-missing"},
        key("NCT9999999"): {"def-a"},
        key("nct99999996"): {"def-a"},
        "other-prefix|" + quote(json.dumps({"record_id": "NCT99999997"})): {"def-a"},
        "ctgov-indicator:v1|%7Bnot-json": {"def-a"},
        "ctgov-indicator:v1|" + quote(json.dumps({"other": 1})): {"def-a"},
        "ctgov-indicator:v1|" + quote(json.dumps([1])): {"def-a"},
        "ctgov-indicator:v1|" + quote(json.dumps({"record_id": 5})): {"def-a"},
    }
    identity_env["definitions"] = {"def-a": {"states": [STATE]}, "def-b": {"states": [OTHER_STATE]}}
    assert lid.candidate_ids(make_query()) == ["NCT99999991", "NCT99999993"]


def test_candidate_ids_definition_without_states_is_not_relevant(identity_env):
    identity_env["mappings"] = {key("NCT99999991"): {"def-a"}}
    identity_env["definitions"] = {"def-a": {}}
    assert lid.candidate_ids(make_query()) == []


def test_candidate_ids_explicit_or_logic_is_accepted(identity_env):
    identity_env["mappings"] = {key("NCT99999991"): {"def-a"}}
    identity_env["definitions"] = {"def-a": {"states": [STATE]}}
    assert lid.candidate_ids(make_query(logic={"state": "or"})) == ["NCT99999991"]


@pytest.mark.parametrize(
    "query",
    [
        make_query(values={}),
        make_query(values={"state": []}),
        make_query(values={"state": [STATE], "condition": ["c"]}),
        make_query(values={"state": [STATE], "outcome": ["o"]}),
        make_query(values={"state": [STATE], "intervention": ["i"]}),
        make_query(values={"state": [STATE], "region": ["r"]}),
        make_query(logic={"state": "and"}),
    ],
)
def test_candidate_ids_returns_empty_without_loading_identities(monkeypatch, query):
    monkeypatch.setattr(
        live_result_identity, "identities", lambda: pytest.fail("identities must not be loaded")
    )
    assert lid.candidate_ids(query) == []


def test_discover_returns_empty_when_no_candidates(monkeypatch):
    monkeypatch.setattr(lid, "candidate_ids", lambda query: [])
    monkeypatch.setattr(lid, "_fetch", lambda *a: pytest.fail("no fetch expected"))
    assert asyncio.run(lid.discover(make_query(), client="unused")) == ([], [])


def test_discover_uses_supplied_client(monkeypatch):
    seen = []

    async def fake_fetch(query, ids, client):
        seen.append((query, ids, client))
        return ["row"], ["failure"]

    query = make_query()
    monkeypatch.setattr(lid, "candidate_ids", lambda q: ["NCT99999991"])
    monkeypatch.setattr(lid, "_fetch", fake_fetch)
    assert asyncio.run(lid.discover(query, client="client")) == (["row"], ["failure"])
    assert seen == [(query, ["NCT99999991"], "client")]


def test_discover_builds_and_closes_own_client_with_timeout_four(monkeypatch):
    events = []

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            events.append(("init", kwargs))

        async def __aenter__(self):
            events.append(("enter",))
            return "session"

        async def __aexit__(self, *exc):
            events.append(("exit",))

    async def fake_fetch(query, ids, client):
        events.append(("fetch", ids, client))
        return [], []

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(lid, "candidate_ids", lambda q: ["NCT99999991"])
    monkeypatch.setattr(lid, "_fetch", fake_fetch)
    assert asyncio.run(lid.discover(make_query())) == ([], [])
    assert events == [("init", {"timeout": 4}), ("enter",), ("fetch", ["NCT99999991"], "session"), ("exit",)]


class FakeResponse:
    def __init__(self, body, error=None):
        self._body = body
        self._error = error

    def raise_for_status(self):
        if self._error:
            raise self._error

    def json(self):
        return self._body


def study(sid, title="Title"):
    return {
        "protocolSection": {
            "identificationModule": {"nctId": sid, "briefTitle": title},
            "statusModule": {"overallStatus": "COMPLETED"},
        }
    }


class FakeClient:
    def __init__(self, body_for=None, error=None, delay=None):
        self.calls = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.body_for = body_for or (lambda params: {"studies": [study(s) for s in params["filter.ids"].split(",")]})
        self.error = error
        self.delay = delay

    async def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay is not None:
                await self.delay()
            if self.error:
                raise self.error
            return FakeResponse(self.body_for(kwargs["params"]))
        finally:
            self.in_flight -= 1


def valid_row(value=1.0, states=None, status="valid"):
    return {
        "states": [STATE] if states is None else states,
        "value": value,
        "comparison": {"numerical_validation": {"estimate": {"status": status}}},
    }


@pytest.fixture
def rules_env(monkeypatch):
    env = {"results": {}}
    monkeypatch.setattr(
        live_results, "relevant", lambda row, targets: bool(set(row.get("states", [])) & set(targets))
    )
    monkeypatch.setattr(
        live_result_rules,
        "interpret_safely",
        lambda raw, mapping: env["results"].get(
            raw["protocolSection"]["identificationModule"]["nctId"], {"rows": []}
        ),
    )
    return env


def run_fetch(ids, client, query=None):
    return asyncio.run(lid._fetch(query or make_query(), ids, client))


def ids_range(n):
    return [f"NCT{90000000 + i}" for i in range(n)]


def test_fetch_builds_row_and_request_for_valid_estimate(rules_env):
    result = {"rows": [valid_row()]}
    rules_env["results"]["NCT99999991"] = result
    client = FakeClient()
    rows, failures = run_fetch(["NCT99999991", "NCT99999992"], client)
    assert client.calls == [
        (
            REGISTRY,
            {
                "params": {"filter.ids": "NCT99999991,NCT99999992", "pageSize": 2, "format": "json"},
                "timeout": 4,
            },
        )
    ]
    assert failures == []
    assert rows == [
        {
            "source": "CT.gov",
            "study_id": "NCT99999991",
            "study_identity": "https://universalevidence.com/studies/ctgov/NCT99999991",
            "title": "Title",
            "url": "https://clinicaltrials.gov/study/NCT99999991",
            "status": "COMPLETED",
            "api_results": result,
            "match_provenance": [
                {"basis": "reviewed-measured-outcome", "registry_check": "current-exact-context"}
            ],
        }
    ]


@pytest.mark.parametrize(
    "row",
    [
        valid_row(value=None),
        valid_row(status="invalid"),
        valid_row(states=[OTHER_STATE]),
        {"states": [STATE], "value": 1.0},
    ],
)
def test_fetch_omits_studies_without_a_valid_relevant_estimate(rules_env, row):
    rules_env["results"]["NCT99999991"] = {"rows": [row]}
    assert run_fetch(["NCT99999991"], FakeClient()) == ([], [])


def test_fetch_title_falls_back_to_official_title_then_id(rules_env):
    raws = {
        "NCT99999991": {"protocolSection": {"identificationModule": {"nctId": "NCT99999991", "officialTitle": "Official"}}},
        "NCT99999992": {"protocolSection": {"identificationModule": {"nctId": "NCT99999992"}}},
    }
    for sid in raws:
        rules_env["results"][sid] = {"rows": [valid_row()]}
    client = FakeClient(body_for=lambda params: {"studies": list(raws.values())})
    rows, failures = run_fetch(["NCT99999991", "NCT99999992"], client)
    assert [(r["title"], r["status"]) for r in rows] == [("Official", None), ("NCT99999992", None)]
    assert failures == []


def test_fetch_reports_missing_and_duplicate_studies(rules_env):
    body = {"studies": [study("NCT99999991"), study("NCT99999991"), study("NCT99999992"), study("NCT99999998")]}
    client = FakeClient(body_for=lambda params: body)
    rows, failures = run_fetch(["NCT99999991", "NCT99999992", "NCT99999993"], client)
    assert rows == []
    assert failures == [
        {"study": "NCT99999991", "status": "indicator_identity_missing_or_duplicate"},
        {"study": "NCT99999993", "status": "indicator_identity_missing_or_duplicate"},
    ]


@pytest.mark.parametrize("body", [[], {"studies": "x"}, {}])
def test_fetch_invalid_registry_body_is_reported_as_unavailable(rules_env, body):
    client = FakeClient(body_for=lambda params: body)
    assert run_fetch(["NCT99999991", "NCT99999992"], client) == (
        [],
        [{"status": "indicator_candidate_unavailable", "error": "ValueError", "omitted": 2}],
    )


def test_fetch_http_error_reports_batch_size(rules_env):
    client = FakeClient(error=httpx.ConnectError("refused"))
    assert run_fetch(ids_range(10), client) == (
        [],
        [{"status": "indicator_candidate_unavailable", "error": "ConnectError", "omitted": 10}],
    )


def test_fetch_failed_batch_keeps_rows_from_other_batches(rules_env):
    ids = ids_range(11)
    rules_env["results"][ids[0]] = {"rows": [valid_row()]}

    def body_for(params):
        if ids[10] in params["filter.ids"]:
            raise KeyError("bad batch")
        return {"studies": [study(s) for s in params["filter.ids"].split(",")]}

    rows, failures = run_fetch(ids, FakeClient(body_for=body_for))
    assert [r["study_id"] for r in rows] == [ids[0]]
    assert failures == [{"status": "indicator_candidate_unavailable", "error": "KeyError", "omitted": 1}]


def test_fetch_rows_are_sorted_in_candidate_order(rules_env):
    ids = ["NCT99999993", "NCT99999991", "NCT99999992"]
    for sid in ids:
        rules_env["results"][sid] = {"rows": [valid_row()]}
    rows, _ = run_fetch(ids, FakeClient())
    assert [r["study_id"] for r in rows] == ids


def test_fetch_caps_candidates_at_400_and_reports_omitted(rules_env):
    client = FakeClient(body_for=lambda params: {"studies": []})
    rows, failures = run_fetch(ids_range(401), client)
    assert rows == []
    assert failures[0] == {"status": "indicator_candidate_cap", "omitted": 1}
    assert len(failures) == 401
    assert sum(len(kw["params"]["filter.ids"].split(",")) for _, kw in client.calls) == 400
    assert len(client.calls) == 40


def test_fetch_runs_at_most_three_batches_at_once(rules_env):
    async def pause():
        await asyncio.sleep(0.01)

    client = FakeClient(delay=pause)
    run_fetch(ids_range(60), client)
    assert len(client.calls) == 6
    assert client.max_in_flight == 3


def run_with_deadline(ids, client, deadline):
    async def go():
        query_runtime.REQUEST_DEADLINE.set(deadline)
        return await lid._fetch(make_query(), ids, client)

    return asyncio.run(go())


def test_fetch_expired_deadline_returns_before_any_request(rules_env):
    client = FakeClient()
    result = run_with_deadline(ids_range(12), client, time.monotonic() - 1)
    assert result == ([], [{"status": "indicator_candidate_deadline", "omitted": 12}])
    assert client.calls == []


def test_fetch_pending_batches_at_deadline_are_reported_and_cancelled(rules_env):
    async def hang():
        await asyncio.Event().wait()

    client = FakeClient(delay=hang)
    rows, failures = run_with_deadline(ids_range(5), client, time.monotonic() + 0.75)
    assert rows == []
    assert failures == [{"status": "indicator_candidate_deadline", "omitted": 5}]
