"""Readiness checks, exercised without Fuseki.  All graph names, counts and
labels here are synthetic."""
import asyncio
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
import api.routes.ready as ready_route
from api import readiness as rd

REPO_ROOT = Path(__file__).resolve().parents[1]
TAXONOMY = "https://example.org/graph/synthetic-taxonomy"
REGISTRY_A = "https://example.org/graph/synthetic-a"
REGISTRY_B = "https://example.org/graph/synthetic-b"
COMPACT = "https://universalevidence.com/graph/synthetic-compact-v0"
GRAPHS = {"taxonomy": TAXONOMY, "aea": REGISTRY_A, "who-ictrp": REGISTRY_B}
MANIFEST_PATH = "/synthetic/private/dir/graph-versions.json"
EXPECTATIONS_PATH = "/synthetic/private/dir/expectations.json"
MANIFEST = json.dumps({
    "schemaVersion": "ue-loader-versions-v1",
    "taxonomyVersion": "a" * 64,
    "datasetVersion": "b" * 64,
})
EXPECTATIONS = {
    "schema": "ue-readiness-expectations-v1",
    "graphs": [{"iri": REGISTRY_A, "min_triples": 40}],
    "concepts": [{"iri": "https://example.org/vocab/states/SyntheticState", "label": "Synthetic state"}],
}


class World:
    """A fake deployment: files, environment and a scripted SPARQL endpoint."""

    def __init__(self):
        self.files = {path: "x" for path in rd.REQUIRED_FILES}
        for path in rd.REQUIRED_FILES:
            if path.endswith(".json"):
                self.files[path] = "{}"
        self.files[MANIFEST_PATH] = MANIFEST
        self.env = {
            "UE_COMPACT_RESULTS_GRAPH": COMPACT,
            "UE_GRAPH_VERSION_MANIFEST": MANIFEST_PATH,
            "GRAPH_EDGE_TOKEN_SECRET": "synthetic-secret-value",
            "FUSEKI_URL": "http://synthetic-host.invalid:3030/ds/query",
        }
        self.queries = []
        self.empty_graphs = set()
        self.false_fragments = set()
        self.count = 10**9
        self.error = None
        self.now = 0.0
        self.query_seconds = 0.0

    def file_size(self, path):
        return len(self.files[path]) if path in self.files else None

    def read_text(self, path):
        return self.files[path]

    def run_query(self, query, timeout):
        self.queries.append((query, timeout))
        self.now += self.query_seconds
        if self.error and query != rd.reachable_query():
            raise self.error
        if query.startswith("SELECT"):
            limit = int(re.search(r"LIMIT (\d+)", query).group(1))
            return {"results": {"bindings": [{"n": {"value": str(min(self.count, limit))}}]}}
        if any(f"<{graph}>" in query for graph in self.empty_graphs):
            return {"boolean": False}
        if any(fragment in query for fragment in self.false_fragments):
            return {"boolean": False}
        return {"boolean": True}

    def evaluate(self, **overrides):
        return rd.evaluate(env=self.env, graphs=overrides.pop("graphs", GRAPHS), file_size=self.file_size,
                           read_text=self.read_text, run_query=self.run_query,
                           clock=lambda: self.now, **overrides)

    def with_expectations(self, document=EXPECTATIONS):
        self.env["UE_READINESS_EXPECTATIONS"] = EXPECTATIONS_PATH
        self.files[EXPECTATIONS_PATH] = document if isinstance(document, str) else json.dumps(document)
        return self


def by_name(report):
    return {check.name: check for check in report.checks}


def failed(report):
    return {check.name: check.reason for check in report.failures()}


# -- pass ------------------------------------------------------------------

def test_complete_deployment_is_ready():
    world = World()
    report = world.evaluate()
    assert report.ready
    assert failed(report) == {}
    checks = by_name(report)
    assert checks["fuseki:reachable"].status == rd.PASS
    assert checks["graph:compact-results"].status == rd.PASS
    assert checks["setting:graph_versions"].reason == "versions_from_manifest"
    # Absent optional inputs are visible but do not fail readiness.
    assert checks["expectations"] == rd.Check("expectations", rd.SKIPPED, "not_configured")
    assert checks["file:vocabularies/mirrors/geonames-adm1-mirror.ttl"].status == rd.SKIPPED
    assert checks["setting:UE_ACTORS_TTL"].status == rd.SKIPPED


def test_ready_with_enforced_expectations():
    world = World().with_expectations()
    report = world.evaluate()
    assert report.ready
    checks = by_name(report)
    assert checks["expectations"].reason == "loaded"
    assert checks["expectation:graph[0]"].status == rd.PASS
    assert checks["expectation:concept[0]"].status == rd.PASS


# -- local files -----------------------------------------------------------

@pytest.mark.parametrize("path", [
    "vocabularies/crosswalks/ctgov-indicators-crosswalk.ttl",
    "vocabularies/crosswalks/ctgov-interventions-crosswalk.ttl",
    "vocabularies/crosswalks/ctgov-results-rules.ttl",
    "vocabularies/crosswalks/iati-search.ttl",
])
def test_each_deploy_time_crosswalk_is_required(path):
    world = World()
    del world.files[path]
    report = world.evaluate()
    assert not report.ready
    assert failed(report) == {"file:" + path: "missing"}


def test_empty_required_file_fails():
    world = World()
    world.files["vocabularies/states.ttl"] = ""
    assert failed(world.evaluate()) == {"file:vocabularies/states.ttl": "empty"}


def test_unparseable_required_json_fails():
    world = World()
    world.files["config/result-sources.json"] = "{not json"
    assert failed(world.evaluate()) == {"file:config/result-sources.json": "invalid_json"}


def test_empty_fallback_crosswalk_fails_because_the_reader_prefers_the_file():
    world = World()
    world.files["vocabularies/crosswalks/isrctn-states-crosswalk.ttl"] = ""
    assert failed(world.evaluate()) == {
        "file:vocabularies/crosswalks/isrctn-states-crosswalk.ttl": "empty"}


def test_absent_region_crosswalk_requires_contextual_entries_in_fuseki():
    world = World()
    world.false_fragments.add("ctgov-location:v1|")
    assert failed(world.evaluate()) == {
        "graph:taxonomy:ctgov-location-crosswalk": "no_contextual_location_entries"}
    world.files[rd.CTGOV_REGIONS_CROSSWALK] = "x"
    report = world.evaluate()
    assert report.ready
    assert "graph:taxonomy:ctgov-location-crosswalk" not in by_name(report)


# -- settings --------------------------------------------------------------

def test_missing_compact_results_graph_setting_fails():
    world = World()
    del world.env["UE_COMPACT_RESULTS_GRAPH"]
    assert failed(world.evaluate()) == {
        "setting:UE_COMPACT_RESULTS_GRAPH": "not_set",
        "graph:compact-results": "graph_not_configured",
    }


def test_invalid_compact_results_graph_is_never_put_in_a_query():
    world = World()
    world.env["UE_COMPACT_RESULTS_GRAPH"] = "https://universalevidence.com/g> } } ; DROP ALL #"
    report = world.evaluate()
    assert failed(report)["setting:UE_COMPACT_RESULTS_GRAPH"] == "invalid_graph_iri"
    assert not any("DROP" in query for query, _ in world.queries)


@pytest.mark.parametrize("manifest,reason", [
    (None, "manifest_missing"),
    ("", "manifest_empty"),
    ("{", "manifest_invalid_json"),
    (json.dumps({"schemaVersion": "something-else"}), "manifest_schema_unsupported"),
    (json.dumps({"schemaVersion": "ue-loader-versions-v1", "datasetVersion": "b" * 64}),
     "taxonomy_version_unavailable"),
    (json.dumps({"schemaVersion": "ue-loader-versions-v1", "taxonomyVersion": "a" * 64,
                 "datasetVersion": None}), "dataset_version_unavailable"),
])
def test_manifest_failures(manifest, reason):
    world = World()
    if manifest is None:
        del world.files[MANIFEST_PATH]
    else:
        world.files[MANIFEST_PATH] = manifest
    assert failed(world.evaluate()) == {"setting:graph_versions": reason}


def test_manifest_setting_unset_and_default_absent_fails():
    world = World()
    del world.env["UE_GRAPH_VERSION_MANIFEST"]
    assert failed(world.evaluate()) == {"setting:graph_versions": "manifest_missing"}


def test_versions_from_environment_do_not_need_a_manifest():
    world = World()
    del world.env["UE_GRAPH_VERSION_MANIFEST"]
    world.env.update(UE_TAXONOMY_VERSION="c" * 64, UE_DATASET_VERSION="d" * 64)
    report = world.evaluate()
    assert report.ready
    assert by_name(report)["setting:graph_versions"].reason == "versions_from_environment"


def test_version_rule_matches_the_graph_route(monkeypatch, tmp_path):
    """check_versions must agree with the consumer it stands in for."""
    import api.routes.graph_v2 as graph_v2

    documents = [
        MANIFEST, "{", json.dumps({"schemaVersion": "other"}),
        json.dumps({"schemaVersion": "ue-loader-versions-v1", "taxonomyVersion": "A" * 64,
                    "datasetVersion": "b" * 64}),
        json.dumps({"schemaVersion": "ue-loader-versions-v1", "taxonomyVersion": "a" * 63,
                    "datasetVersion": "b" * 64}),
    ]
    monkeypatch.delenv("UE_TAXONOMY_VERSION", raising=False)
    monkeypatch.delenv("UE_DATASET_VERSION", raising=False)
    for index, document in enumerate(documents):
        path = tmp_path / f"manifest-{index}.json"
        path.write_text(document)
        monkeypatch.setenv("UE_GRAPH_VERSION_MANIFEST", str(path))
        consumer_ok = graph_v2.graph_versions()[2] is None
        check = rd.check_versions({"UE_GRAPH_VERSION_MANIFEST": str(path)},
                                  lambda p: Path(p).stat().st_size, lambda p: Path(p).read_text())
        assert (check.status == rd.PASS) == consumer_ok, document


def test_configured_optional_store_must_exist():
    world = World()
    world.env["UE_ENRICHMENT_TTL"] = "/synthetic/private/dir/enrichment.ttl"
    assert failed(world.evaluate()) == {"setting:UE_ENRICHMENT_TTL": "target_missing"}
    world.files["/synthetic/private/dir/enrichment.ttl"] = "x"
    assert world.evaluate().ready


def test_empty_optional_setting_counts_as_unset():
    world = World()
    world.env["UE_ACTORS_TTL"] = ""
    report = world.evaluate()
    assert report.ready
    assert by_name(report)["setting:UE_ACTORS_TTL"].reason == "not_configured"


def test_vocabulary_root_override_must_hold_the_taxonomy():
    world = World()
    world.env["UE_VOCABULARY_ROOT"] = "/synthetic/vocab"
    assert failed(world.evaluate()) == {"setting:UE_VOCABULARY_ROOT": "target_missing"}
    for name in rd.VOCABULARY_ROOT_FILES:
        world.files["/synthetic/vocab/" + name] = "x"
    assert world.evaluate().ready


# -- Fuseki ----------------------------------------------------------------

def test_unreachable_fuseki_fails_every_store_check_without_more_queries():
    world = World().with_expectations()

    def refuse(query, timeout):
        world.queries.append((query, timeout))
        raise ConnectionError("http://synthetic-host.invalid:3030 refused")

    report = rd.evaluate(env=world.env, graphs=GRAPHS, file_size=world.file_size,
                         read_text=world.read_text, run_query=refuse)
    assert not report.ready
    failures = failed(report)
    assert failures["fuseki:reachable"] == "query_failed"
    assert failures["graph:taxonomy"] == "fuseki_unavailable"
    assert failures["graph:compact-results"] == "fuseki_unavailable"
    assert failures["expectation:graph[0]"] == "fuseki_unavailable"
    assert len(world.queries) == 1


@pytest.mark.parametrize("role,graph", [("taxonomy", TAXONOMY), ("aea", REGISTRY_A), ("who-ictrp", REGISTRY_B)])
def test_empty_named_graph_fails(role, graph):
    world = World()
    world.empty_graphs.add(graph)
    failures = failed(world.evaluate())
    assert failures["graph:" + role] == "graph_empty_or_missing"


def test_partly_loaded_taxonomy_fails():
    world = World()
    world.false_fragments.add("ue:State")
    assert failed(world.evaluate()) == {"graph:taxonomy:states": "no_state_concepts"}
    world = World()
    world.files[rd.CTGOV_REGIONS_CROSSWALK] = "x"
    world.false_fragments.add("skos:exactMatch")
    assert failed(world.evaluate()) == {"graph:taxonomy:crosswalk": "no_crosswalk_entries"}


def test_empty_compact_results_graph_fails():
    world = World()
    world.empty_graphs.add(COMPACT)
    assert failed(world.evaluate()) == {
        "graph:compact-results": "graph_missing_or_no_readable_results"}


def test_query_timeout_and_error_are_reported_without_detail():
    world = World()
    world.error = TimeoutError("read timed out after 2s on http://synthetic-host.invalid")
    report = world.evaluate()
    assert set(failed(report).values()) == {"query_timeout"}
    world = World()
    world.error = RuntimeError("500 Server Error for url http://synthetic-host.invalid")
    assert set(failed(world.evaluate()).values()) == {"query_failed"}


def test_overall_deadline_stops_issuing_queries():
    world = World()
    world.query_seconds = 3.0
    report = world.evaluate(budget=5.0)
    assert "deadline_exceeded" in failed(report).values()
    assert len(world.queries) == 2
    # Each query is given no more than the remaining budget.
    assert [timeout for _, timeout in world.queries] == [2.0, 2.0]


def test_malformed_sparql_response_fails():
    world = World()
    report = rd.evaluate(env=world.env, graphs=GRAPHS, file_size=world.file_size,
                         read_text=world.read_text, run_query=lambda query, timeout: {"results": {}})
    assert failed(report)["fuseki:reachable"] == "unexpected_response"


def test_unvalidated_graph_role_is_refused_before_querying():
    world = World()
    report = world.evaluate(graphs={**GRAPHS, "aea": "https://example.org/g> { } #"})
    assert failed(report)["graph:aea"] == "invalid_graph_iri"
    assert not any("example.org/g>" in query for query, _ in world.queries)


# -- expectations ----------------------------------------------------------

def test_expectation_minimum_triples_enforced():
    world = World().with_expectations()
    world.count = 39
    assert failed(world.evaluate()) == {"expectation:graph[0]": "below_minimum_triples"}


def test_expectation_known_finding_enforced():
    world = World().with_expectations()
    world.false_fragments.add("skos:prefLabel")
    assert failed(world.evaluate()) == {"expectation:concept[0]": "concept_or_label_not_found"}


def test_expectations_file_set_but_missing_fails():
    world = World()
    world.env["UE_READINESS_EXPECTATIONS"] = EXPECTATIONS_PATH
    assert failed(world.evaluate()) == {"expectations": "file_missing"}


@pytest.mark.parametrize("document,reason", [
    ("{", "invalid_json"),
    ({"schema": "v0"}, "schema_unsupported"),
    ({"schema": "ue-readiness-expectations-v1"}, "no_expectations"),
    ({"schema": "ue-readiness-expectations-v1", "extra": 1, "graphs": []}, "unknown_field"),
    ({"schema": "ue-readiness-expectations-v1", "graphs": {}}, "invalid_shape"),
    ({"schema": "ue-readiness-expectations-v1",
      "graphs": [{"iri": REGISTRY_A, "min_triples": 1}] * 26}, "too_many_entries"),
    ({"schema": "ue-readiness-expectations-v1", "graphs": [{"iri": REGISTRY_A}]}, "invalid_graph_entry"),
    ({"schema": "ue-readiness-expectations-v1",
      "graphs": [{"iri": REGISTRY_A, "min_triples": 0}]}, "invalid_min_triples"),
    ({"schema": "ue-readiness-expectations-v1",
      "graphs": [{"iri": REGISTRY_A, "min_triples": True}]}, "invalid_min_triples"),
    ({"schema": "ue-readiness-expectations-v1",
      "graphs": [{"iri": REGISTRY_A, "min_triples": 10**9}]}, "invalid_min_triples"),
    ({"schema": "ue-readiness-expectations-v1",
      "graphs": [{"iri": "https://example.org/g> } #", "min_triples": 1}]}, "invalid_graph_iri"),
    ({"schema": "ue-readiness-expectations-v1",
      "concepts": [{"iri": "urn:x", "label": "Synthetic"}]}, "invalid_concept_iri"),
    ({"schema": "ue-readiness-expectations-v1",
      "concepts": [{"iri": REGISTRY_A, "label": "line\nbreak"}]}, "invalid_concept_label"),
    ({"schema": "ue-readiness-expectations-v1",
      "concepts": [{"iri": REGISTRY_A, "label": "x", "note": "y"}]}, "invalid_concept_entry"),
])
def test_invalid_expectations_fail_closed(document, reason):
    world = World().with_expectations(document)
    assert failed(world.evaluate()) == {"expectations": reason}


def test_example_expectations_file_is_valid_and_synthetic():
    text = (REPO_ROOT / "deploy" / "readiness-expectations.example.json").read_text()
    parsed = rd.parse_expectations(text, TAXONOMY)
    assert parsed["graphs"] and parsed["concepts"]
    iris = [e["iri"] for e in parsed["graphs"]] + [e["iri"] for e in parsed["concepts"]]
    assert all(iri.startswith("https://example.org/") for iri in iris)


# -- query construction ----------------------------------------------------

def test_queries_are_read_only_and_bounded():
    world = World().with_expectations()
    world.evaluate()
    assert len(world.queries) >= 8
    for query, timeout in world.queries:
        assert re.match(r"(PREFIX \S+ <[^>]+> )*(ASK|SELECT \(COUNT)", query), query
        assert not re.search(r"\b(INSERT|DELETE|DROP|CLEAR|LOAD|CREATE|COPY|MOVE|ADD|SERVICE)\b", query)
        assert 0 < timeout <= rd.QUERY_TIMEOUT_SECONDS
    counts = [query for query, _ in world.queries if query.startswith("SELECT")]
    # The LIMIT is inside the subquery, so the count cannot scan a whole graph.
    assert counts == ["SELECT (COUNT(*) AS ?n) WHERE { SELECT ?s WHERE { GRAPH <" + REGISTRY_A
                      + "> { ?s ?p ?o } } LIMIT 40 }"]


def test_label_is_escaped_as_a_literal():
    query = rd.concept_label_query(TAXONOMY, REGISTRY_A, 'a "quoted" \\ label')
    assert 'FILTER(STR(?label) = "a \\"quoted\\" \\\\ label")' in query
    with pytest.raises(ValueError):
        rd.concept_label_query(TAXONOMY, REGISTRY_A, "x" * 201)
    with pytest.raises(ValueError):
        rd.bounded_count_query(TAXONOMY, "5 } ; DROP ALL")


def test_compact_graph_rule_matches_the_query_code():
    import compact_results

    samples = [COMPACT, "http://universalevidence.com/graph/x", "https://example.org/graph/x",
               "https://universalevidence.com/g> }", "https://universalevidence.com/", "", "https://universalevidence.com/a b"]
    for sample in samples:
        try:
            compact_results.iri(sample)
            accepted = True
        except ValueError:
            accepted = False
        assert rd.valid_compact_graph(sample) == accepted, sample
    assert compact_results.select_query  # the probe below mirrors this module's ASK
    assert "c:Result; c:row ?row; c:study ?study" in rd.compact_results_query(COMPACT)


# -- registry drift --------------------------------------------------------

# Offline tools (loaders, publishers, review pipelines) that the API never imports.
OFFLINE_SCRIPTS = {
    "load_fuseki.py", "publish_crosswalks_to_r2.py", "organization_followups.py", "study_projects.py",
    "export_compact_results.py", "package_result_assets.py", "migrate_legacy_enrichment.py",
    "generate_dependency_notices.py", "generate_discovery.py", "fetch_isrctn.py", "refresh_sitemap.py",
    "report_result_semantics.py", "analyze_cache_measurements.py", "query_v2_canary.py",
    "local_query_concurrency_sweep.py", "live_api_concurrency_sweep.py", "rdf_store.py",
    "reviewed_snapshot.py", "iati_crosswalk.py", "result_crosswalk.py",
}
# Literals that are not fixed repository inputs: release-directory members,
# the manifest default (checked by check_versions) and a transaction sidecar.
NOT_REGISTRY_INPUTS = {"config.json", "manifest.json", "graph-versions.json", "transaction.json", "s.ttl"}


def test_every_data_file_named_by_runtime_code_is_classified():
    classified = {Path(p).name for p in
                  rd.REQUIRED_FILES + rd.FUSEKI_FALLBACK_FILES + rd.OPTIONAL_FILES}
    sources = [*sorted((REPO_ROOT / "api").rglob("*.py")),
               *(p for p in sorted((REPO_ROOT / "scripts").glob("*.py")) if p.name not in OFFLINE_SCRIPTS)]
    assert len(sources) > 20
    unclassified = {}
    for source in sources:
        if source.name in {"readiness.py"}:
            continue
        for name in re.findall(r"([A-Za-z0-9_-]+\.(?:ttl|json))['\"]", source.read_text()):
            if name not in classified and name not in NOT_REGISTRY_INPUTS:
                unclassified.setdefault(name, source.name)
    assert unclassified == {}, (
        "Classify these inputs in api/readiness.py (required, Fuseki fallback or optional): "
        f"{unclassified}")


def test_registry_paths_exist_or_are_deploy_time_inputs():
    for path in rd.REQUIRED_FILES:
        if "/crosswalks/" in path:
            continue
        assert (REPO_ROOT / path).is_file(), path
    # The IATI search crosswalk path is declared in the source registry.
    assert "vocabularies/crosswalks/iati-search.ttl" in (REPO_ROOT / "vocabularies/sources.ttl").read_text()


# -- caching gate ----------------------------------------------------------

def make_gate(reports, clock):
    calls = []

    def evaluator():
        calls.append(1)
        result = reports[min(len(calls), len(reports)) - 1]
        if isinstance(result, Exception):
            raise result
        return result

    return rd.ReadinessGate(evaluator, pass_ttl=15, fail_ttl=2, clock=lambda: clock[0]), calls


OK = rd.Report((rd.Check("a", rd.PASS, "ok"),))
BAD = rd.Report((rd.Check("a", rd.FAIL, "missing"),))


def test_pass_is_cached_briefly():
    clock = [0.0]
    gate, calls = make_gate([OK, BAD], clock)

    async def scenario():
        first = await gate.report()
        clock[0] = 14.9
        second = await gate.report()
        clock[0] = 15.1
        third = await gate.report()
        return first, second, third

    first, second, third = asyncio.run(scenario())
    assert first == (OK, False) and second == (OK, True)
    assert third == (BAD, False) and len(calls) == 2


def test_failure_is_not_cached_for_long():
    clock = [0.0]
    gate, calls = make_gate([BAD, OK], clock)

    async def scenario():
        first = await gate.report()
        clock[0] = 1.0
        second = await gate.report()
        clock[0] = 2.1
        third = await gate.report()
        return first, second, third

    first, second, third = asyncio.run(scenario())
    assert first == (BAD, False) and second == (BAD, True) and third == (OK, False)
    assert rd.FAIL_TTL_SECONDS <= 5 < rd.PASS_TTL_SECONDS <= 60


def test_concurrent_requests_share_one_evaluation():
    clock = [0.0]
    gate, calls = make_gate([OK], clock)

    async def scenario():
        return await asyncio.gather(*(gate.report() for _ in range(8)))

    results = asyncio.run(scenario())
    assert len(calls) == 1 and all(report is OK for report, _ in results)


def test_evaluator_crash_fails_closed():
    gate, _ = make_gate([RuntimeError("/synthetic/private/dir exploded")], [0.0])
    report, cached = asyncio.run(gate.report())
    assert not report.ready and not cached
    assert report.body() == {"status": "not_ready", "cached": False,
                             "checks": [{"name": "readiness", "status": "fail", "reason": "internal_error"}]}


def test_empty_report_is_not_ready():
    assert not rd.Report(()).ready


# -- route -----------------------------------------------------------------

client = TestClient(api_main.app)


def use_world(monkeypatch, world):
    gate = rd.ReadinessGate(lambda: world.evaluate())
    monkeypatch.setattr(ready_route, "gate", gate)


def test_ready_route_returns_200_and_documented_shape(monkeypatch):
    use_world(monkeypatch, World().with_expectations())
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"status", "cached", "checks"}
    assert body["status"] == "ready" and body["cached"] is False
    assert all(set(check) == {"name", "status", "reason"} for check in body["checks"])
    assert {check["status"] for check in body["checks"]} <= {"pass", "skipped"}
    assert client.get("/ready").json()["cached"] is True


def test_ready_route_returns_503_listing_the_failed_check(monkeypatch):
    world = World()
    del world.files["vocabularies/crosswalks/iati-search.ttl"]
    use_world(monkeypatch, world)
    response = client.get("/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert {"name": "file:vocabularies/crosswalks/iati-search.ttl", "status": "fail",
            "reason": "missing"} in body["checks"]


def test_ready_body_never_carries_values_paths_or_secrets(monkeypatch):
    world = World().with_expectations()
    world.env["UE_ENRICHMENT_TTL"] = "/synthetic/private/dir/enrichment.ttl"
    world.error = RuntimeError("boom at /synthetic/private/dir via http://synthetic-host.invalid:3030")
    use_world(monkeypatch, world)
    response = client.get("/ready")
    assert response.status_code == 503
    text = response.text
    for forbidden in ("/synthetic", "synthetic-secret-value", "synthetic-host", COMPACT, TAXONOMY,
                      REGISTRY_A, "Synthetic state", "boom", "a" * 64):
        assert forbidden not in text
    reason = re.compile(r"[a-z_]+")
    assert all(reason.fullmatch(check["reason"]) for check in response.json()["checks"])


def test_ready_is_separate_from_health_and_hidden_from_schema(monkeypatch):
    world = World()
    world.env.clear()
    use_world(monkeypatch, world)
    assert client.get("/ready").status_code == 503
    health = client.get("/health")
    assert health.status_code == 200 and health.json() == {"status": "ok"}
    assert "/ready" not in client.get("/openapi.json").json()["paths"]


def test_real_wiring_fails_closed_without_fuseki_and_keeps_paths_out(monkeypatch):
    """The production accessors, pointed at a closed local port."""
    monkeypatch.setenv("FUSEKI_URL", "http://127.0.0.1:9/ds/query")
    monkeypatch.delenv("UE_COMPACT_RESULTS_GRAPH", raising=False)
    monkeypatch.setattr(ready_route, "gate", rd.ReadinessGate(ready_route._evaluate))
    response = client.get("/ready")
    assert response.status_code == 503
    checks = {check["name"]: check for check in response.json()["checks"]}
    assert checks["fuseki:reachable"]["reason"] == "query_failed"
    assert checks["setting:UE_COMPACT_RESULTS_GRAPH"]["reason"] == "not_set"
    assert checks["file:vocabularies/states.ttl"]["status"] == "pass"
    assert str(REPO_ROOT) not in response.text and "127.0.0.1" not in response.text
