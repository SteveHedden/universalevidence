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
import logging
import sys
from pathlib import Path

import pytest
from rdflib import Graph, URIRef

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_isrctn  # noqa: E402
import live_result_identity as identity  # noqa: E402
import load_fuseki  # noqa: E402
import publish_crosswalks_to_r2 as publish  # noqa: E402
import query_interventions as v1  # noqa: E402
import query_v2 as v2  # noqa: E402
import result_extraction_contract as contract  # noqa: E402
from ctgov_indicator_context import indicator_key  # noqa: E402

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


# --- result_extraction_contract ------------------------------------------------------


def test_number_accepts_in_range_values_and_returns_none():
    assert contract.number(5, "n") is None
    assert contract.number(0.5, "x", 0, 1) is None
    assert contract.number(3, "n", integer=True) is None


@pytest.mark.parametrize("value", [True, "5", None, float("nan"), float("inf")])
def test_number_rejects_non_finite_or_non_numeric_values(value):
    with pytest.raises(ValueError, match="^n must be a finite number$"):
        contract.number(value, "n")


def test_number_integer_flag_rejects_floats_even_whole_ones():
    with pytest.raises(ValueError, match="^n must be an integer$"):
        contract.number(2.0, "n", integer=True)


def test_number_range_limits_are_inclusive():
    contract.number(1, "n", 1, 3)
    contract.number(3, "n", 1, 3)
    with pytest.raises(ValueError, match="^n is out of range$"):
        contract.number(0, "n", 1, 3)
    with pytest.raises(ValueError, match="^n is out of range$"):
        contract.number(4, "n", 1, 3)


def reported_arm(**extra):
    arm = {
        "status": "reported",
        "arm": "Treatment",
        "timepoint": "12 weeks",
        "source_locator": "Table 2",
        "n": 20,
    }
    arm.update(extra)
    return arm


def test_validate_arm_accepts_a_reported_arm_with_counts():
    assert contract.validate_arm(reported_arm(events=4, percent=20)) is None


def test_validate_arm_accepts_continuous_statistics_with_unit_and_sd_source():
    arm = reported_arm(mean=1.5, sd=0.5, sd_source="study-sample", unit="kg")
    assert contract.validate_arm(arm) is None


@pytest.mark.parametrize("arm", [None, [], {}, {"status": "guess"}])
def test_validate_arm_requires_an_explicit_status(arm):
    with pytest.raises(ValueError, match="^Arm statistic requires an explicit status$"):
        contract.validate_arm(arm)


@pytest.mark.parametrize("key", ["arm", "timepoint", "source_locator"])
def test_validate_arm_requires_nonblank_identifying_text(key):
    arm = reported_arm()
    arm[key] = "   "
    with pytest.raises(ValueError, match=f"^Arm statistic requires {key}$"):
        contract.validate_arm(arm)
    del arm[key]
    with pytest.raises(ValueError, match=f"^Arm statistic requires {key}$"):
        contract.validate_arm(arm)


def test_validate_arm_missing_status_needs_a_reason_and_no_numbers():
    base = {"status": "not-reported", "arm": "A", "timepoint": "T", "source_locator": "L"}
    assert contract.validate_arm({**base, "reason": "not in paper"}) is None
    message = "^Missing arm statistic requires reason and no invented numbers$"
    with pytest.raises(ValueError, match=message):
        contract.validate_arm(base)
    with pytest.raises(ValueError, match=message):
        contract.validate_arm({**base, "reason": "x", "n": 5})


def test_validate_arm_reported_status_needs_some_measurement():
    arm = reported_arm()
    del arm["n"]
    with pytest.raises(ValueError, match="^Reported arm statistic requires a measurement$"):
        contract.validate_arm(arm)


def test_validate_arm_counts_must_be_whole_numbers_in_range():
    with pytest.raises(ValueError, match="^n must be an integer$"):
        contract.validate_arm(reported_arm(n=2.5))
    with pytest.raises(ValueError, match="^n is out of range$"):
        contract.validate_arm(reported_arm(n=0))
    with pytest.raises(ValueError, match="^events is out of range$"):
        contract.validate_arm(reported_arm(events=-1))


def test_validate_arm_events_need_a_denominator_and_cannot_exceed_it():
    message = "^Events require a matching denominator and cannot exceed it$"
    with pytest.raises(ValueError, match=message):
        contract.validate_arm(reported_arm(events=21))
    arm = reported_arm(events=1)
    del arm["n"]
    with pytest.raises(ValueError, match=message):
        contract.validate_arm(arm)
    assert contract.validate_arm(reported_arm(events=20)) is None


def test_validate_arm_percent_must_be_between_zero_and_one_hundred():
    assert contract.validate_arm(reported_arm(percent=100)) is None
    with pytest.raises(ValueError, match="^percent is out of range$"):
        contract.validate_arm(reported_arm(percent=100.5))


def test_validate_arm_sd_needs_known_source_and_unit_and_nonnegative_value():
    with pytest.raises(ValueError, match="^sd is out of range$"):
        contract.validate_arm(reported_arm(sd=-1, sd_source="study-sample", unit="kg"))
    with pytest.raises(ValueError, match="^SD requires its source$"):
        contract.validate_arm(reported_arm(sd=1, unit="kg"))
    with pytest.raises(ValueError, match="^SD requires its source$"):
        contract.validate_arm(reported_arm(sd=1, sd_source="guess", unit="kg"))
    with pytest.raises(ValueError, match="^Continuous arm statistic requires unit$"):
        contract.validate_arm(reported_arm(mean=2))
    with pytest.raises(ValueError, match="^mean must be a finite number$"):
        contract.validate_arm(reported_arm(mean="2", unit="kg"))


# --- live_result_identity ------------------------------------------------------------

STUDY = "NCT99999991"


def make_outcome(**extra):
    outcome = {
        "title": "Length at follow up",
        "unitOfMeasure": "cm",
        "paramType": "MEAN",
        "classes": [],
    }
    outcome.update(extra)
    return outcome


def two_cell_outcome():
    return make_outcome(
        classes=[
            {"title": "Boys", "categories": [{"title": "Low"}, {"title": "High"}]},
            {"title": "Girls", "categories": [{"title": "Low"}]},
        ]
    )


INDICATOR_TTL = """
ex:LengthIndicator a ue:Indicator ; skos:prefLabel "Length" , "Taille"@fr ;
    ue:measures ex:StateB , ex:StateA ;
    skos:definition "Defined length." ;
    skos:scopeNote "Note one" .
ex:NoStates a ue:Indicator ; skos:prefLabel "Empty" .
ex:Unlabelled a ue:Indicator ; ue:measures ex:StateA .
ex:NotAnIndicator skos:prefLabel "Skipped" .
"""


def crosswalk_ttl(entries: dict[str, list[str]]) -> str:
    lines = []
    for number_, (raw, targets) in enumerate(entries.items()):
        escaped = raw.replace("\\", "\\\\").replace('"', '\\"')
        match = " ; ".join(f"skos:exactMatch <{t}>" for t in targets)
        lines.append(f'ex:entry{number_} ue:rawText "{escaped}" ; {match} .')
    return TTL_PREFIXES + "\n".join(lines)


@pytest.fixture
def identity_root(monkeypatch, tmp_path):
    """A throw-away repository root holding small reviewed vocabularies."""
    (tmp_path / "vocabularies" / "crosswalks").mkdir(parents=True)
    monkeypatch.setattr(identity, "ROOT", tmp_path)
    identity._load.cache_clear()
    identity._interventions.cache_clear()
    identity._preferred_labels.cache_clear()
    yield tmp_path
    identity._load.cache_clear()
    identity._interventions.cache_clear()
    identity._preferred_labels.cache_clear()


def write_indicators(root: Path, mappings: dict[str, list[str]], indicators: str = INDICATOR_TTL):
    (root / "vocabularies" / "crosswalks" / "ctgov-indicators-crosswalk.ttl").write_text(
        crosswalk_ttl(mappings), encoding="utf-8"
    )
    (root / "vocabularies" / "indicators.ttl").write_text(
        TTL_PREFIXES + indicators, encoding="utf-8"
    )


LENGTH = "http://example.invalid/LengthIndicator"


def test_identity_load_reads_mappings_and_indicator_definitions(identity_root):
    write_indicators(
        identity_root,
        {"raw one": [LENGTH, "http://example.invalid/Other"], "raw two": [LENGTH]},
    )
    mappings, definitions = identity._load(
        identity.signature(
            [
                identity_root / "vocabularies/crosswalks/ctgov-indicators-crosswalk.ttl",
                identity_root / "vocabularies/indicators.ttl",
            ]
        )
    )
    assert mappings["raw one"] == {
        URIRef(LENGTH),
        URIRef("http://example.invalid/Other"),
    }
    assert set(definitions) == {
        LENGTH,
        "http://example.invalid/NoStates",
        "http://example.invalid/Unlabelled",
    }
    assert definitions[LENGTH]["states"] == [
        "http://example.invalid/StateA",
        "http://example.invalid/StateB",
    ]
    assert definitions[LENGTH]["definition"] == "Defined length."
    assert definitions[LENGTH]["scope_notes"] == ["Note one"]
    assert definitions[LENGTH]["label"] in {"Length", "Taille"}
    assert definitions["http://example.invalid/Unlabelled"]["label"] == "Unlabelled"
    assert definitions["http://example.invalid/NoStates"]["states"] == []


def test_identities_reads_the_two_files_under_the_repository_root(identity_root):
    write_indicators(identity_root, {"only": [LENGTH]})
    mappings, definitions = identity.identities()
    assert list(mappings) == ["only"]
    assert LENGTH in definitions


def indicators_for(root: Path, outcome: dict, extra_keys: dict[str, list[str]] | None = None):
    mappings = {indicator_key(STUDY, outcome): [LENGTH]}
    mappings.update(extra_keys or {})
    write_indicators(root, mappings)


def test_contextual_measure_returns_definition_with_unit_family_and_key(identity_root):
    outcome = make_outcome()
    indicators_for(identity_root, outcome)
    result = identity.contextual_measure(STUDY, outcome)
    assert result == {
        "indicator": LENGTH,
        "label": result["label"],
        "states": ["http://example.invalid/StateA", "http://example.invalid/StateB"],
        "definition": "Defined length.",
        "scope_notes": ["Note one"],
        "unit": "cm",
        "family": "length",
        "quantity": result["label"],
        "change": False,
        "contextual": True,
        "identity_key": indicator_key(STUDY, outcome),
    }


def test_contextual_measure_is_none_without_a_reviewed_mapping(identity_root):
    outcome = make_outcome()
    write_indicators(identity_root, {})
    assert identity.contextual_measure(STUDY, outcome) is None


def test_contextual_measure_is_none_when_the_mapping_has_two_targets(identity_root):
    outcome = make_outcome()
    write_indicators(
        identity_root,
        {indicator_key(STUDY, outcome): [LENGTH, "http://example.invalid/NoStates"]},
    )
    assert identity.contextual_measure(STUDY, outcome) is None


def test_contextual_measure_is_none_when_the_indicator_lacks_states(identity_root):
    outcome = make_outcome()
    write_indicators(
        identity_root, {indicator_key(STUDY, outcome): ["http://example.invalid/NoStates"]}
    )
    assert identity.contextual_measure(STUDY, outcome) is None
    write_indicators(
        identity_root, {indicator_key(STUDY, outcome): ["http://example.invalid/Missing"]}
    )
    identity._load.cache_clear()
    assert identity.contextual_measure(STUDY, outcome) is None


@pytest.mark.parametrize(
    "unit,statistic,family",
    [
        ("Z-score", "MEDIAN", "standardized_score"),
        ("  Units  on a  Scale ", "NUMBER", "score"),
        ("participants", "COUNT_OF_PARTICIPANTS", "participant_count"),
        ("percentage of participants", "NUMBER", "participant_percentage"),
        ("cm/year", "LEAST_SQUARES_MEAN", "length_rate"),
    ],
)
def test_contextual_measure_maps_unit_text_to_a_quantity_family(
    identity_root, unit, statistic, family
):
    outcome = make_outcome(unitOfMeasure=unit, paramType=statistic)
    indicators_for(identity_root, outcome)
    result = identity.contextual_measure(STUDY, outcome)
    assert result["family"] == family
    assert result["unit"] == unit


@pytest.mark.parametrize(
    "unit,statistic",
    [
        ("furlongs", "MEAN"),
        ("cm", "COUNT_OF_PARTICIPANTS"),
        ("cm", None),
        ("participants", "MEAN"),
        ("percentage of participants", "MEAN"),
    ],
)
def test_contextual_measure_refuses_unknown_units_and_mismatched_statistics(
    identity_root, unit, statistic
):
    outcome = make_outcome(unitOfMeasure=unit, paramType=statistic)
    indicators_for(identity_root, outcome)
    assert identity.contextual_measure(STUDY, outcome) is None


def test_contextual_measure_flags_explicit_change_only_for_unlabelled_single_cell(identity_root):
    unlabelled = [{"categories": [{}]}]
    outcome = make_outcome(
        title="Change from baseline in length", classes=unlabelled
    )
    indicators_for(identity_root, outcome)
    assert identity.contextual_measure(STUDY, outcome)["change"] is True

    labelled = make_outcome(
        title="Change from baseline in length",
        classes=[{"title": "Boys", "categories": [{}]}],
    )
    indicators_for(identity_root, labelled)
    identity._load.cache_clear()
    assert identity.contextual_measure(STUDY, labelled)["change"] is False

    plain = make_outcome(classes=unlabelled)
    indicators_for(identity_root, plain)
    identity._load.cache_clear()
    assert identity.contextual_measure(STUDY, plain)["change"] is False


def test_contextual_measure_reads_change_from_the_unit_text(identity_root):
    outcome = make_outcome(unitOfMeasure="Change in z score", paramType="MEAN", classes=[{"categories": [{}]}])
    indicators_for(identity_root, outcome)
    result = identity.contextual_measure(STUDY, outcome)
    assert (result["family"], result["change"]) == ("standardized_score", True)


def test_scoped_measure_uses_the_outcome_level_mapping_when_no_scoped_one_exists(identity_root):
    outcome = two_cell_outcome()
    indicators_for(identity_root, outcome)
    result = identity.scoped_measure(STUDY, outcome, 0, 0)
    assert result["identity_key"] == indicator_key(STUDY, outcome)


def test_scoped_measure_refuses_when_outcome_and_scoped_mappings_overlap(identity_root):
    outcome = two_cell_outcome()
    indicators_for(
        identity_root, outcome, {indicator_key(STUDY, outcome, 0): [LENGTH]}
    )
    assert identity.scoped_measure(STUDY, outcome, 0, 0) is None


def test_scoped_measure_prefers_a_category_mapping_and_refuses_when_class_also_maps(identity_root):
    outcome = two_cell_outcome()
    category_only = {indicator_key(STUDY, outcome, 0, 1): [LENGTH]}
    write_indicators(identity_root, category_only)
    result = identity.scoped_measure(STUDY, outcome, 0, 1)
    assert result["identity_key"] == indicator_key(STUDY, outcome, 0, 1)
    assert identity.scoped_measure(STUDY, outcome, 0, 0) is None

    both = {
        indicator_key(STUDY, outcome, 0): [LENGTH],
        indicator_key(STUDY, outcome, 0, 1): [LENGTH],
    }
    write_indicators(identity_root, both)
    identity._load.cache_clear()
    assert identity.scoped_measure(STUDY, outcome, 0, 1) is None


def test_scoped_measure_falls_back_to_a_class_level_mapping(identity_root):
    outcome = two_cell_outcome()
    write_indicators(identity_root, {indicator_key(STUDY, outcome, 1): [LENGTH]})
    result = identity.scoped_measure(STUDY, outcome, 1, 0)
    assert result["identity_key"] == indicator_key(STUDY, outcome, 1)
    assert identity.scoped_measure(STUDY, outcome, 0, 0) is None


def test_has_scoped_identity_checks_every_class_and_category(identity_root):
    outcome = two_cell_outcome()
    write_indicators(identity_root, {})
    assert identity.has_scoped_identity(STUDY, outcome) is False

    write_indicators(identity_root, {indicator_key(STUDY, outcome, 1): [LENGTH]})
    identity._load.cache_clear()
    assert identity.has_scoped_identity(STUDY, outcome) is True

    write_indicators(identity_root, {indicator_key(STUDY, outcome, 0, 1): [LENGTH]})
    identity._load.cache_clear()
    assert identity.has_scoped_identity(STUDY, outcome) is True

    write_indicators(identity_root, {indicator_key(STUDY, outcome): [LENGTH]})
    identity._load.cache_clear()
    assert identity.has_scoped_identity(STUDY, outcome) is False


def test_has_scoped_identity_is_false_for_an_outcome_without_classes(identity_root):
    write_indicators(identity_root, {})
    assert identity.has_scoped_identity(STUDY, make_outcome()) is False


def test_reviewed_interventions_lists_sorted_targets_with_labels(identity_root):
    crosswalks = identity_root / "vocabularies" / "crosswalks"
    (crosswalks / "ctgov-interventions-crosswalk.ttl").write_text(
        crosswalk_ttl(
            {
                "raw drug": [
                    "http://example.invalid/Zinc",
                    "http://example.invalid/Iron",
                    "http://example.invalid/Unlabelled",
                ]
            }
        ),
        encoding="utf-8",
    )
    (identity_root / "vocabularies" / "interventions.ttl").write_text(
        TTL_PREFIXES
        + 'ex:Zinc skos:prefLabel "Zinc supplement" .\n'
        + 'ex:Iron skos:prefLabel "Iron supplement" .\n',
        encoding="utf-8",
    )
    (identity_root / "vocabularies" / "indicators.ttl").write_text(
        TTL_PREFIXES, encoding="utf-8"
    )
    assert identity.reviewed_interventions() == {
        "raw drug": [
            ("http://example.invalid/Iron", "Iron supplement"),
            ("http://example.invalid/Unlabelled", "Unlabelled"),
            ("http://example.invalid/Zinc", "Zinc supplement"),
        ]
    }


# --- load_fuseki.build_parser --------------------------------------------------------


def test_load_fuseki_parser_defaults(monkeypatch):
    monkeypatch.delenv("UE_GRAPH_VERSION_MANIFEST", raising=False)
    args = load_fuseki.build_parser().parse_args([])
    assert args.graph_store_url == load_fuseki.DEFAULT_GRAPH_STORE_URL
    assert args.taxonomy_only is False
    assert args.skip_existing_raw is False
    assert args.version_manifest == load_fuseki.DEFAULT_VERSION_MANIFEST


def test_load_fuseki_parser_reads_flags_and_converts_the_manifest_to_a_path(tmp_path):
    manifest = tmp_path / "versions.json"
    args = load_fuseki.build_parser().parse_args(
        [
            "--graph-store-url",
            "http://database.invalid:3030/ue/data",
            "--taxonomy-only",
            "--skip-existing-raw",
            "--version-manifest",
            str(manifest),
        ]
    )
    assert args.graph_store_url == "http://database.invalid:3030/ue/data"
    assert args.taxonomy_only is True
    assert args.skip_existing_raw is True
    assert args.version_manifest == manifest


def test_load_fuseki_parser_takes_the_manifest_default_from_the_environment(monkeypatch):
    monkeypatch.setenv("UE_GRAPH_VERSION_MANIFEST", "/made/up/manifest.json")
    args = load_fuseki.build_parser().parse_args([])
    assert args.version_manifest == Path("/made/up/manifest.json")


def test_load_fuseki_parser_rejects_unknown_options():
    with pytest.raises(SystemExit):
        load_fuseki.build_parser().parse_args(["--drop-everything"])


# --- publish_crosswalks_to_r2._print_local_list --------------------------------------


def test_print_local_list_prints_one_tab_separated_line_per_file_and_a_count(
    tmp_path, capsys
):
    first = tmp_path / "a.ttl"
    first.write_bytes(b"abc")
    second = tmp_path / "b.ttl"
    second.write_bytes(b"")
    objects = [
        publish.CanonicalObject("vocab/a.ttl", first, "active/a.ttl"),
        publish.CanonicalObject("vocab/b.ttl", second, "active/b.ttl"),
    ]
    publish._print_local_list(objects)
    assert capsys.readouterr().out == (
        "vocab/a.ttl\tactive/a.ttl\t3\t"
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\n"
        "vocab/b.ttl\tactive/b.ttl\t0\t"
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855\n"
        "canonical_count\t2\n"
    )


def test_print_local_list_with_no_files_prints_only_the_count(capsys):
    publish._print_local_list([])
    assert capsys.readouterr().out == "canonical_count\t0\n"
