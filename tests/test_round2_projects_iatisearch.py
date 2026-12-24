"""Direct tests for iati_search: SearchCrosswalk, select_projects, projects_rdf and ProjectSearch."""
import asyncio
import copy
import importlib
import json

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import DCTERMS, RDF, RDFS

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
kit = importlib.import_module("round2_projects_iatikit")
actors = importlib.import_module("scripts.iati_actors")
search = importlib.import_module("scripts.iati_search")
PROV = actors.PROV
NOW = "2026-06-01T00:00:00+00:00"
ONE = "oral supplements"
CROSSWALK = "https://example.invalid/search/"


@pytest.fixture(autouse=True)
def fresh_taxonomy():
    actors.taxonomy.cache_clear()
    yield
    actors.taxonomy.cache_clear()


def build(tmp_path, monkeypatch, entries=None, sources=None):
    root = kit.lab(tmp_path, monkeypatch, **({"sources": sources} if sources else {}))
    path = tmp_path / "search.ttl"
    path.write_text(entries if entries is not None else kit.SEARCH)
    return search.SearchCrosswalk(root / "vocabularies/sources.ttl", path)


@pytest.fixture
def book(tmp_path, monkeypatch):
    return build(tmp_path, monkeypatch)


def test_construction_pins_rules_phrases_and_bindings(book):
    binds = [{"field": "description_narrative", "id": kit.IQ + "description",
              "source": "description"},
             {"field": "title_narrative", "id": kit.IQ + "title",
              "source": "title"}]
    assert book.rules == {
        ("state", kit.STATE): {"concept": kit.STATE, "entry": CROSSWALK + "state", "bindings": binds,
                               "phrases": ["stunted growth", "stunting"]},
        ("intervention", kit.INTERVENTION): {"concept": kit.INTERVENTION, "entry": CROSSWALK + "intervention",
                                             "bindings": binds, "phrases": [ONE]}}
    assert book.candidate_review is False


def test_construction_version_hashes_both_files_with_a_suffix(tmp_path, monkeypatch):
    import hashlib
    book = build(tmp_path, monkeypatch)
    body = (tmp_path / "vocabularies/sources.ttl").read_bytes() + (tmp_path / "search.ttl").read_bytes()
    assert book.version == hashlib.sha256(body + b"iati-search-mentions-1").hexdigest()


def test_construction_skips_unapproved_entries_unvalidated(tmp_path, monkeypatch):
    draft = kit.search_entry("draft", status="candidate", phrases=(), bindings=()).replace("iq:axis", "iq:other")
    book = build(tmp_path, monkeypatch, kit.SEARCH + draft)
    assert len(book.rules) == 2


def test_construction_defaults_to_the_repository_sources_when_not_given(monkeypatch):
    seen = []

    class Reader:
        def parse(self, source):
            seen.append(source)
            raise RuntimeError("stop")
    monkeypatch.setattr(search, "Graph", Reader)
    with pytest.raises(RuntimeError, match="^stop$"):
        search.SearchCrosswalk()
    assert [str(p) for p in seen] == [str(search.ROOT / "vocabularies/sources.ttl")]


def failing(tmp_path, monkeypatch, entries, message, sources=None):
    with pytest.raises(ValueError, match="^" + message + "$"):
        build(tmp_path, monkeypatch, kit.PREFIXES + entries, sources)


ENTRY_ERRORS = [
    (kit.search_entry(axis="other"), "Unsupported axis"),
    (kit.search_entry(kind="exact"), "Only reviewed narrative mention mappings are enabled"),
    (kit.search_entry(phrases=()), "Invalid bounded phrases"),
    (kit.search_entry(phrases=('""',)), "Invalid bounded phrases"),
    (kit.search_entry(phrases=('"' + "x" * 121 + '"',)), "Invalid bounded phrases"),
    (kit.search_entry(phrases=tuple(f'"p{n}"' for n in range(31))), "Invalid bounded phrases"),
    (kit.search_entry(bindings=()), "Missing source binding"),
    (kit.search_entry(bindings=("iq:tag",)), "Code bindings are metadata only until a code crosswalk is reviewed"),
    (kit.search_entry(bindings=("<https://example.invalid/unknown>",)), "Binding does not support axis"),
    (kit.search_entry(axis="intervention", concept=kit.INTERVENTION, bindings=("iq:tag",)),
     "Binding does not support axis"),
    (kit.search_entry(name="a") + kit.search_entry(name="b"), "Duplicate concept mapping"),
    (kit.search_entry().replace('dcterms:creator "reviewer" ;', ""),
     "Expected one source/crosswalk value: http://purl.org/dc/terms/creator"),
]


@pytest.mark.parametrize("entries,message", ENTRY_ERRORS)
def test_construction_rejects_invalid_entries(tmp_path, monkeypatch, entries, message):
    failing(tmp_path, monkeypatch, entries, message)


def test_construction_rejects_concepts_missing_from_the_taxonomy(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        build(tmp_path, monkeypatch, kit.PREFIXES + kit.search_entry(concept=kit.BASE + "states/Missing"))


@pytest.mark.parametrize("change,message", [
    (("api.iatistandard.org", "api.example.invalid"), "Unsupported IATI transport endpoint"),
    (('iq:searchCrosswalk "vocabularies/crosswalks/search.ttl"', 'iq:searchCrosswalk "../outside.ttl"'),
     "Invalid crosswalk path"),
    (('iq:queryField "title_narrative"', 'iq:queryField "Bad Field"'), "Unsupported narrative binding"),
    (('ue:sourceField "title"', 'ue:sourceField "sector"'), "Unsupported narrative binding"),
])
def test_construction_rejects_invalid_registries(tmp_path, monkeypatch, change, message):
    failing(tmp_path, monkeypatch, kit.search_entry(bindings=("iq:title",)), message, kit.SOURCES.replace(*change))


def test_get_query_and_missing_lookups(book):
    rule = book.get("state", kit.STATE)
    assert rule is book.rules["state", kit.STATE]
    assert book.get("intervention", kit.STATE) is None
    assert book.get("state", "") is None
    assert book.query(rule) == ('(description_narrative:"stunted growth" OR description_narrative:"stunting" '
                                'OR title_narrative:"stunted growth" OR title_narrative:"stunting")')


def test_query_escapes_quotes_in_phrases(book):
    rule = {"bindings": [{"field": "title_narrative"}], "phrases": ['a"b\\c']}
    assert book.query(rule) == '(title_narrative:"a\\"b\\\\c")'


def raw_text(*texts, source="description"):
    return {source: [{"narrative": [{"text()": t} for t in texts]}]}


def test_support_reports_each_matched_phrase_with_its_location(book):
    rule = book.rules["state", kit.STATE]
    text = "Reducing STUNTING and stunted growth"
    found = book.support(raw_text(text), rule)
    binding = rule["bindings"][0]["id"]
    assert found == [
        {"kind": "mention", "concept": kit.STATE, "crosswalk": CROSSWALK + "state", "binding": binding,
         "path": ["description", 0, "narrative", 0, "text()"], "phrase": phrase, "text": text,
         "excerpt_start": 0, "excerpt_end": len(text)} for phrase in ("stunted growth", "stunting")]


def test_support_windows_long_text_around_the_match(book):
    rule = book.rules["intervention", kit.INTERVENTION]
    text = "x " * 150 + "oral supplements" + " y" * 150
    (found,) = book.support(raw_text(text), rule)
    assert (found["excerpt_start"], found["excerpt_end"]) == (140, 536)
    assert found["text"] == text[140:536]


def test_support_reads_only_declared_fields_and_valid_text(book):
    rule = book.rules["intervention", kit.INTERVENTION]
    assert book.support({"sector": [{"narrative": [{"text()": ONE}]}]}, rule) == []
    assert book.support(raw_text(5, None, ["oral supplements"], "no match"), rule) == []
    assert book.support({"title": [{"narrative": [{}]}], "description": [{}]}, rule) == []
    assert book.support(raw_text("pre" + ONE + "post"), rule) == []


def test_support_collects_title_and_description_in_binding_order(book):
    rule = book.rules["intervention", kit.INTERVENTION]
    raw = {**raw_text(ONE), **raw_text(ONE, ONE, source="title")}
    found = book.support(raw, rule)
    assert [(f["path"][0], f["path"][3]) for f in found] == [("description", 0), ("title", 0), ("title", 1)]


def test_support_returns_at_most_twelve_items(book):
    rule = book.rules["intervention", kit.INTERVENTION]
    found = book.support(raw_text(*[f"{ONE} {n}" for n in range(15)]), rule)
    assert [f["path"][3] for f in found] == list(range(12))


def make_item(doc, state=True, intervention=True):
    item = search.activity(doc, NOW, None, None)
    raw = doc["iati_json"]["iati-activity"][0]
    support = {"kind": "mention", "concept": kit.STATE, "crosswalk": CROSSWALK + "state", "binding": "b",
               "path": ["description", 0, "narrative", 0, "text()"], "phrase": "stunting", "text": "t",
               "excerpt_start": 0, "excerpt_end": 1}
    item["matches"] = {"state": {"support": [support] if state else []},
                       "intervention": {"support": [{**support, "crosswalk": CROSSWALK + "intervention"}]
                                        if intervention else []}}
    return item, raw


def items(*docs, **flags):
    return [make_item(d, **flags)[0] for d in docs]


def test_select_projects_builds_a_project_with_participants_and_reporters():
    (project,), excluded = search.select_projects(items(kit.activity_doc()))
    assert excluded == []
    assert project["participants"] == [{"names": ["Example Implementer"], "ref": "XM-ORG-1",
                                        "organization": actors.org_uri("XM-ORG-1"), "role": "implementing",
                                        "identity_status": "identified"}]
    assert project["reporting_organizations"] == [{"names": ["Example Publisher"], "ref": "XM-PUB-1"}]
    assert (project["id"], project["title"], project["freshness"]["status"]) == ("activity-a", "Nutrition project",
                                                                                   "consistent-current")


def test_select_projects_excludes_ended_and_unsupported_activities():
    ended = kit.activity_doc("ended-1")
    ended["iati_json"]["iati-activity"][0]["activity-status"] = [{"@code": "4"}]
    unsupported = items(kit.activity_doc("no-state"), state=False)
    projects, excluded = search.select_projects(items(ended) + unsupported + items(kit.activity_doc("kept")))
    assert [p["id"] for p in projects] == ["kept"]
    assert excluded == [{"activity": "ended-1", "reason": "ended"},
                        {"activity": "no-state", "reason": "search-terms-not-found-in-returned-fields"}]


def test_select_projects_ended_snapshot_removes_every_report_of_that_activity():
    ended = kit.activity_doc("same")
    ended["iati_json"]["iati-activity"][0]["activity-status"] = [{"@code": "4"}]
    projects, excluded = search.select_projects(items(kit.activity_doc("same"), ended))
    assert projects == []
    assert excluded == [{"activity": "same", "reason": "ended"}] * 2


def test_select_projects_filters_withheld_and_nameless_participants():
    doc = kit.activity_doc()
    extra = [{"@ref": "", "@role": "4", "narrative": [{"text()": "Unnamed Partner"}]},
             {"@ref": "", "@role": "1", "narrative": [{"text()": "Withheld"}]},
             {"@ref": "", "@role": "2"}]
    doc["iati_json"]["iati-activity"][0]["participating-org"] += extra
    (project,), _ = search.select_projects(items(doc))
    assert sorted(p["names"][0] for p in project["participants"] if p["names"]) == ["Example Implementer",
                                                                                  "Unnamed Partner"]
    unresolved = [p for p in project["participants"] if p["names"] == ["Unnamed Partner"]]
    assert unresolved == [{"names": ["Unnamed Partner"], "ref": None, "organization": None,
                           "role": "implementing", "identity_status": "unresolved"}]


def test_select_projects_flags_conflicting_reports_and_keeps_the_lowest_fingerprint():
    first, second = kit.activity_doc("dup"), kit.activity_doc("dup", text="Different oral supplements text.")
    built = items(first, second)
    (project,), _ = search.select_projects(built)
    assert project["source_fingerprint"] == min(i["fingerprint"] for i in built)
    assert project["freshness"]["status"] == "unverified"
    assert project["freshness"]["issues"] == ["conflicting-source-reports"]


def test_select_projects_keeps_identical_reports_as_one_project():
    (project,), excluded = search.select_projects(items(kit.activity_doc("dup", updated=NOW), kit.activity_doc("dup", updated=NOW)))
    assert (project["freshness"]["status"], excluded) == ("consistent-current", [])


def test_select_projects_sorts_current_first_then_by_id():
    stale = kit.activity_doc("a-stale")
    stale["iati_json"]["iati-activity"][0]["activity-date"] = [{"@type": "2", "@iso-date": "2025-01-01"}]
    projects, _ = search.select_projects(items(kit.activity_doc("c-one"), stale, kit.activity_doc("b-two")))
    assert [(p["id"], p["freshness"]["status"] == "consistent-current") for p in projects] == [
        ("b-two", True), ("c-one", True), ("a-stale", False)]


def project_for_rdf(**changes):
    (project,), _ = search.select_projects(items(kit.activity_doc()))
    return {**copy.deepcopy(project), **changes}


def test_projects_rdf_describes_activity_snapshot_and_associations():
    project = project_for_rdf()
    graph = Graph().parse(data=search.projects_rdf([project], "v1"), format="turtle")
    act = URIRef(project["uri"])
    snap = URIRef(project["uri"] + "/live/" + project["source_fingerprint"])
    assert set(graph.objects(act, DCTERMS.title)) == {Literal("Nutrition project")}
    assert set(graph.objects(snap, PROV.wasDerivedFrom)) == {URIRef(project["source_url"])}
    roles = {str(graph.value(a, PROV.hadRole)) for a in graph.objects(snap, PROV.qualifiedAssociation)}
    assert roles == {actors.ACTIVITIES + "roles/reporting", actors.ACTIVITIES + "roles/implementing"}
    org = URIRef(actors.org_uri("XM-ORG-1"))
    assert (org, RDF.type, PROV.Organization) in graph
    assert set(graph.objects(org, RDFS.label)) == {Literal("Example Implementer")}
    assert set(graph.objects(org, DCTERMS.identifier)) == {Literal("XM-ORG-1")}


def test_projects_rdf_records_each_support_with_the_mapping_version():
    project = project_for_rdf()
    graph = Graph().parse(data=search.projects_rdf([project], "v-test"), format="turtle")
    versions = {str(o) for o in graph.objects(None, DCTERMS.hasVersion)}
    assert versions == {"v-test"}
    refs = {str(o) for o in graph.objects(None, DCTERMS.references) if str(o).startswith(CROSSWALK)}
    assert refs == {CROSSWALK + "state", CROSSWALK + "intervention"}
    described = [json.loads(str(o)) for o in graph.objects(None, DCTERMS.description)]
    assert sorted(d["crosswalk"] for d in described) == [CROSSWALK + "intervention", CROSSWALK + "state"]


def test_projects_rdf_keeps_unidentified_parties_as_source_mentions():
    anonymous = {"names": ["Nameless Partner"], "ref": None, "organization": None, "role": "funding",
                 "identity_status": "unresolved"}
    project = project_for_rdf(participants=[anonymous], reporting_organizations=[])
    graph = Graph().parse(data=search.projects_rdf([project], "v1"), format="turtle")
    (assoc,) = graph.subjects(RDF.type, PROV.Association)
    assert graph.value(assoc, PROV.agent) is None
    (mention,) = graph.objects(assoc, DCTERMS.references)
    assert set(graph.objects(mention, RDFS.label)) == {Literal("Nameless Partner")}
    assert (mention, RDF.type, PROV.Organization) not in graph


def test_projects_rdf_of_nothing_is_empty_turtle_prefixes_only():
    assert [ln for ln in search.projects_rdf([], "v").splitlines() if ln and not ln.startswith("@prefix")] == []


def test_project_search_uses_the_repository_crosswalk_when_none_is_given(monkeypatch):
    marker = type("Rules", (), {"version": "v-marker"})()
    monkeypatch.setattr(search, "SearchCrosswalk", lambda: marker)
    assert search.ProjectSearch().rules is marker
    given = type("Rules", (), {"version": "v-given"})()
    sentinel = object()
    built = search.ProjectSearch(given, sentinel, None, deadline=3)
    assert (built.rules, built.fetcher, built.deadline) == (given, sentinel, 3)


def test_envelope_adds_project_fields_to_the_base_shape(book):
    result = search.ProjectSearch(book).envelope(kit.STATE, "", "error", errors=["boom"])
    assert (result["mode"], result["projects"], result["returned_project_count"],
            result["matched_project_count"]) == ("project-mentions", [], 0, 0)
    assert (result["status"], result["errors"], result["missing_dimensions"]) == ("error", ["boom"], ["intervention"])
    assert (result["mapping_version"], result["rdf"], result["cache"]) == (book.version, "", "miss")


class Recorder:
    def __init__(self, payload=None, error=None):
        self.queries, self.payload, self.error = [], payload, error

    async def __call__(self, q):
        self.queries.append(q)
        if self.error:
            raise self.error
        return self.payload


def run(book, fetcher, state=kit.STATE, intervention=kit.INTERVENTION, **kwargs):
    return asyncio.run(search.ProjectSearch(book, fetcher, **kwargs).execute(state, intervention, ""))


def test_execute_combines_both_axes_in_one_query_and_returns_projects(book):
    fetcher = Recorder(kit.page([kit.activity_doc()]))
    result = run(book, fetcher)
    expected = book.query(book.rules["state", kit.STATE]) + " AND " + book.query(book.rules["intervention", kit.INTERVENTION])
    assert fetcher.queries == [expected]
    assert result["status"] == "ok"
    assert result["coverage"]["queries"] == [{"kind": "primary", "query": expected, "rows": 50, "returned": 1,
                                              "status": "ok", "total": 1, "truncated": False}]
    assert [p["id"] for p in result["projects"]] == ["activity-a"]
    assert (result["returned_project_count"], result["matched_project_count"], result["errors"]) == (1, 1, [])
    assert result["coverage"]["examined"] == 1 and result["coverage"]["project_limit_reached"] is False
    assert sorted(result["projects"][0]["matches"]) == ["intervention", "state"]
    again = search.projects_rdf(result["projects"], book.version)
    assert isomorphic(Graph().parse(data=result["rdf"], format="turtle"), Graph().parse(data=again, format="turtle"))


def test_execute_with_one_axis_queries_only_that_axis(book):
    fetcher = Recorder(kit.page([kit.activity_doc()]))
    result = run(book, fetcher, intervention="")
    assert fetcher.queries == [book.query(book.rules["state", kit.STATE])]
    assert sorted(result["projects"][0]["matches"]) == ["state"]
    assert result["missing_dimensions"] == ["intervention"]


def test_execute_reports_unmapped_and_empty_requests_without_fetching(book):
    fetcher = Recorder(kit.page([]))
    assert run(book, fetcher, state="https://example.invalid/unmapped")["status"] == "missing-mappings"
    assert run(book, fetcher, state="", intervention="https://example.invalid/unmapped")["status"] == "missing-mappings"
    result = run(book, fetcher, state="", intervention="")
    assert (result["status"], result["coverage"]["queries"]) == ("missing-context", [])
    assert fetcher.queries == []


def test_execute_status_empty_when_the_source_returns_nothing(book):
    result = run(book, Recorder(kit.page([])))
    assert (result["status"], result["projects"], result["errors"]) == ("empty", [], [])


def test_execute_status_insufficient_when_text_does_not_contain_the_terms(book):
    result = run(book, Recorder(kit.page([kit.activity_doc(text="Unrelated words only.")])))
    assert result["status"] == "insufficient-matches"
    assert result["excluded"] == [{"activity": "activity-a", "reason": "search-terms-not-found-in-returned-fields"}]


def test_execute_records_invalid_activities_and_keeps_good_ones(book):
    broken = {"iati_json": {"iati-activity": []}}
    result = run(book, Recorder(kit.page([broken, kit.activity_doc(), {}])))
    assert result["status"] == "partial"
    assert result["errors"] == ["invalid-activity", "invalid-activity"]
    assert (result["coverage"]["examined"], result["returned_project_count"]) == (3, 1)


def test_execute_accepts_nested_json_given_as_text(book):
    doc = kit.activity_doc()
    doc["iati_json"] = json.dumps(doc["iati_json"])
    assert [p["id"] for p in run(book, Recorder(kit.page([doc])))["projects"]] == ["activity-a"]


def test_execute_caps_the_returned_projects_at_five(book):
    docs = [kit.activity_doc(f"activity-{n}") for n in range(7)]
    result = run(book, Recorder(kit.page(docs)))
    assert [p["id"] for p in result["projects"]] == [f"activity-{n}" for n in range(5)]
    assert (result["returned_project_count"], result["matched_project_count"]) == (5, 7)
    assert result["coverage"]["project_limit_reached"] is True


@pytest.mark.parametrize("count,reached", [(5, False), (6, True)])
def test_execute_flags_the_project_limit_only_above_five(book, count, reached):
    docs = [kit.activity_doc(f"activity-{n}") for n in range(count)]
    result = run(book, Recorder(kit.page(docs)))
    assert (result["coverage"]["project_limit_reached"], result["returned_project_count"]) == (reached, 5)


def test_execute_marks_truncated_source_pages(book):
    result = run(book, Recorder(kit.page([kit.activity_doc()], total=80)))
    assert result["coverage"]["truncated"] is True
    assert result["coverage"]["queries"][0]["total"] == 80 and result["coverage"]["queries"][0]["truncated"] is True


@pytest.mark.parametrize("error,message", [(search.SourceError("source-http-500"), "source-http-500"),
                                           (TimeoutError(), "endpoint-deadline"),
                                           (OSError("disk"), "source-or-limiter-unavailable")])
def test_execute_turns_source_failures_into_public_error_codes(book, error, message):
    result = run(book, Recorder(error=error))
    assert (result["status"], result["errors"], result["projects"]) == ("error", [message], [])
    assert result["coverage"]["queries"][0]["status"] == "error"


def test_execute_reports_malformed_payloads_as_source_errors(book):
    result = run(book, Recorder({"response": {"docs": "x", "numFound": 1}}))
    assert (result["status"], result["errors"]) == ("error", ["invalid-source-response"])


def test_execute_discards_the_rdf_when_the_response_is_too_large(book, monkeypatch):
    monkeypatch.setattr(search, "MAX_RESPONSE_BYTES", 10)
    result = run(book, Recorder(kit.page([kit.activity_doc()])))
    assert (result["rdf"], result["errors"], result["status"]) == ("", ["response-size-limit"], "partial")
    assert result["coverage"]["truncated"] is True


def test_execute_times_out_a_slow_source_within_the_deadline(book):
    async def slow(q):
        await asyncio.sleep(5)
    result = run(book, slow, deadline=0.21)
    assert (result["status"], result["errors"]) == ("error", ["endpoint-deadline"])
    assert result["coverage"]["queries"][0]["status"] == "error"


def test_execute_without_a_fetcher_uses_the_live_fetch_and_a_new_quota(book, monkeypatch):
    calls = []
    quota = object()

    async def live(q, used):
        calls.append((q, used))
        return kit.page([])
    monkeypatch.setattr(search, "Quota", lambda: quota)
    monkeypatch.setattr(search, "fetch_live", live)
    searcher = search.ProjectSearch(book)
    result = asyncio.run(searcher.execute(kit.STATE, "", ""))
    assert result["status"] == "empty"
    assert calls == [(book.query(book.rules["state", kit.STATE]), quota)] and searcher.quota is quota


def test_execute_keeps_the_rdf_when_the_response_is_exactly_at_the_limit(book, monkeypatch):
    sizes = []
    real_dumps = json.dumps

    def counting_dumps(value, *args, **kwargs):
        text = real_dumps(value, *args, **kwargs)
        if isinstance(value, dict) and "rdf" in value:
            sizes.append(len(text.encode()))
        return text

    monkeypatch.setattr(search.json, "dumps", counting_dumps)
    run(book, Recorder(kit.page([kit.activity_doc()])))
    size = sizes[-1]
    monkeypatch.setattr(search, "MAX_RESPONSE_BYTES", size)
    at_limit = run(book, Recorder(kit.page([kit.activity_doc()])))
    monkeypatch.setattr(search, "MAX_RESPONSE_BYTES", sizes[-1] - 1)
    over_limit = run(book, Recorder(kit.page([kit.activity_doc()])))
    assert sizes[-2] == size
    assert (at_limit["errors"], at_limit["rdf"] != "") == ([], True)
    assert (over_limit["errors"], over_limit["rdf"]) == (["response-size-limit"], "")


def test_projects_rdf_treats_a_placeholder_reference_as_unidentified():
    placeholder = {"names": ["Some Partner"], "ref": "unknown", "organization": None, "role": "funding",
                   "identity_status": "unresolved"}
    project = project_for_rdf(participants=[placeholder], reporting_organizations=[])
    graph = Graph().parse(data=search.projects_rdf([project], "v1"), format="turtle")
    (assoc,) = graph.subjects(RDF.type, PROV.Association)
    assert graph.value(assoc, PROV.agent) is None
    assert list(graph.subjects(RDF.type, PROV.Organization)) == []
    assert list(graph.subjects(DCTERMS.identifier, Literal("unknown"))) == []
