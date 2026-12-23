"""Direct tests for small helpers behind the vocabulary pages and elsewhere.

Like the two files beside this one: each function takes values and returns
values. Small graphs are built in memory; no database, network or data file.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, SKOS

from api.routes import graph_v2, query as query_v1_route, query_v2 as query_v2_route, vocab
import scripts.ctgov_location_context as location_context
import scripts.iati_actors as iati_actors
import scripts.publish_crosswalks_to_r2 as publish
import scripts.query_v2 as query_v2
import scripts.result_crosswalk as result_crosswalk

NS = "https://example.org/v/"
ONE, TWO, THREE = f"{NS}one", f"{NS}two", f"{NS}three"
CONFIG = vocab.ResourceConfig("things", None, NS)
VOCAB = "https://universalevidence.com/vocab/"


def _page_graph() -> Graph:
    graph = Graph()
    graph.add((URIRef(ONE), SKOS.prefLabel, Literal("One & only")))
    graph.add((URIRef(ONE), SKOS.definition, Literal("The first thing.")))
    graph.add((URIRef(ONE), SKOS.broader, URIRef(TWO)))
    graph.add((URIRef(TWO), RDFS.label, Literal("two")))
    graph.add((URIRef(NS), DCTERMS.title, Literal("Things")))
    return graph


# --- api/routes/vocab.py ---------------------------------------------------

def test_literal_takes_the_first_predicate_that_has_a_value():
    graph = _page_graph()
    assert vocab._literal(graph, URIRef(TWO), (SKOS.prefLabel, RDFS.label)) == "two"
    assert vocab._literal(graph, URIRef(ONE), (SKOS.prefLabel, RDFS.label)) == "One & only"
    assert vocab._literal(graph, URIRef(THREE), (SKOS.prefLabel, RDFS.label)) is None


def test_values_lists_every_object_as_text():
    assert vocab._values(_page_graph(), URIRef(ONE), SKOS.broader) == [TWO]
    assert vocab._values(_page_graph(), URIRef(TWO), SKOS.broader) == []


def test_term_subjects_are_sorted_and_leave_out_the_namespace_itself():
    graph = _page_graph()
    graph.add((URIRef("https://example.org/elsewhere"), RDFS.label, Literal("x")))
    assert vocab._term_subjects(graph, NS) == [URIRef(ONE), URIRef(TWO)]


def test_json_value_unwraps_literals_and_stringifies_the_rest():
    assert vocab._json_value(Literal(3)) == 3
    assert vocab._json_value(Literal("three")) == "three"
    assert vocab._json_value(URIRef(ONE)) == ONE


def test_taxonomy_record_holds_only_what_the_term_has():
    graph = _page_graph()
    assert vocab._taxonomy_record(graph, URIRef(ONE)) == {
        "uri": ONE,
        "label": "One & only",
        "definition": "The first thing.",
        "broader": [TWO],
    }
    assert vocab._taxonomy_record(graph, URIRef(TWO)) == {"uri": TWO, "label": "two"}
    assert vocab._taxonomy_record(graph, URIRef(THREE)) == {"uri": THREE}


def test_source_record_holds_only_what_the_source_has():
    graph = Graph()
    source = URIRef(ONE)
    graph.add((source, RDF.type, vocab.DCAT.Dataset))
    graph.add((source, RDFS.label, Literal("Registry")))
    graph.add((source, vocab.DCAT.landingPage, URIRef("https://example.org/home")))
    graph.add((source, DCTERMS.license, URIRef("https://example.org/licence")))
    assert vocab._source_record(graph, source) == {
        "uri": ONE,
        "type": [str(vocab.DCAT.Dataset)],
        "label": "Registry",
        "homepage": "https://example.org/home",
        "license": "https://example.org/licence",
    }
    assert vocab._source_record(graph, URIRef(TWO)) == {"uri": TWO, "type": []}


def test_ontology_record_lists_classes_and_properties_in_order():
    graph = Graph()
    graph.add((vocab.UE, DCTERMS.title, Literal("Ontology")))
    for name in ("B", "A"):
        graph.add((URIRef(f"{NS}{name}"), RDF.type, vocab.OWL_CLASS))
    graph.add((URIRef(f"{NS}q"), RDF.type, vocab.OWL_DATATYPE_PROPERTY))
    graph.add((URIRef(f"{NS}p"), RDF.type, vocab.OWL_OBJECT_PROPERTY))
    graph.add((URIRef(f"{NS}p"), RDF.type, RDF.Property))
    assert vocab._ontology_record(graph) == {
        "uri": str(vocab.UE),
        "title": "Ontology",
        "description": None,
        "classes": [f"{NS}A", f"{NS}B"],
        "properties": [f"{NS}p", f"{NS}q"],
    }


def test_relation_label_prefers_a_label_then_a_place_number_then_the_uri():
    graph = _page_graph()
    assert vocab._relation_label(graph, ONE) == "One & only"
    assert vocab._relation_label(graph, THREE) == THREE
    place = "https://sws.geonames.org/000000000/"
    assert place not in vocab.GEONAMES_COUNTRY_LABELS
    assert vocab._relation_label(graph, place) == "GeoNames place 000000000"


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("https://example.org/a", "https://example.org/a"),
        ("HTTP://example.org/a", "HTTP://example.org/a"),
        ("ftp://example.org/a", None),
        ("mailto:someone@example.org", None),
        ("https:", None),
        ("not a link", None),
    ],
)
def test_safe_external_href_allows_only_web_links_with_a_host(uri, expected):
    assert vocab._safe_external_href(uri) == expected


def test_term_link_inside_the_vocabulary_points_at_its_own_page():
    html = vocab._term_link(CONFIG, _page_graph(), ONE)
    assert 'href="/vocab/things/one"' in html
    assert "One &amp; only" in html
    assert "→" in html
    assert 'rel="external"' not in html


def test_term_link_outside_the_vocabulary_is_marked_external():
    html = vocab._term_link(CONFIG, _page_graph(), "https://example.com/x?a=1&b=2")
    assert 'href="https://example.com/x?a=1&amp;b=2" rel="external"' in html
    assert "(external)" in html
    assert "↗" in html


def test_term_link_without_a_web_address_is_plain_text():
    html = vocab._term_link(CONFIG, _page_graph(), "urn:example:thing")
    assert "<a " not in html
    assert "concept-link-static" in html
    assert "urn:example:thing" in html


def test_relation_list_drops_repeats_and_sorts_by_label_ignoring_case():
    graph = Graph()
    graph.add((URIRef(ONE), SKOS.prefLabel, Literal("alpha")))
    graph.add((URIRef(TWO), SKOS.prefLabel, Literal("Beta")))
    html = vocab._relation_list(CONFIG, graph, [TWO, ONE, TWO])
    assert html.count("<li") == 2
    assert html.index("alpha") < html.index("Beta")


def test_meta_description_falls_back_and_tidies_spaces():
    assert vocab._meta_description("One", "States", None) == (
        "One in the Universal Evidence states vocabulary."
    )
    assert vocab._meta_description("One", "States", "  a\n  b  ") == "a b"


def test_meta_description_cuts_long_text_at_a_word():
    text = " ".join(["word"] * 60)
    result = vocab._meta_description("One", "States", text)
    assert len(result) <= 178
    assert result.endswith("word…")
    assert vocab._meta_description("One", "States", "x" * 180) == "x" * 180
    assert vocab._meta_description("One", "States", "x" * 181) == "x" * 177 + "…"


def test_source_details_is_empty_without_homepage_or_licence():
    assert vocab._source_details(_page_graph(), URIRef(ONE), "One") == ""


def test_source_details_links_web_addresses_and_leaves_others_as_text():
    graph = Graph()
    source = URIRef(ONE)
    graph.add((source, vocab.DCAT.landingPage, URIRef("https://example.org/home")))
    graph.add((source, DCTERMS.license, Literal("see the registry's terms")))
    html = vocab._source_details(graph, source, "A & B")
    assert '<a href="https://example.org/home">Visit A &amp; B homepage</a>' in html
    assert '<span class="source-link-static">View license terms</span>' in html
    assert html.count("<dt>") == 2


def test_not_acceptable_answer():
    response = vocab._not_acceptable()
    assert response.status_code == 406
    assert response.headers["vary"] == "Accept"
    assert response.headers["cache-control"] == "no-store"


# --- api/routes/query.py and query_v2.py -----------------------------------

def test_v1_axis_uri_must_sit_under_the_axis_prefix():
    kept = f"{VOCAB}interventions/ExampleThatIsNotMigrated"
    assert query_v1_route._validate_axis_uri("intervention", kept) == kept
    place = "https://sws.geonames.org/000000000/"
    assert query_v1_route._validate_axis_uri("region", place) == place
    with pytest.raises(HTTPException) as caught:
        query_v1_route._validate_axis_uri("intervention", f"{VOCAB}states/Example")
    assert caught.value.status_code == 400


def test_v2_values_are_trimmed_and_kept_in_order():
    first, second = f"{VOCAB}interventions/ExampleA", f"{VOCAB}interventions/ExampleB"
    assert query_v2_route._validated_values("intervention", [f" {first} ", second]) == [
        first, second,
    ]
    assert query_v2_route._validated_values("state", []) == []


@pytest.mark.parametrize(
    "value",
    ["", "   ", "http://universalevidence.com/vocab/interventions/Example",
     f"{VOCAB}states/Example", "Example"],
)
def test_v2_values_refuse_blank_or_misplaced(value):
    with pytest.raises(HTTPException) as caught:
        query_v2_route._validated_values("intervention", [value])
    assert caught.value.status_code == 422


# --- api/routes/graph_v2.py ------------------------------------------------

S = "https://example.org/s/"
TOP, MID, LEAF, APART = f"{S}Top", f"{S}Mid", f"{S}Leaf", f"{S}Apart"


@pytest.fixture
def small_states(monkeypatch):
    graph = Graph()
    for child, parent in ((MID, TOP), (LEAF, MID)):
        graph.add((URIRef(child), SKOS.broader, URIRef(parent)))
    monkeypatch.setattr(graph_v2, "_state_graph", lambda: graph)
    graph_v2._state_ancestor_uris.cache_clear()
    yield
    graph_v2._state_ancestor_uris.cache_clear()


def test_state_ancestors_include_the_term_itself(small_states):
    assert graph_v2._state_ancestor_uris(LEAF) == frozenset({LEAF, MID, TOP})
    assert graph_v2._state_ancestor_uris(TOP) == frozenset({TOP})
    assert graph_v2._state_ancestor_uris(APART) == frozenset({APART})


def test_candidate_values_line():
    assert graph_v2._candidate_values("x", []) == ""
    assert graph_v2._candidate_values("x", [TOP, MID]) == (
        f"  VALUES ?x {{ <{TOP}> <{MID}> }}"
    )


def test_support_record_from_search_only(small_states):
    matches = [
        {"selected_root": TOP, "retrieval_basis": "search", "term": "b"},
        {"selected_root": TOP, "retrieval_basis": "search", "term": "a"},
        {"selected_root": TOP, "retrieval_basis": "search", "term": "a"},
        {"selected_root": APART, "retrieval_basis": "mapping", "term": "z"},
    ]
    record = graph_v2._support_record(TOP, matches)
    assert record["category"] == "search_only"
    assert [item["term"] for item in record["query_matches"]] == ["a", "b"]
    assert record["direct_state_mappings"] == []


def test_support_record_relates_each_mapping_to_the_root(small_states):
    mappings = [
        {"uri": LEAF, "role": "outcome"},
        {"uri": TOP, "role": "condition"},
        {"uri": APART, "role": "condition"},
        {"uri": LEAF, "role": "outcome"},
        {"role": "condition"},
    ]
    record = graph_v2._support_record(TOP, (), mappings)
    assert record["category"] == "mapping_only"
    assert [(m["uri"], m["root_relationship"]) for m in record["direct_state_mappings"]] == [
        (APART, None), (LEAF, "descendant"), (TOP, "exact"),
    ]


def test_support_record_with_both_kinds(small_states):
    record = graph_v2._support_record(
        TOP,
        [{"selected_root": TOP, "retrieval_basis": "search"}],
        [{"uri": MID, "role": "condition"}],
    )
    assert record["category"] == "both"
    assert record["selected_root"] == TOP


def test_support_record_with_nothing_reads_as_mapping_only(small_states):
    # Recorded as it stands: with no evidence at all the category is not empty.
    assert graph_v2._support_record(TOP)["category"] == "mapping_only"


def test_merge_support(small_states):
    left = graph_v2._support_record(TOP, [{"selected_root": TOP, "retrieval_basis": "search"}])
    right = graph_v2._support_record(TOP, (), [{"uri": MID, "role": "condition"}])
    assert graph_v2._merge_support(left, None) is left
    assert graph_v2._merge_support(None, right) is right
    assert graph_v2._merge_support(None, None) is None
    merged = graph_v2._merge_support(left, right)
    assert merged["category"] == "both"
    assert len(merged["query_matches"]) == 1
    assert len(merged["direct_state_mappings"]) == 1


def test_allowed_stored_states_keep_those_under_a_chosen_root(small_states):
    query = SimpleNamespace(values={"state": [], "condition": [MID], "outcome": []})
    assert graph_v2._allowed_stored_states_by_role(query, [LEAF, MID, TOP, APART]) == {
        "condition": {LEAF, MID},
    }


def test_allowed_stored_states_with_no_root_keep_everything(small_states):
    query = SimpleNamespace(values={"state": [], "condition": [], "outcome": []})
    assert graph_v2._allowed_stored_states_by_role(query, [LEAF, APART]) == {
        "condition": {LEAF, APART},
        "outcome": {LEAF, APART},
    }


def test_allowed_stored_states_add_the_state_root_to_each_role(small_states):
    query = SimpleNamespace(values={"state": [APART], "condition": [MID], "outcome": []})
    assert graph_v2._allowed_stored_states_by_role(query, [LEAF, APART, TOP]) == {
        "condition": {LEAF, APART},
        "outcome": {APART},
    }


# --- scripts/query_v2.py ---------------------------------------------------

MESH_A, MESH_B, MESH_C = (f"http://id.nlm.nih.gov/mesh/D00000{n}" for n in (1, 2, 3))


def test_local_matches_by_mesh(monkeypatch):
    graph = Graph()
    graph.add((URIRef(TWO), SKOS.exactMatch, URIRef(MESH_A)))
    graph.add((URIRef(TWO), RDFS.label, Literal("two")))
    graph.add((URIRef(ONE), SKOS.closeMatch, URIRef(MESH_A)))
    graph.add((URIRef(ONE), SKOS.prefLabel, Literal("One")))
    graph.add((URIRef(THREE), SKOS.exactMatch, URIRef(MESH_B)))
    monkeypatch.setattr(query_v2, "_local_taxonomy_graph", lambda filename: graph)
    assert query_v2._local_taxonomy_matches_by_mesh([], "states.ttl") == {}
    assert query_v2._local_taxonomy_matches_by_mesh([MESH_A, MESH_B, MESH_C], "states.ttl") == {
        MESH_A: ((ONE, "One"), (TWO, "two")),
    }


# --- scripts -------------------------------------------------------------

def test_result_pointer_walks_lists_and_keys():
    record = {"a": [{"b/c": 1, "d~e": 2}], "f": None}
    assert result_crosswalk.pointer(record, "") is record
    assert result_crosswalk.pointer(record, "/a/0/b~1c") == 1
    assert result_crosswalk.pointer(record, "/a/0/d~0e") == 2
    assert result_crosswalk.pointer(record, "/a/1") is None
    assert result_crosswalk.pointer(record, "/a/x") is None
    assert result_crosswalk.pointer(record, "/f/g") is None
    assert result_crosswalk.pointer(record, "/missing") is None


def test_iati_locate_reads_a_cited_field():
    source = {"titles": ["First", "Second"], "sectors": [{"code": "111"}]}
    assert iati_actors.locate(source, ["titles", 1]) == "Second"
    assert iati_actors.locate(source, ["sectors", 0]) == {"code": "111"}


@pytest.mark.parametrize(
    "path",
    [None, [], ["other", 0], ["sectors", 0, "code"], ["sectors"], ["titles", 5], ["descriptions", 0]],
)
def test_iati_locate_refuses_other_paths(path):
    source = {"titles": ["First"], "sectors": [{"code": "111"}]}
    with pytest.raises(ValueError):
        iati_actors.locate(source, path)


def _location() -> dict:
    return {
        "study_id": "NCT00000000", "location_index": 3, "facility": "Clinic", "city": "Town",
        "state": "", "postal_code": "", "country": "Kenya", "latitude": None,
        "longitude": None, "geopoint_status": "missing",
    }


def test_location_context_from_a_full_record():
    context = location_context.context_from_json({**_location(), "extra": "ignored"})
    assert context.location_id == "NCT00000000:location:0003"
    assert context.source_record == "https://clinicaltrials.gov/study/NCT00000000#location-0003"
    assert context.as_evidence() == {**_location(), "location_id": "NCT00000000:location:0003"}


def test_location_context_names_what_is_missing():
    record = _location()
    del record["city"], record["country"]
    with pytest.raises(ValueError, match="city, country"):
        location_context.context_from_json(record)


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [("backups/2026-12-01", "backups/2026-12-01"), (" /backups/old/ ", "backups/old")],
)
def test_backup_prefix_is_trimmed(prefix, expected):
    assert publish.validate_backup_prefix(prefix) == expected


@pytest.mark.parametrize("prefix", ["", " / ", "crosswalks", "crosswalks/old", "/crosswalks/"])
def test_backup_prefix_may_not_be_empty_or_the_live_folder(prefix):
    with pytest.raises(publish.PublishError):
        publish.validate_backup_prefix(prefix)


def test_manifest_base_starts_as_a_preflight_record():
    records = [{"key": "a"}, {"key": "b"}]
    base = publish._manifest_base(mode="dry-run", bucket="b", backup_prefix=None, records=records)
    assert base["created_at"]
    del base["created_at"]
    assert base == {
        "schema_version": publish.MANIFEST_SCHEMA,
        "mode": "dry-run",
        "status": "preflight",
        "completed_at": None,
        "bucket": "b",
        "backup_prefix": None,
        "canonical_count": 2,
        "objects": records,
    }
