import importlib
import json
import sys
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace

import pytest
from rdflib import RDF, Graph, Literal, URIRef

importlib.import_module("scripts.query_v2")
routing = importlib.import_module("result_routing")
contracts = importlib.import_module("live_result_contracts")
export = importlib.import_module("export_compact_results")
cli = importlib.import_module("query_ctgov_results")
indicator_context = importlib.import_module("ctgov_indicator_context")
ctgov_results = importlib.import_module("ctgov_results")

NCT = "NCT99999991"
NCT2 = "NCT99999992"


# --- result_routing ---------------------------------------------------------------

@pytest.mark.parametrize("study,expected", [
    ({"hasResults": False}, True),
    ({"hasResults": False, "resultsSection": {}}, True),
    ({"hasResults": False, "resultsSection": {"x": 1}}, False),
    ({"hasResults": True}, False),
    ({"hasResults": None}, False),
    ({}, False),
    ({"resultsSection": None}, False),
])
def test_no_posted_results_needs_explicit_absence(study, expected):
    assert routing.no_posted_results(study) is expected


def evidence_setup(tmp_path, monkeypatch, studies, captured_at=None, **ref_extra):
    (tmp_path / "config").mkdir()
    monkeypatch.setattr(routing, "CONFIG", tmp_path / "config" / "result-sources.json")
    stamp = captured_at or datetime.now(timezone.utc).isoformat()
    raw = json.dumps({"captured_at": stamp, "studies": studies}).encode()
    (tmp_path / "capture.json").write_bytes(raw)
    ref = {"path": "capture.json", "sha256": sha256(raw).hexdigest(), **ref_extra}
    return {"api_fallback_evidence": ref}


def api_study(sid, **extra):
    return {"protocolSection": {"identificationModule": {"nctId": sid}}, **extra}


def test_fallback_ids_without_reference_is_empty():
    assert routing.fallback_ids({}) == set()
    assert routing.fallback_ids({"api_fallback_evidence": None}) == set()


def test_fallback_ids_returns_only_explicit_no_result_studies(tmp_path, monkeypatch):
    config = evidence_setup(tmp_path, monkeypatch, [
        api_study(NCT, hasResults=False), api_study(NCT2, hasResults=True)])
    assert routing.fallback_ids(config) == {NCT}


def test_fallback_ids_rejects_checksum_mismatch(tmp_path, monkeypatch):
    config = evidence_setup(tmp_path, monkeypatch, [api_study(NCT, hasResults=False)])
    config["api_fallback_evidence"]["sha256"] = "0" * 64
    assert routing.fallback_ids(config) == set()


def test_fallback_ids_rejects_path_outside_root(tmp_path, monkeypatch):
    config = evidence_setup(tmp_path, monkeypatch, [api_study(NCT, hasResults=False)])
    outside = tmp_path.parent / (tmp_path.name + "-outside.json")
    outside.write_bytes((tmp_path / "capture.json").read_bytes())
    config["api_fallback_evidence"]["path"] = "../" + outside.name
    assert routing.fallback_ids(config) == set()


def test_fallback_ids_missing_file_is_empty(tmp_path, monkeypatch):
    config = evidence_setup(tmp_path, monkeypatch, [])
    config["api_fallback_evidence"]["path"] = "absent.json"
    assert routing.fallback_ids(config) == set()


def test_fallback_ids_age_window(tmp_path, monkeypatch):
    old = (datetime.now(timezone.utc) - timedelta(seconds=100000)).isoformat()
    studies = [api_study(NCT, hasResults=False)]
    stale = evidence_setup(tmp_path, monkeypatch, studies, old)
    assert routing.fallback_ids(stale) == set()
    stale["api_fallback_evidence"]["max_age_seconds"] = 200000
    assert routing.fallback_ids(stale) == {NCT}


def test_fallback_ids_future_capture_is_rejected(tmp_path, monkeypatch):
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    config = evidence_setup(tmp_path, monkeypatch, [api_study(NCT, hasResults=False)], future)
    assert routing.fallback_ids(config) == set()


def test_fallback_ids_naive_timestamp_is_rejected(tmp_path, monkeypatch):
    naive = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    config = evidence_setup(tmp_path, monkeypatch, [api_study(NCT, hasResults=False)], naive)
    assert routing.fallback_ids(config) == set()


def test_fallback_ids_malformed_capture_is_empty(tmp_path, monkeypatch):
    config = evidence_setup(tmp_path, monkeypatch, [{"hasResults": False}])
    assert routing.fallback_ids(config) == set()
    raw = b"not json"
    (tmp_path / "capture.json").write_bytes(raw)
    config["api_fallback_evidence"]["sha256"] = sha256(raw).hexdigest()
    assert routing.fallback_ids(config) == set()


def test_fallback_ids_reference_without_path_raises_keyerror(tmp_path, monkeypatch):
    # Pinned oddity: a reference lacking "path" escapes the fail-closed handler.
    config = evidence_setup(tmp_path, monkeypatch, [])
    del config["api_fallback_evidence"]["path"]
    with pytest.raises(KeyError):
        routing.fallback_ids(config)


def test_enrichment_result_lane_ignores_config_argument(tmp_path, monkeypatch):
    sources = {"sources": {"isrctn": {"results_lane": "local-result-extraction"},
                           "aea": {"results_lane": "other-lane"}}}
    (tmp_path / "result-sources.json").write_text(json.dumps(sources))
    monkeypatch.setattr(routing, "CONFIG", tmp_path / "result-sources.json")
    assert routing.enrichment_result_lane({"source": "ISRCTN"}, {"sources": {}}) == "local-result-extraction"
    assert routing.enrichment_result_lane({"source": "AEA"}, None) == "other-lane"
    assert routing.enrichment_result_lane({"source": "Unlisted"}, None) == "unresolved"


def test_enrichment_result_lane_rechecks_api_evidence(tmp_path, monkeypatch):
    sources = {"sources": {"ctgov": {"results_lane": "api-result-mapping"}},
               "api_fallback_evidence": None}
    (tmp_path / "result-sources.json").write_text(json.dumps(sources))
    monkeypatch.setattr(routing, "CONFIG", tmp_path / "result-sources.json")
    payload = {"source": "CT.gov", "study_id": NCT, "api_result_checks": {NCT: True}}
    assert routing.enrichment_result_lane(payload, {}) == "local-result-extraction"
    payload["api_result_checks"] = {NCT: False}
    assert routing.enrichment_result_lane(payload, {}) == "api-result-mapping"


# --- live_result_contracts --------------------------------------------------------

def contract_study():
    return {"protocolSection": {"identificationModule": {"nctId": NCT}}}


def contract_outcome():
    return {"title": "Height-for-age z-score", "unitOfMeasure": "z-score", "classes": []}


@pytest.fixture
def rules_file(tmp_path, monkeypatch):
    monkeypatch.setattr(contracts.identity, "ROOT", tmp_path)
    path = tmp_path / "vocabularies" / "crosswalks" / "ctgov-results-rules.ttl"
    path.parent.mkdir(parents=True)
    contracts._load.cache_clear()
    yield path
    contracts._load.cache_clear()


def test_load_returns_outcomes_of_first_signature_path(monkeypatch):
    seen = []
    monkeypatch.setattr(contracts, "load_rules", lambda p: seen.append(p) or {"outcomes": ["a", "b"]})
    contracts._load.cache_clear()
    try:
        assert contracts._load((("/x/rules.ttl", 1, 2),)) == ["a", "b"]
        assert contracts._load((("/x/rules.ttl", 1, 2),)) == ["a", "b"]
    finally:
        contracts._load.cache_clear()
    assert seen == ["/x/rules.ttl"]


def test_context_contract_without_rules_file_is_empty(rules_file):
    assert contracts.context_contract(contract_study(), contract_outcome()) == {}


def configured(rules_file, monkeypatch, entries):
    rules_file.write_text("# placeholder\n")
    monkeypatch.setattr(contracts, "load_rules", lambda p: {"outcomes": entries})


def rule_entry(study, outcome, contract, fingerprint=None):
    return {"key": indicator_context.indicator_key(NCT, outcome), "live_context": contract,
            "context_sha256": fingerprint or ctgov_results.digest(ctgov_results.semantic_context(study, outcome))}


def test_context_contract_returns_single_matching_contract(rules_file, monkeypatch):
    study, outcome = contract_study(), contract_outcome()
    contract = {"arm_kind": "arm_level"}
    other = {"key": indicator_context.indicator_key(NCT2, outcome), "live_context": {"x": 1},
             "context_sha256": "0"}
    configured(rules_file, monkeypatch, [other, rule_entry(study, outcome, contract)])
    assert contracts.context_contract(study, outcome) == contract


def test_context_contract_matches_class_scoped_entries_through_parent_key(rules_file, monkeypatch):
    study = contract_study()
    outcome = {"title": "T", "classes": [{"title": "Baseline", "categories": [{"title": ""}]}]}
    scoped = indicator_context.indicator_key(NCT, outcome, 0, 0)
    entry = {"key": scoped, "live_context": {"arm_kind": "arm_level"},
             "context_sha256": ctgov_results.digest(ctgov_results.semantic_context(study, outcome))}
    configured(rules_file, monkeypatch, [entry])
    assert contracts.context_contract(study, outcome) == {"arm_kind": "arm_level"}


def test_context_contract_requires_matching_fingerprint(rules_file, monkeypatch):
    study, outcome = contract_study(), contract_outcome()
    configured(rules_file, monkeypatch, [rule_entry(study, outcome, {"a": 1}, fingerprint="stale")])
    assert contracts.context_contract(study, outcome) == {}


def test_context_contract_without_live_context_or_match_is_empty(rules_file, monkeypatch):
    study, outcome = contract_study(), contract_outcome()
    entry = rule_entry(study, outcome, None)
    configured(rules_file, monkeypatch, [entry])
    assert contracts.context_contract(study, outcome) == {}


def test_context_contract_conflicting_contracts_are_empty(rules_file, monkeypatch):
    study, outcome = contract_study(), contract_outcome()
    configured(rules_file, monkeypatch, [rule_entry(study, outcome, {"a": 1}),
                                         rule_entry(study, outcome, {"a": 2})])
    assert contracts.context_contract(study, outcome) == {}


def test_context_contract_identical_duplicates_collapse(rules_file, monkeypatch):
    study, outcome = contract_study(), contract_outcome()
    configured(rules_file, monkeypatch, [rule_entry(study, outcome, {"a": 1}),
                                         rule_entry(study, outcome, {"a": 1})])
    assert contracts.context_contract(study, outcome) == {"a": 1}


# --- export_compact_results.build -------------------------------------------------

TAXONOMY_TTL = """
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<https://example.invalid/i/Child> skos:broader <https://example.invalid/i/Parent> ;
    skos:prefLabel "Child label" .
<https://example.invalid/i/Parent> skos:broader <https://example.invalid/i/Root> .
<https://example.invalid/i/Root> skos:broader <https://example.invalid/i/Child> .
"""
STUDY = "https://universalevidence.com/studies/ctgov/" + NCT
CHILD = "https://example.invalid/i/Child"


def export_row(**mapping):
    summary = {"tested": [CHILD], "comparator": ["https://example.invalid/i/Control"], "package": True,
               "estimand": "pairwise", **mapping}
    return {"measurement": STUDY + "/m1", "study": STUDY, "indicator": "https://example.invalid/ind/HAZ",
            "indicator_label": "HAZ", "value": "0.25", "unit": "z-score", "comparison": {},
            "timing": "6 months", "uncertainty": {}, "subgroup": None, "summary_mapping": summary,
            "citations": [{"url": "https://example.invalid/paper"}, {"url": "http://example.invalid/insecure"}, {}],
            "clear_direction": "increase", "direction_sign": "1", "extra_field": "dropped"}


def taxonomy():
    return Graph().parse(data=TAXONOMY_TTL, format="turtle")


def test_build_emits_result_and_study_triples():
    data = {"rows": [export_row()], "studies": {STUDY: {"registry_records": [
        {"source": "CT.gov", "record_id": NCT}]}}}
    g = export.build(data, taxonomy())
    C = export.C
    rid = URIRef(STUDY + "/m1")
    assert set(g.objects(rid, RDF.type)) == {C.Result}
    assert set(g.objects(rid, C.value)) == {Literal(0.25)}
    assert set(g.objects(rid, C.package)) == {Literal(True)}
    assert set(g.objects(rid, C.state)) == {export.STATE}
    assert set(g.objects(rid, C.intervention)) == {URIRef(CHILD)}
    assert set(g.objects(rid, C.comparator)) == {URIRef("https://example.invalid/i/Control")}
    assert set(g.objects(rid, C.source)) == {URIRef("https://example.invalid/paper")}
    assert set(g.objects(URIRef(STUDY), C.registryIdentifier)) == {Literal("CT.gov:" + NCT)}
    assert set(g.objects(URIRef(STUDY), C.metadata)) == {
        Literal('{"registry_records":[{"source":"CT.gov","record_id":"' + NCT + '"}]}')}


def test_build_matches_every_ancestor_even_through_cycles():
    data = {"rows": [export_row()], "studies": {STUDY: {}}}
    g = export.build(data, taxonomy())
    matched = set(g.objects(URIRef(STUDY + "/m1"), export.C.matchesIntervention))
    assert matched == {URIRef("https://example.invalid/i/" + n) for n in ("Child", "Parent", "Root")}


def test_build_row_keeps_only_listed_fields_and_labels():
    data = {"rows": [export_row()], "studies": {STUDY: {}}}
    g = export.build(data, taxonomy())
    stored = json.loads(str(next(g.objects(URIRef(STUDY + "/m1"), export.C.row))))
    assert "extra_field" not in stored
    assert stored["intervention_labels"] == {CHILD: "Child label"}


def test_build_label_falls_back_to_uri_tail():
    row = export_row(tested=["https://example.invalid/i/Unlabelled"])
    g = export.build({"rows": [row], "studies": {STUDY: {}}}, taxonomy())
    stored = json.loads(str(next(g.objects(URIRef(STUDY + "/m1"), export.C.row))))
    assert stored["intervention_labels"] == {"https://example.invalid/i/Unlabelled": "Unlabelled"}


@pytest.mark.parametrize("mapping", [
    {"selected": False}, {"tested": []}, {"estimand": "association"}, {"estimand": "interaction"}])
def test_build_skips_unselected_untested_and_non_effect_rows(mapping):
    g = export.build({"rows": [export_row(**mapping)], "studies": {STUDY: {}}}, taxonomy())
    assert len(g) == 0


def test_build_requires_verified_study_metadata():
    with pytest.raises(ValueError, match="Missing verified study metadata"):
        export.build({"rows": [export_row()], "studies": {}}, taxonomy())


def test_build_comparator_and_citations_optional():
    row = export_row()
    del row["summary_mapping"]["comparator"]
    del row["citations"]
    g = export.build({"rows": [row], "studies": {STUDY: {}}}, taxonomy())
    rid = URIRef(STUDY + "/m1")
    assert list(g.objects(rid, export.C.comparator)) == []
    assert list(g.objects(rid, export.C.source)) == []


# --- query_ctgov_results.main -----------------------------------------------------

def fake_result(failures=()):
    class FakeGraph:
        def serialize(self, format):
            return "turtle-for-" + format
    return {"graph": FakeGraph(), "failures": list(failures), "coverage": [],
            "responses": [SimpleNamespace(url="https://example.invalid/api/" + NCT,
                                          sha256="abc", retrieved_at="2026-01-01T00:00:00+00:00")]}


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    for name in ("crosswalk.ttl", "tax1.ttl", "tax2.ttl"):
        (tmp_path / name).write_text("@prefix ex: <https://example.invalid/> . ex:a ex:b ex:c .\n")
    calls = {}
    monkeypatch.setattr(cli, "load_rules", lambda p: calls.setdefault("rules", str(p)) and {"rules": True})

    def fake_query(ids, crosswalk, tax, rules):
        calls.update(ids=ids, crosswalk=len(crosswalk), taxonomy=len(tax), rule_data=rules)
        return calls["result"]
    monkeypatch.setattr(cli, "query_studies", fake_query)

    def run(*extra):
        argv = ["prog", NCT, NCT2, "--crosswalk", str(tmp_path / "crosswalk.ttl"),
                "--taxonomy", str(tmp_path / "tax1.ttl"), "--taxonomy", str(tmp_path / "tax2.ttl"),
                "--rules", str(tmp_path / "rules.ttl"), *extra]
        monkeypatch.setattr(sys, "argv", argv)
        cli.main()
    return run, calls


def test_main_prints_json_summary_without_graph(cli_env, capsys):
    run, calls = cli_env
    calls["result"] = fake_result()
    run()
    out = json.loads(capsys.readouterr().out)
    assert out == {"failures": [], "coverage": [], "sources": [
        {"url": "https://example.invalid/api/" + NCT, "sha256": "abc",
         "retrieved_at": "2026-01-01T00:00:00+00:00"}]}
    assert (calls["ids"], calls["crosswalk"], calls["taxonomy"], calls["rule_data"]) == (
        [NCT, NCT2], 1, 1, {"rules": True})


def test_main_turtle_format_prints_serialized_graph(cli_env, capsys):
    run, calls = cli_env
    calls["result"] = fake_result()
    run("--format", "turtle")
    assert capsys.readouterr().out == "turtle-for-turtle\n"


def test_main_exits_two_when_failures_reported(cli_env, capsys):
    run, calls = cli_env
    calls["result"] = fake_result([{"study": NCT, "stage": "fetch", "reason": "boom"}])
    with pytest.raises(SystemExit) as stop:
        run()
    assert stop.value.code == 2
    assert json.loads(capsys.readouterr().out)["failures"] == [{"study": NCT, "stage": "fetch", "reason": "boom"}]


def test_main_rejects_unknown_format(cli_env):
    run, calls = cli_env
    with pytest.raises(SystemExit) as stop:
        run("--format", "xml")
    assert stop.value.code == 2


def test_fallback_ids_capture_taken_at_this_instant_is_accepted(tmp_path, monkeypatch):
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(routing, "datetime", FixedClock)
    config = evidence_setup(tmp_path, monkeypatch, [api_study(NCT, hasResults=False)], now.isoformat())
    assert routing.fallback_ids(config) == {NCT}
    config["api_fallback_evidence"]["max_age_seconds"] = 0
    assert routing.fallback_ids(config) == {NCT}
    (tmp_path / "later").mkdir()
    ahead = evidence_setup(tmp_path / "later", monkeypatch, [api_study(NCT, hasResults=False)],
                           (now + timedelta(microseconds=1)).isoformat())
    assert routing.fallback_ids(ahead) == set()
