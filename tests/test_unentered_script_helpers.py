"""Direct tests for script helpers that no default test run ever entered.

A line tracer showed these functions were not run by any other test. The tests
below record what the code does at present, including oddities; they are not
a statement that the behaviour is the intended one. Nothing here uses the
network or a database: every input is a small made-up value or a file written
under pytest's tmp_path, and the few module-level caches that are touched are
restored through monkeypatch.
"""

from __future__ import annotations

import asyncio
import importlib
import logging

import pytest
from rdflib import Graph

import scripts.query_v2 as v2

# query_v2 puts scripts/ on the path and imports its neighbours by bare name,
# so the tests fetch the same module objects the code under test uses.
v1 = v2.v1
fetch_isrctn = importlib.import_module("fetch_isrctn")

TTL_PREFIXES = """
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ue: <https://universalevidence.com/ontology/> .
@prefix gn: <http://www.geonames.org/ontology#> .
@prefix ex: <http://example.invalid/> .
"""


def graph_from(turtle: str) -> Graph:
    graph = Graph()
    graph.parse(data=TTL_PREFIXES + turtle, format="turtle")
    return graph


# --- query_v2.RegionIndex.verified_match ---------------------------------------------

REGION_TTL = """
ex:Aland a gn:Feature ; ue:iso3166Alpha2 "AA" ; skos:prefLabel "Aland" .
ex:Bland a gn:Feature ; ue:iso3166Alpha2 "BB" ; skos:prefLabel "Bland" .
ex:Cland a gn:Feature ; ue:iso3166Alpha2 "CC" ; skos:prefLabel "Cland" .
ex:AlandNorth gn:featureCode gn:A.ADM1 ; gn:parentCountry ex:Aland ; skos:prefLabel "North" .
ex:BlandSouth gn:featureCode gn:A.ADM1 ; gn:parentCountry ex:Bland ; skos:prefLabel "South" .
ex:Pair skos:narrower ex:Aland , ex:Bland .
ex:Lonely a gn:Feature .
"""


@pytest.fixture
def regions() -> v2.RegionIndex:
    return v2.RegionIndex(graph_from(REGION_TTL))


def test_verified_match_world_is_true_even_without_any_verified_uri(regions):
    assert regions.verified_match([], v2.WORLD_URI) is True


def test_verified_match_adm1_needs_the_exact_uri(regions):
    north = "http://example.invalid/AlandNorth"
    assert regions.verified_match([north], north) is True
    assert regions.verified_match(["http://example.invalid/Aland"], north) is False
    assert regions.verified_match([], north) is False


def test_verified_match_country_accepts_itself_or_one_of_its_adm1_areas(regions):
    aland = "http://example.invalid/Aland"
    assert regions.verified_match([aland], aland) is True
    assert regions.verified_match(["http://example.invalid/AlandNorth"], aland) is True
    assert regions.verified_match(["http://example.invalid/BlandSouth"], aland) is False
    assert regions.verified_match(["http://example.invalid/Bland"], aland) is False


def test_verified_match_group_accepts_member_country_or_member_adm1(regions):
    pair = "http://example.invalid/Pair"
    assert regions.verified_match(["http://example.invalid/Bland"], pair) is True
    assert regions.verified_match(["http://example.invalid/AlandNorth"], pair) is True
    assert regions.verified_match(["http://example.invalid/Cland"], pair) is False
    assert regions.verified_match([], pair) is False


def test_verified_match_unknown_region_never_matches(regions):
    lonely = "http://example.invalid/Lonely"
    assert regions.verified_match([lonely], lonely) is False


# --- query_v2._ctgov_state_expression -------------------------------------------------


def test_state_expression_uses_condition_filters_when_mesh_ids_exist():
    resolution = v2.ConceptResolution(
        label="Anemia",
        terms=("anemia", "low iron"),
        mesh_uris=("http://example.invalid/mesh/D000001", "http://example.invalid/mesh/D000002"),
    )
    expression, more_terms = v2._ctgov_state_expression(resolution)
    assert expression == (
        "((AREA[ConditionMeshId]D000001 OR AREA[ConditionMeshId]D000002)"
        ' OR AREA[OutcomeSearch]("anemia" OR "low iron"))'
    )
    assert more_terms is False


def test_state_expression_falls_back_to_condition_search_without_mesh_ids():
    resolution = v2.ConceptResolution(
        label="Anemia", terms=("anemia", "low iron"), mesh_uris=()
    )
    expression, more_terms = v2._ctgov_state_expression(resolution)
    assert expression == (
        '(AREA[ConditionSearch]("anemia" OR "low iron")'
        ' OR AREA[OutcomeSearch]("anemia" OR "low iron"))'
    )
    assert more_terms is False


def test_state_expression_caps_terms_at_twenty_and_reports_truncation():
    terms = tuple(f"term{i}" for i in range(25))
    resolution = v2.ConceptResolution(label="Many", terms=terms, mesh_uris=())
    expression, more_terms = v2._ctgov_state_expression(resolution)
    assert more_terms is True
    assert '"term19"' in expression
    assert '"term20"' not in expression


def test_state_expression_uses_the_label_when_there_are_no_terms():
    resolution = v2.ConceptResolution(label="Only label", terms=(), mesh_uris=())
    expression, more_terms = v2._ctgov_state_expression(resolution)
    assert expression == (
        '(AREA[ConditionSearch]("Only label") OR AREA[OutcomeSearch]("Only label"))'
    )
    assert more_terms is False


def test_state_expression_raises_when_nothing_can_be_searched():
    resolution = v2.ConceptResolution(label=None, terms=(), mesh_uris=())
    with pytest.raises(v2.SourceUnavailable, match="CT.gov cannot resolve state URI"):
        v2._ctgov_state_expression(resolution)


# --- query_v2._local_intervention_labels ----------------------------------------------


def test_local_intervention_labels_prefers_pref_label_then_rdfs_label(monkeypatch):
    graph = graph_from(
        """
        ex:one skos:prefLabel "Preferred one" ; rdfs:label "Other one" .
        ex:two rdfs:label "Plain two" .
        ex:three a skos:Concept .
        """
    )
    monkeypatch.setattr(v2, "_local_taxonomy_graph", lambda filename: graph)
    uris = ["http://example.invalid/one", "http://example.invalid/two", "http://example.invalid/three"]
    assert v2._local_intervention_labels(uris) == {
        "http://example.invalid/one": "Preferred one",
        "http://example.invalid/two": "Plain two",
    }


def test_local_intervention_labels_empty_input_never_loads_the_taxonomy(monkeypatch):
    def fail(filename):
        raise AssertionError("taxonomy must not be loaded")

    monkeypatch.setattr(v2, "_local_taxonomy_graph", fail)
    assert v2._local_intervention_labels([]) == {}


def test_local_intervention_labels_asks_for_the_interventions_file(monkeypatch):
    seen = []

    def fake(filename):
        seen.append(filename)
        return Graph()

    monkeypatch.setattr(v2, "_local_taxonomy_graph", fake)
    assert v2._local_intervention_labels(["http://example.invalid/x"]) == {}
    assert seen == ["interventions.ttl"]


# --- query_v2._isrctn_region_uris and _isrctn_country_norm ----------------------------


def test_isrctn_region_uris_combines_location_and_country_matches(monkeypatch):
    crosswalk = {
        "Leeds, United Kingdom": "http://example.invalid/Leeds",
        "United Kingdom": "http://example.invalid/UK",
    }
    monkeypatch.setattr(v2.v1, "get_isrctn_regions_xwalk", lambda: crosswalk)
    row = {"countries": ["United  Kingdom"], "study_locations": ["Leeds", "Nowhere"]}
    assert v2._isrctn_region_uris(row) == [
        "http://example.invalid/Leeds",
        "http://example.invalid/UK",
    ]


def test_isrctn_region_uris_ignores_locations_when_there_are_several_countries(monkeypatch):
    crosswalk = {
        "Leeds, Aland": "http://example.invalid/Leeds",
        "Aland": "http://example.invalid/Aland",
        "Bland": "http://example.invalid/Bland",
    }
    monkeypatch.setattr(v2.v1, "get_isrctn_regions_xwalk", lambda: crosswalk)
    row = {"countries": ["Aland", "Bland", "Aland"], "study_locations": ["Leeds"]}
    assert v2._isrctn_region_uris(row) == [
        "http://example.invalid/Aland",
        "http://example.invalid/Bland",
    ]


def test_isrctn_region_uris_handles_missing_fields_and_repeated_targets(monkeypatch):
    crosswalk = {"Aland": "http://example.invalid/Aland", "Aland City, Aland": "http://example.invalid/Aland"}
    monkeypatch.setattr(v2.v1, "get_isrctn_regions_xwalk", lambda: crosswalk)
    assert v2._isrctn_region_uris({}) == []
    assert v2._isrctn_region_uris({"countries": None, "study_locations": None}) == []
    row = {"countries": ["Aland"], "study_locations": ["Aland City"]}
    assert v2._isrctn_region_uris(row) == ["http://example.invalid/Aland"]


def test_isrctn_country_norm_loads_once_and_is_cached(monkeypatch):
    calls = []

    def fake_load():
        calls.append(1)
        return {"Aland": "AA"}

    monkeypatch.setattr(fetch_isrctn, "load_country_norm", fake_load)
    v2._isrctn_country_norm.cache_clear()
    try:
        assert v2._isrctn_country_norm() == {"Aland": "AA"}
        assert v2._isrctn_country_norm() == {"Aland": "AA"}
        assert calls == [1]
    finally:
        v2._isrctn_country_norm.cache_clear()


# --- query_v2.SourceAdapter.execute (the base protocol method) ------------------------


def test_source_adapter_base_execute_has_no_body_and_returns_none():
    result = asyncio.run(
        v2.SourceAdapter.execute(object(), {"source": "x"}, v2.SourceBudget(), None)
    )
    assert result is None


# --- query_interventions: Fuseki addresses -------------------------------------------


def test_fuseki_base_strips_a_trailing_query_segment(monkeypatch):
    monkeypatch.setenv("FUSEKI_URL", "http://database.invalid:3030/ue/query")
    assert v1.get_fuseki_base() == "http://database.invalid:3030/ue"


def test_fuseki_base_keeps_other_endpoints_and_drops_trailing_slashes(monkeypatch):
    monkeypatch.setenv("FUSEKI_URL", "http://database.invalid:3030/ue/")
    assert v1.get_fuseki_base() == "http://database.invalid:3030/ue"
    monkeypatch.setenv("FUSEKI_URL", "http://database.invalid:3030/ue/sparql")
    assert v1.get_fuseki_base() == "http://database.invalid:3030/ue/sparql"


def test_fuseki_base_defaults_to_local_dataset_when_unset(monkeypatch):
    monkeypatch.delenv("FUSEKI_URL", raising=False)
    assert v1.get_fuseki_base() == "http://localhost:3030/ue"


def test_fuseki_update_and_graph_store_urls_hang_off_the_base(monkeypatch):
    monkeypatch.setenv("FUSEKI_URL", "http://database.invalid:3030/ue/query")
    assert v1.get_fuseki_update_url() == "http://database.invalid:3030/ue/update"
    assert v1.get_fuseki_graph_store_url() == "http://database.invalid:3030/ue/data"


def test_graph_store_url_encodes_the_graph_address(monkeypatch):
    monkeypatch.setenv("FUSEKI_URL", "http://database.invalid:3030/ue/query")
    assert v1.graph_store_url("http://example.invalid/graph/a b") == (
        "http://database.invalid:3030/ue/data"
        "?graph=http%3A%2F%2Fexample.invalid%2Fgraph%2Fa+b"
    )


# --- query_interventions._load_crosswalk ----------------------------------------------


def test_load_crosswalk_maps_normalised_raw_text_to_exact_or_close_match(tmp_path):
    path = tmp_path / "crosswalk.ttl"
    path.write_text(
        TTL_PREFIXES
        + """
        ex:e1 ue:rawText "  spaced   text  " ; skos:exactMatch ex:ConceptA .
        ex:e2 ue:rawText "close only" ; skos:closeMatch ex:ConceptB .
        ex:e3 ue:rawText "both" ; skos:exactMatch ex:ConceptC ; skos:closeMatch ex:ConceptD .
        ex:e4 ue:rawText "no match" .
        ex:e5 ue:rawText "   " ; skos:exactMatch ex:ConceptE .
        ex:e6 ue:rawText "literal target" ; skos:exactMatch "not a uri" .
        """,
        encoding="utf-8",
    )
    assert v1._load_crosswalk(path) == {
        "spaced text": "http://example.invalid/ConceptA",
        "close only": "http://example.invalid/ConceptB",
        "both": "http://example.invalid/ConceptC",
    }


# --- query_interventions: country helpers --------------------------------------------


@pytest.fixture
def country_tables(monkeypatch, tmp_path):
    """Point the country helpers at a tiny made-up regions file with clean caches."""
    regions = tmp_path / "regions.ttl"
    regions.write_text(
        TTL_PREFIXES
        + """
        ex:Aland ue:iso3166Alpha2 "AA" ; ue:iso3166Alpha3 "ALA" ;
            skos:prefLabel "Aland" ; skos:altLabel "Republic of Aland" .
        ex:Bland ue:iso3166Alpha2 "BB" ; skos:prefLabel "Bland" .
        ex:NoIso skos:prefLabel "No iso here" .
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(v1, "REGIONS_PATH", regions)
    monkeypatch.setattr(v1, "_COUNTRY_NORM", None)
    monkeypatch.setattr(v1, "_COUNTRY_NORM_LOWER", None)
    monkeypatch.setattr(v1, "_COUNTRY_NORM_REVERSE", None)
    monkeypatch.setattr(v1, "_WARNED_COUNTRY_KEYS", set())
    return regions


def test_warn_unmapped_country_logs_once_per_context_and_country(monkeypatch, caplog):
    monkeypatch.setattr(v1, "_WARNED_COUNTRY_KEYS", set())
    with caplog.at_level(logging.WARNING, logger=v1.logger.name):
        v1.warn_unmapped_country("Atlantis", "input")
        v1.warn_unmapped_country("Atlantis", "input")
        v1.warn_unmapped_country("Atlantis", "output")
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        "Country 'Atlantis' not found in regions.ttl; using raw input",
        "Country 'Atlantis' not found in regions.ttl; using raw output",
    ]
    assert v1._WARNED_COUNTRY_KEYS == {"input:Atlantis", "output:Atlantis"}


def test_load_country_reverse_index_groups_raw_labels_by_iso(country_tables):
    assert v1.load_country_reverse_index() == {
        "AA": {"Aland", "Republic of Aland", "AA", "ALA"},
        "BB": {"Bland", "BB"},
    }


def test_load_country_reverse_index_is_cached_until_refreshed(country_tables, monkeypatch):
    first = v1.load_country_reverse_index()
    other = country_tables.parent / "other-regions.ttl"
    other.write_text(
        TTL_PREFIXES + 'ex:Cland ue:iso3166Alpha2 "CC" ; skos:prefLabel "Cland" .',
        encoding="utf-8",
    )
    monkeypatch.setattr(v1, "REGIONS_PATH", other)
    assert v1.load_country_reverse_index() is first
    assert v1.load_country_reverse_index(refresh=True) == {"CC": {"Cland", "CC"}}


def test_normalize_country_to_iso_matches_exact_then_case_insensitive(country_tables):
    assert v1.normalize_country_to_iso("Aland") == "AA"
    assert v1.normalize_country_to_iso("republic of ALAND") == "AA"
    assert v1.normalize_country_to_iso("ala") == "AA"


def test_normalize_country_to_iso_returns_unknown_value_unchanged_and_warns_once(
    country_tables, caplog
):
    with caplog.at_level(logging.WARNING, logger=v1.logger.name):
        assert v1.normalize_country_to_iso("Atlantis", context="input") == "Atlantis"
        assert v1.normalize_country_to_iso("Atlantis", context="input") == "Atlantis"
    assert [r.getMessage() for r in caplog.records] == [
        "Country 'Atlantis' not found in regions.ttl; using raw input"
    ]


def test_normalize_country_output_uses_the_output_warning_context(country_tables, caplog):
    assert v1.normalize_country_output("Bland") == "BB"
    with caplog.at_level(logging.WARNING, logger=v1.logger.name):
        assert v1.normalize_country_output("Atlantis") == "Atlantis"
    assert [r.getMessage() for r in caplog.records] == [
        "Country 'Atlantis' not found in regions.ttl; using raw output"
    ]


def test_expand_country_literals_returns_iso_and_all_known_spellings(country_tables):
    assert v1.expand_country_literals("Republic of Aland") == (
        "AA",
        {"Aland", "Republic of Aland", "AA", "ALA"},
    )


def test_expand_country_literals_for_unknown_country_returns_input_twice(country_tables):
    assert v1.expand_country_literals("Atlantis") == ("Atlantis", {"Atlantis"})


# --- query_interventions: aea_outcomes and lookup_intervention_concepts ---------------


def test_aea_outcomes_returns_nothing_for_blank_text():
    assert v1.aea_outcomes(None) == []
    assert v1.aea_outcomes("") == []
    assert v1.aea_outcomes("  \n ") == []


def test_aea_outcomes_adds_concept_fields_when_the_text_is_mapped(monkeypatch):
    lookup = {"Household income": ("http://example.invalid/Income", "Income")}
    monkeypatch.setattr(v1, "_load_aea_outcome_concept_map", lambda: lookup)
    assert v1.aea_outcomes("  Household income  ") == [
        {
            "type": "pre-specified-measure",
            "measure": "Household income",
            "state_concept": "Income",
            "state_concept_uri": "http://example.invalid/Income",
        }
    ]


def test_aea_outcomes_leaves_unmapped_text_plain(monkeypatch):
    monkeypatch.setattr(v1, "_load_aea_outcome_concept_map", lambda: {})
    assert v1.aea_outcomes("Test scores") == [
        {"type": "pre-specified-measure", "measure": "Test scores"}
    ]


def test_aea_outcomes_swallows_a_failed_concept_lookup(monkeypatch):
    def broken():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(v1, "_load_aea_outcome_concept_map", broken)
    assert v1.aea_outcomes("Test scores") == [
        {"type": "pre-specified-measure", "measure": "Test scores"}
    ]


def test_lookup_intervention_concepts_keeps_only_the_first_concept_per_study(monkeypatch):
    calls = []

    def fake_all(study_uris, graph_uri):
        calls.append((list(study_uris), graph_uri))
        return {
            "http://example.invalid/s1": [
                ("http://example.invalid/c1", "First"),
                ("http://example.invalid/c2", "Second"),
            ],
            "http://example.invalid/s2": [],
        }

    monkeypatch.setattr(v1, "lookup_all_intervention_concepts", fake_all)
    monkeypatch.setattr(v1, "_source_graph_uri", lambda key, fallback: "http://example.invalid/graph/" + key)
    result = v1.lookup_intervention_concepts(["http://example.invalid/s1", "http://example.invalid/s2"])
    assert result == {"http://example.invalid/s1": ("http://example.invalid/c1", "First")}
    assert calls == [
        (
            ["http://example.invalid/s1", "http://example.invalid/s2"],
            "http://example.invalid/graph/aea",
        )
    ]


# --- fetch_isrctn --------------------------------------------------------------------


def test_load_country_norm_reads_json_and_skips_double_underscore_keys(tmp_path):
    path = tmp_path / "country-norm.json"
    path.write_text(
        '{"__comment": "ignored", "Aland": "AA", "Bland": 7}', encoding="utf-8"
    )
    assert fetch_isrctn.load_country_norm(path) == {"Aland": "AA", "Bland": "7"}


def test_load_country_norm_reads_turtle_labels_and_codes(tmp_path):
    path = tmp_path / "regions.ttl"
    path.write_text(
        TTL_PREFIXES
        + """
        ex:Aland ue:iso3166Alpha2 "AA" ; ue:iso3166Alpha3 "ALA" ;
            skos:prefLabel "Aland" ; skos:altLabel " Old Aland " .
        ex:NoIso skos:prefLabel "No iso here" .
        """,
        encoding="utf-8",
    )
    assert fetch_isrctn.load_country_norm(path) == {
        "Aland": "AA",
        "Old Aland": "AA",
        "AA": "AA",
        "ALA": "AA",
    }


def test_normalize_country_matches_exactly_then_ignoring_case():
    table = {"Aland": "AA", "Bland": "BB"}
    assert fetch_isrctn.normalize_country("  Aland ", table) == "AA"
    assert fetch_isrctn.normalize_country("bLAND", table) == "BB"
    assert fetch_isrctn.normalize_country("Cland", table) is None
    assert fetch_isrctn.normalize_country("   ", table) is None


def test_outcome_items_wraps_non_blank_measures_only():
    assert fetch_isrctn.outcome_items(["Weight", " ", "", "Height "]) == [
        {"type": "pre-specified-measure", "measure": "Weight"},
        {"type": "pre-specified-measure", "measure": "Height "},
    ]
    assert fetch_isrctn.outcome_items([]) == []


def test_quote_query_value_quotes_only_values_containing_whitespace():
    assert fetch_isrctn.quote_query_value("anemia") == "anemia"
    assert fetch_isrctn.quote_query_value("iron deficiency") == '"iron deficiency"'
    assert fetch_isrctn.quote_query_value('say "hi"') == '"say \\"hi\\""'
    assert fetch_isrctn.quote_query_value('x"y') == 'x\\"y'


def test_build_query_joins_fields_with_and_and_alternatives_with_or():
    params = {
        "condition": ["anemia", "low iron"],
        "intervention": "iron",
        "recruitmentCountry": "Aland",
    }
    assert fetch_isrctn.build_query(params) == (
        '(condition: anemia OR condition: "low iron")'
        " AND intervention: iron AND recruitmentCountry: Aland"
    )


def test_build_query_orders_fields_in_a_fixed_order_and_skips_blank_ones():
    params = {
        "recruitmentCountry": "Aland",
        "condition": ["", "  "],
        "conditionCategory": "Nutritional",
        "outcomeMeasures": None,
        "ignored": "x",
    }
    assert fetch_isrctn.build_query(params) == (
        "conditionCategory: Nutritional AND recruitmentCountry: Aland"
    )


def test_build_query_falls_back_to_free_text_only_when_no_field_clause_exists():
    assert fetch_isrctn.build_query({"q": "free text"}) == "free text"
    assert fetch_isrctn.build_query({"q": "free text", "condition": "anemia"}) == "condition: anemia"
    assert fetch_isrctn.build_query({}) == ""


def test_isrctn_build_parser_defaults_and_destinations():
    parser = fetch_isrctn.build_parser()
    assert vars(parser.parse_args([])) == {
        "conditionCategory": None,
        "condition": None,
        "intervention": None,
        "outcomeMeasures": None,
        "recruitmentCountry": None,
        "limit": fetch_isrctn.DEFAULT_LIMIT,
    }
    args = parser.parse_args(
        ["--condition", "anemia", "--recruitment-country", "Aland", "--limit", "3"]
    )
    assert args.condition == "anemia"
    assert args.recruitmentCountry == "Aland"
    assert args.limit == 3


def test_isrctn_build_parser_rejects_a_non_numeric_limit():
    with pytest.raises(SystemExit):
        fetch_isrctn.build_parser().parse_args(["--limit", "many"])
