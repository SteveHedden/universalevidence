import asyncio
import importlib
import time
from types import SimpleNamespace

import httpx
import pytest

importlib.import_module("scripts.query_v2")
live = importlib.import_module("live_results")
runtime = importlib.import_module("query_runtime")


def query(**values):
    return SimpleNamespace(values={"state": "https://example.invalid/state/S", **values})


def study(sid, identity=None, records=(), title="Reviewed title"):
    return {"source": "CT.gov", "study_id": sid, "study_identity": identity or "urn:example:" + sid,
            "title": title, "registry_records": list(records)}


def local_graph(*studies, rows=()):
    return {"status": "available", "studies": list(studies), "rows": list(rows)}


def raw(sid, has_results=False, results=None, **protocol):
    body = {"hasResults": has_results, "protocolSection": {"identificationModule": {"nctId": sid, **protocol.pop(
        "identification", {})}, **protocol}}
    if results:
        body["resultsSection"] = results
    return body


class Registry:
    def __init__(self, studies=None, status=200, body=None, delay=0):
        self.studies, self.status, self.body, self.delay = studies or {}, status, body, delay
        self.requests = []

    async def handler(self, request):
        ids = request.url.params["filter.ids"].split(",")
        self.requests.append((ids, dict(request.url.params)))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.body is not None:
            return httpx.Response(self.status, json=self.body)
        return httpx.Response(self.status, json={"studies": [self.studies[i] for i in ids if i in self.studies]})

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


async def candidates(q, local, registry):
    async with registry.client() as client:
        return await live.reviewed_api_candidates(q, local, client)


def run(q, local, registry):
    return asyncio.run(candidates(q, local, registry))


@pytest.mark.parametrize("q,local", [
    (query(), None),
    (query(), {}),
    (query(), {"status": "unavailable", "studies": [study("NCT99999991")]}),
    (query(country="XX"), local_graph(study("NCT99999991"))),
    (SimpleNamespace(values={}), local_graph(study("NCT99999991"))),
    (SimpleNamespace(values={"state": ""}), local_graph(study("NCT99999991"))),
])
def test_unsupported_inputs_make_no_request(q, local):
    registry = Registry()
    assert run(q, local, registry) == ([], [])
    assert registry.requests == []


def test_graph_without_ctgov_ids_makes_no_request():
    odd = [{"source": "ISRCTN", "study_id": "ISRCTN99999991"}, study("NCT1234"), {"source": "CT.gov", "study_id": None}]
    registry = Registry()
    assert run(query(), local_graph(*odd), registry) == ([], [])
    assert registry.requests == []


def test_study_without_posted_results_is_admitted_as_fallback_candidate():
    registry = Registry({"NCT99999991": raw("NCT99999991", identification={"briefTitle": "Live title"},
                                            statusModule={"overallStatus": "COMPLETED"})})
    rows, failures = run(query(), local_graph(study("NCT99999991")), registry)
    assert failures == []
    assert len(rows) == 1
    admitted = rows[0]
    assert (admitted["source"], admitted["study_id"], admitted["title"], admitted["url"], admitted["status"]) == (
        "CT.gov", "NCT99999991", "Live title", "https://clinicaltrials.gov/study/NCT99999991", "COMPLETED")
    assert admitted["match_provenance"] == [{"basis": "reviewed-result", "registry_check": "no-posted-results"}]
    assert {k: v for k, v in admitted["api_results"].items() if k != "retrieved_at"} == {
        "publication_fallback_eligible": True, "rows": [], "status": "no_api_numerical_results"}
    assert admitted["study_identity"] == "urn:example:NCT99999991"


def test_request_parameters_are_exact_id_batch():
    registry = Registry({"NCT99999991": raw("NCT99999991")})
    run(query(), local_graph(study("NCT99999991")), registry)
    assert registry.requests == [(["NCT99999991"], {
        "filter.ids": "NCT99999991", "pageSize": "1", "format": "json"})]


@pytest.mark.parametrize("registry_raw", [
    raw("NCT99999991", has_results=True),
    raw("NCT99999991", results={"outcomeMeasuresModule": {}}),
    {"protocolSection": {"identificationModule": {"nctId": "NCT99999991"}}},
])
def test_posted_or_unknown_results_are_not_admitted(registry_raw):
    registry = Registry({"NCT99999991": registry_raw})
    assert run(query(), local_graph(study("NCT99999991")), registry) == ([], [])


def test_title_falls_back_to_official_then_reviewed_title():
    registry = Registry({
        "NCT99999991": raw("NCT99999991", identification={"officialTitle": "Official"}),
        "NCT99999992": raw("NCT99999992")})
    rows, _ = run(query(), local_graph(study("NCT99999991"), study("NCT99999992", title="Reviewed")), registry)
    assert [(r["study_id"], r["title"], r["status"]) for r in rows] == [
        ("NCT99999991", "Official", None), ("NCT99999992", "Reviewed", None)]


def test_registry_record_aliases_are_candidates_too():
    alias = {"source": "ClinicalTrials.gov", "record_id": "NCT99999993"}
    registry = Registry({"NCT99999993": raw("NCT99999993")})
    rows, failures = run(query(), local_graph(study("ISRCTN1", records=[alias])), registry)
    assert (failures, [r["study_id"] for r in rows]) == ([], ["NCT99999993"])


def test_same_id_under_two_identities_is_ambiguous_and_not_requested():
    registry = Registry({"NCT99999992": raw("NCT99999992")})
    local = local_graph(study("NCT99999991", "urn:a"), study("NCT99999991", "urn:b"), study("NCT99999992"))
    rows, failures = run(query(), local, registry)
    assert failures == [{"study": "NCT99999991", "status": "ambiguous_reviewed_identity"}]
    assert [r["study_id"] for r in rows] == ["NCT99999992"]
    assert [ids for ids, _ in registry.requests] == [["NCT99999992"]]


def test_same_id_repeated_for_one_identity_is_not_ambiguous():
    registry = Registry({"NCT99999991": raw("NCT99999991")})
    alias = {"source": "CT.gov", "record_id": "NCT99999991"}
    rows, failures = run(query(), local_graph(study("NCT99999991", records=[alias])), registry)
    assert (failures, len(rows)) == ([], 1)


def test_only_ambiguous_ids_report_failures_without_any_request():
    registry = Registry()
    local = local_graph(study("NCT99999991", "urn:a"), study("NCT99999991", "urn:b"))
    assert run(query(), local, registry) == ([], [{"study": "NCT99999991", "status": "ambiguous_reviewed_identity"}])
    assert registry.requests == []


def test_attributed_studies_are_requested_first_then_sorted():
    attributed = {"study": "urn:example:NCT99999993", "summary_mapping": {"tested": ["x"]}}
    unattributed = {"study": "urn:example:NCT99999991", "summary_mapping": {"tested": []}}
    registry = Registry()
    local = local_graph(study("NCT99999992"), study("NCT99999991"), study("NCT99999993"),
                        rows=[attributed, unattributed])
    run(query(), local, registry)
    assert registry.requests[0][0] == ["NCT99999993", "NCT99999991", "NCT99999992"]


def test_finding_mapping_also_counts_as_attribution():
    registry = Registry()
    row = {"study": "urn:example:NCT99999992", "finding_mapping": {"tested": ["x"]}}
    run(query(), local_graph(study("NCT99999991"), study("NCT99999992"), rows=[row]), registry)
    assert registry.requests[0][0] == ["NCT99999992", "NCT99999991"]


def test_many_ids_are_split_into_batches_of_fifty():
    ids = [f"NCT{99990000 + i}" for i in range(120)]
    registry = Registry({i: raw(i) for i in ids})
    rows, failures = run(query(), local_graph(*(study(i) for i in ids)), registry)
    assert sorted(len(batch) for batch, _ in registry.requests) == [20, 50, 50]
    assert (failures, sorted(r["study_id"] for r in rows)) == ([], sorted(ids))


def test_missing_and_duplicate_registry_identities_are_failures():
    registry = Registry(body={"studies": [
        raw("NCT99999991"), raw("NCT99999991"), raw("NCT99999993"), "junk", raw("NCT99999999")]})
    rows, failures = run(query(), local_graph(study("NCT99999991"), study("NCT99999992"), study("NCT99999993")),
                         registry)
    assert [r["study_id"] for r in rows] == ["NCT99999993"]
    assert failures == [{"study": "NCT99999991", "status": "registry_identity_missing_or_duplicate"},
                        {"study": "NCT99999992", "status": "registry_identity_missing_or_duplicate"}]


@pytest.mark.parametrize("body", [[], {"studies": None}, {"studies": "x"}, {}])
def test_invalid_batch_bodies_are_reported_as_unavailable(body):
    registry = Registry(body=body)
    rows, failures = run(query(), local_graph(study("NCT99999991")), registry)
    assert (rows, failures) == ([], [{"status": "registry_check_unavailable", "error": "ValueError",
                                      "omitted": 1, "http_status": None}])


def test_http_errors_report_status_and_omitted_count():
    registry = Registry(status=503, body={"studies": []})
    rows, failures = run(query(), local_graph(study("NCT99999991"), study("NCT99999992")), registry)
    assert (rows, failures) == ([], [{"status": "registry_check_unavailable", "error": "HTTPStatusError",
                                      "omitted": 2, "http_status": 503}])


def test_transport_errors_are_reported_without_status():
    async def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
            return await live.reviewed_api_candidates(query(), local_graph(study("NCT99999991")), client)
    assert asyncio.run(go()) == ([], [{"status": "registry_check_unavailable", "error": "ConnectError",
                                       "omitted": 1, "http_status": None}])


def test_non_json_body_is_reported_as_value_error():
    async def text(request):
        return httpx.Response(200, text="<html>")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(text)) as client:
            return await live.reviewed_api_candidates(query(), local_graph(study("NCT99999991")), client)
    assert asyncio.run(go())[1][0]["error"] == "JSONDecodeError"


def test_owned_client_is_created_when_none_is_given(monkeypatch):
    registry = Registry({"NCT99999991": raw("NCT99999991")})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda: real(transport=httpx.MockTransport(registry.handler)))
    rows, failures = asyncio.run(live.reviewed_api_candidates(query(), local_graph(study("NCT99999991"))))
    assert (failures, [r["study_id"] for r in rows]) == ([], ["NCT99999991"])
    assert len(registry.requests) == 1


# --- deadline handling ----------------------------------------------------------------

def with_deadline(deadline, q, local, registry):
    async def go():
        token = runtime.REQUEST_DEADLINE.set(deadline)
        try:
            return await candidates(q, local, registry)
        finally:
            runtime.REQUEST_DEADLINE.reset(token)
    return asyncio.run(go())


def test_exhausted_request_deadline_skips_the_registry():
    registry = Registry()
    local = local_graph(study("NCT99999991"), study("NCT99999992"))
    rows, failures = with_deadline(time.monotonic() + 0.2, query(), local, registry)
    assert (rows, failures, registry.requests) == ([], [{"status": "candidate_deadline", "omitted": 2}], [])


def test_generous_request_deadline_still_checks_candidates():
    registry = Registry({"NCT99999991": raw("NCT99999991")})
    rows, failures = with_deadline(time.monotonic() + 30, query(), local_graph(study("NCT99999991")), registry)
    assert (failures, [r["study_id"] for r in rows]) == ([], ["NCT99999991"])


def test_slow_registry_is_cut_off_at_the_remaining_budget():
    registry = Registry({"NCT99999991": raw("NCT99999991")}, delay=5)
    started = time.monotonic()
    rows, failures = with_deadline(time.monotonic() + 1.0, query(), local_graph(study("NCT99999991")), registry)
    assert (rows, failures) == ([], [{"status": "candidate_deadline", "omitted": 1}])
    assert time.monotonic() - started < 3


# --- compact_with_candidates ----------------------------------------------------------

def test_compact_with_candidates_pairs_local_graph_with_checked_candidates(monkeypatch):
    local = local_graph(study("NCT99999991"))
    seen = []

    async def fake_read(q):
        seen.append(("read", q))
        return local

    async def fake_candidates(q, graph):
        seen.append(("candidates", graph))
        return ["row"], ["failure"]
    monkeypatch.setattr(live, "read_compact", fake_read)
    monkeypatch.setattr(live, "reviewed_api_candidates", fake_candidates)
    q = query()
    assert asyncio.run(live.compact_with_candidates(q)) == (local, ["row"], ["failure"])
    assert seen == [("read", q), ("candidates", local)]
