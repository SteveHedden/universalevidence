"""Direct tests for small helpers in the three largest modules.

Each function here takes values and returns values: no database, no network,
no files. They were only ever exercised through whole-request tests, so a
change to one of them could pass unnoticed. These tests state what each one
does today, so the helpers can later be moved into smaller modules with a
check that nothing changed.
"""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDFS, SKOS

from api.routes import graph_v2
import scripts.query_v2 as query_v2

v1 = query_v2.v1

AEA_PAGE = "https://www.socialscienceregistry.org/trials/"
DIGEST = "ab" * 32

TREE = "https://example.org/t/"
ROOT, ALPHA, ALPHA_ONE, BETA, OTHER = (
    f"{TREE}Root", f"{TREE}Alpha", f"{TREE}AlphaOne", f"{TREE}Beta", f"{TREE}Other"
)


def _small_tree() -> Graph:
    """Root has alpha and Beta beneath it; Alpha has Alpha one; Other stands alone."""
    graph = Graph()
    for uri, label in ((ROOT, "Root"), (ALPHA, "alpha"), (BETA, "Beta")):
        graph.add((URIRef(uri), SKOS.prefLabel, Literal(label)))
    graph.add((URIRef(ALPHA_ONE), RDFS.label, Literal("Alpha one")))
    for child, parent in ((ALPHA, ROOT), (BETA, ROOT), (ALPHA_ONE, ALPHA)):
        graph.add((URIRef(child), SKOS.broader, URIRef(parent)))
    return graph


@pytest.fixture
def small_tree(monkeypatch):
    graph = _small_tree()
    monkeypatch.setattr(query_v2, "_local_taxonomy_graph", lambda _name: graph)
    return graph


# ---- scripts/query_interventions.py -------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cash transfer", "cash transfer"),
        ("  cash \t transfer\r\n", "cash transfer"),
        ("", ""),
    ],
)
def test_crosswalk_key_collapses_white_space(text, expected):
    assert v1._normalize_xwalk_key(text) == expected


def test_source_key_is_the_last_path_part():
    assert v1.source_key("https://universalevidence.com/sources/ctgov") == "ctgov"
    assert v1.source_key("https://universalevidence.com/sources/aea/") == "aea"
    assert v1.source_key("isrctn") == "isrctn"


def test_local_name_reads_past_slash_or_hash():
    assert v1.local_name("http://id.nlm.nih.gov/mesh/D008288") == "D008288"
    assert v1.local_name("https://example.org/vocab#Stunting") == "Stunting"
    assert v1.local_name("https://example.org/vocab/Stunting/") == "Stunting"


def test_study_id_is_the_part_after_the_last_underscore():
    assert v1.extract_study_id("https://example.org/study_AEARCTR-0001234") == "AEARCTR-0001234"
    assert v1.extract_study_id("no-underscore") == "no-underscore"


@pytest.mark.parametrize("extract", [v1.extract_study_year, v1.extract_ctgov_year])
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2019-03-01", 2019), ("2019", 2019), ("March 2019", None), ("", None), (None, None)],
)
def test_year_is_read_from_the_first_four_characters(extract, raw, expected):
    assert extract(raw) == expected


@pytest.mark.parametrize("extract", [v1.extract_study_year, v1.extract_ctgov_year])
def test_a_shorter_run_of_digits_is_also_returned_as_a_year(extract):
    # Today's behaviour, recorded rather than endorsed: nothing checks that
    # there are four digits, so "201" comes back as the year 201.
    assert extract("201") == 201


def test_outcome_objects_keep_only_filled_extras():
    assert v1.prespecified_outcome("Height", time_frame="12 months", description=None) == {
        "type": "pre-specified-measure",
        "measure": "Height",
        "time_frame": "12 months",
    }


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("http://id.nlm.nih.gov/mesh/D008288", "D008288"),
        ("http://id.nlm.nih.gov/mesh/C000657245", None),
        ("http://id.nlm.nih.gov/mesh/Dabc", None),
    ],
)
def test_mesh_descriptor_id_accepts_only_d_numbers(uri, expected):
    assert v1.mesh_descriptor_id(uri) == expected


def test_measurement_summary_joins_groups_then_classes():
    outcome = {
        "unitOfMeasure": "cm",
        "groups": [
            {"id": "OG000", "measurements": [{"value": "4.2", "spread": "1.1"}, {"value": None}]},
            {"measurements": [{"value": 3, "unitOfMeasure": "mm"}]},
        ],
        "classes": [
            {
                "title": "Girls",
                "categories": [
                    {"measurements": [{"value": "7"}]},
                    {"title": "Under five", "measurements": [{"value": "9", "unitOfMeasure": "kg"}]},
                ],
            }
        ],
    }
    assert v1.summarize_ctgov_measurements(outcome) == (
        "OG000 4.2 (1.1) cm; 3 mm; Girls 7 cm; Under five 9 kg"
    )


def test_measurement_summary_is_none_without_values():
    assert v1.summarize_ctgov_measurements({}) is None
    assert v1.summarize_ctgov_measurements({"groups": None, "classes": None}) is None
    assert v1.summarize_ctgov_measurements({"groups": [{"id": "OG000", "measurements": [{}]}]}) is None


@pytest.mark.parametrize(
    ("stats", "expected"),
    [
        (None, None),
        ([], None),
        ("3 of 40", "3 of 40"),
        (7, "7"),
        ({"groupId": "EG000", "numEvents": 0, "numAffected": 2, "numAtRisk": 40}, "EG000 events=0 affected=2 at risk=40"),
        ([{"groupId": "EG000", "numAffected": 2}, "free text", {}, {"numAtRisk": 5}], "EG000 affected=2; free text; at risk=5"),
        ([{}], None),
    ],
)
def test_adverse_event_summary(stats, expected):
    assert v1.summarize_ctgov_adverse_event_stats(stats) == expected


@pytest.mark.parametrize(
    ("identifier", "study_uri", "expected"),
    [
        (f"{AEA_PAGE}1234", None, f"{AEA_PAGE}1234"),
        ("AEARCTR-0001234", None, f"{AEA_PAGE}1234"),
        (None, "https://universalevidence.com/evidence/aea_AEARCTR-0000042", f"{AEA_PAGE}42"),
        ("  ", "AEARCTR-0000007", f"{AEA_PAGE}7"),
        ("https://example.org/trials/1234", None, None),
        (None, None, None),
    ],
)
def test_aea_link_is_a_registry_page_or_nothing(identifier, study_uri, expected):
    assert v1._aea_external_url(identifier, study_uri) == expected


@pytest.mark.parametrize(
    ("study_id", "expected"),
    [
        ("NCT01234567", "https://clinicaltrials.gov/study/NCT01234567"),
        ("ISRCTN12345678", "https://www.isrctn.com/ISRCTN12345678"),
        ("CTRI/2020/01/022222", "https://trialsearch.who.int/Trial2.aspx?TrialID=CTRI%2F2020%2F01%2F022222"),
        ("EUCTR2019-001234-56-DE", "https://www.clinicaltrialsregister.eu/ctr-search/trial/2019-001234-56/DE"),
        ("EUCTR", None),
        ("UNKNOWN-1", None),
    ],
)
def test_who_link_by_registry_prefix(study_id, expected):
    assert v1._who_ictrp_external_url(study_id) == expected


@pytest.mark.parametrize("build", [v1._build_aea_outcomes, v1._build_matched_outcomes])
def test_outcome_list_carries_the_first_matched_concept(build):
    assert build("  ") == []
    assert build(None) == []
    assert build(" Height ") == [{"type": "pre-specified-measure", "measure": "Height"}]
    assert build("Height", [("https://example.org/a", "A"), ("https://example.org/b", "B")]) == [
        {
            "type": "pre-specified-measure",
            "measure": "Height",
            "state_concept": "A",
            "state_concept_uri": "https://example.org/a",
        }
    ]


# ---- scripts/query_v2.py -------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("CT.gov", "ctgov"),
        (" ClinicalTrials.gov ", "ctgov"),
        ("AEA RCT Registry", "aea"),
        ("https://universalevidence.com/sources/isrctn/", "isrctn"),
        ("something else", "something else"),
        (None, ""),
    ],
)
def test_canonical_source(value, expected):
    assert query_v2.canonical_source(value) == expected


def test_study_key_prefers_the_given_source():
    row = {"source": "CT.gov", "study_id": " NCT01 "}
    assert query_v2.study_key(row) == ("ctgov", "NCT01")
    assert query_v2.study_key(row, "aea") == ("aea", "NCT01")
    assert query_v2.study_key({}) == ("", "")


def test_rows_by_study_groups_copies_and_drops_rows_without_an_id():
    first = {"study_id": "A", "n": 1}
    rows = [first, {"study_id": "B"}, {"study_id": ""}, {"study_id": "A", "n": 2}]
    grouped = query_v2.rows_by_study(rows, "aea")
    assert grouped == {
        ("aea", "A"): [{"study_id": "A", "n": 1}, {"study_id": "A", "n": 2}],
        ("aea", "B"): [{"study_id": "B"}],
    }
    assert grouped[("aea", "A")][0] is not first


def test_branch_rows_are_stamped_only_when_attribution_is_on():
    rows = [{"study_id": "A"}]
    spec = {"state": "https://example.org/s"}
    assert query_v2._graph_branch_rows(rows, spec) == [{"study_id": "A"}]
    token = query_v2._GRAPH_ATTRIBUTION.set(True)
    try:
        assert query_v2._graph_branch_rows(rows, {}) == [{"study_id": "A"}]
        assert query_v2._graph_branch_rows(rows, spec) == [
            {
                "study_id": "A",
                "query_matches": [
                    {
                        "selected_root": "https://example.org/s",
                        "retrieval_basis": "search",
                        "retrieval_role": None,
                    }
                ],
            }
        ]
    finally:
        query_v2._GRAPH_ATTRIBUTION.reset(token)
    assert rows == [{"study_id": "A"}]


def test_outcome_identity():
    assert query_v2._outcome_identity("Height") == "Height"
    assert query_v2._outcome_identity({"type": "t", "measure": "m", "role": None, "other": "x"}) == "t|m||||||"


def test_merge_api_results_keeps_distinct_rows_and_flags_version_differences():
    untouched = {"api_results": {"rows": [{"a": 1}], "sha256": "x"}}
    query_v2.merge_api_results(untouched, {})
    assert untouched == {"api_results": {"rows": [{"a": 1}], "sha256": "x"}}

    empty: dict = {}
    incoming = {"api_results": {"rows": [{"a": 1}], "sha256": "x"}}
    query_v2.merge_api_results(empty, incoming)
    assert empty == incoming
    assert empty["api_results"] is not incoming["api_results"]

    same = {"api_results": {"rows": [{"a": 1}], "coverage": ["one"], "sha256": "x"}}
    query_v2.merge_api_results(
        same, {"api_results": {"rows": [{"a": 1}, {"a": 2}], "coverage": ["two"], "sha256": "x"}}
    )
    assert same == {
        "api_results": {"rows": [{"a": 1}, {"a": 2}], "coverage": ["one", "two"], "sha256": "x"}
    }

    different = {"api_results": {"rows": [], "sha256": "x"}}
    query_v2.merge_api_results(different, {"api_results": {"rows": [], "sha256": "y"}})
    assert different["api_results"]["source_versions_differ"] is True


def test_quoted_or_skips_empty_terms():
    assert query_v2._quoted_or(["cash transfer", "", "grant"]) == '"cash transfer" OR "grant"'
    assert query_v2._quoted_or([]) == ""


def test_isrctn_phrase_quotes_only_values_with_a_space():
    assert query_v2._isrctn_phrase("condition", "malaria") == "condition: malaria"
    assert query_v2._isrctn_phrase("condition", "severe malaria") == 'condition: "severe malaria"'


def test_direct_keys_follow_each_registry():
    raw = " Cash \t transfer "
    assert query_v2._source_direct_intervention_key("who-ictrp", raw) == raw
    assert query_v2._source_direct_intervention_key("ctgov", raw) == "Cash transfer"
    assert query_v2._source_direct_intervention_key("aea", raw) == "Cash transfer"
    assert query_v2._source_direct_state_key("who-ictrp", raw) == raw
    assert query_v2._source_direct_state_key("ctgov", raw) == raw
    assert query_v2._source_direct_state_key("aea", raw) == "Cash transfer"
    assert query_v2._source_direct_state_key("isrctn", 7) == "7"


def test_mapped_addresses_are_a_tuple_without_repeats():
    one, two = "https://example.org/one", "https://example.org/two"
    crosswalk = {"cash transfer": one, "grant": [two, one, two, ""], " exact ": [two]}
    for mapped in (query_v2._mapped_intervention_uris, query_v2._mapped_state_uris):
        assert mapped(crosswalk, " cash  transfer ") == (one,)
        assert mapped(crosswalk, "grant") == (two, one)
        assert mapped(crosswalk, "absent") == ()
    for mapped in (query_v2._mapped_source_intervention_uris, query_v2._mapped_source_state_uris):
        assert mapped("aea", crosswalk, " cash  transfer ") == (one,)
        assert mapped("who-ictrp", crosswalk, " cash  transfer ") == ()
        assert mapped("who-ictrp", crosswalk, " exact ") == (two,)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, ()),
        (("https://example.org/a", "A"), (("https://example.org/a", "A"),)),
        ([("https://example.org/a", "A"), ("", "skipped"), ("only-one",)], (("https://example.org/a", "A"),)),
        ((("https://example.org/a", "A"), ("https://example.org/b", "B")), (("https://example.org/a", "A"), ("https://example.org/b", "B"))),
        ([], ()),
    ],
)
def test_concept_match_sequence(value, expected):
    assert query_v2._concept_match_sequence(value) == expected


# ---- api/routes/graph_v2.py ----------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [(DIGEST, DIGEST), (f" {DIGEST.upper()} ", DIGEST), ("ab" * 31, None), ("zz" * 32, None), (None, None)],
)
def test_valid_version_is_sixty_four_hex_characters(value, expected):
    assert graph_v2._valid_version(value) == expected


def test_edge_ids_are_short_hashes_of_the_schema_kind_and_ends():
    def expected(kind, first, second):
        text = f"{graph_v2.SCHEMA_VERSION}|{kind}|{first}|{second}"
        return hashlib.sha256(text.encode()).hexdigest()[:32]

    assert graph_v2.stable_hierarchy_edge_id("p", "c") == "gh-" + expected("hierarchy", "p", "c")
    assert graph_v2.stable_evidence_edge_id("s", "i") == "ge-" + expected("evidence", "s", "i")
    assert graph_v2.stable_evidence_edge_id("s", "i") != graph_v2.stable_evidence_edge_id("i", "s")


def test_support_counts():
    supports = [{"category": "both"}, {"category": "search_only"}, {"category": "both"}]
    assert graph_v2._support_counts(supports) == {"search_only": 1, "mapping_only": 0, "both": 2}
    assert graph_v2._support_counts([]) == {"search_only": 0, "mapping_only": 0, "both": 0}
    with pytest.raises(KeyError):
        graph_v2._support_counts([{"category": "other"}])


def test_failed_source_meta():
    meta = graph_v2._failed_source_meta("timeout")
    assert meta["status"] == "error"
    assert meta["coverage"] == "none"
    assert meta["reason"] == "timeout"
    assert meta["truncated"] is True
    assert meta["approximate"] is True
    assert meta["budget_exhausted"] is False
    assert meta["returned_unique_studies"] == 0
    budget = graph_v2._failed_source_meta("budget_exhausted", status="partial")
    assert budget["status"] == "partial"
    assert budget["budget_exhausted"] is True


def test_edge_record_points_from_intervention_to_state():
    record = graph_v2._edge_record("s", "i", "Cash")
    assert record["id"] == graph_v2.stable_evidence_edge_id("s", "i")
    assert (record["kind"], record["source"], record["target"], record["label"]) == ("evidence", "i", "s", "Cash")
    assert record["study_keys"] == set()
    assert record["support_provenance"] == {}
    assert record["source_studies"]["aea"] == set()
    assert record["design_counts"]["rct"] == 0


def test_positive_source_counts_drop_zeroes():
    assert graph_v2._positive_edge_source_counts({"aea": 2, "ctgov": 0, "isrctn": "3"}) == {"aea": 2, "isrctn": 3}


@pytest.mark.parametrize("counts", [{}, {"aea": 0}, {"elsewhere": 1}, {"aea": "many"}, {"aea": None}])
def test_bad_source_counts_are_a_server_error(counts):
    with pytest.raises(HTTPException) as raised:
        graph_v2._positive_edge_source_counts(counts)
    assert raised.value.status_code == 500


def test_membership_digests_are_lower_cased_and_sorted():
    result = graph_v2._edge_source_membership_digests(
        {"ctgov": DIGEST.upper(), "aea": DIGEST}, {"aea": 1, "ctgov": 2}
    )
    assert result == {"aea": DIGEST, "ctgov": DIGEST}
    assert list(result) == ["aea", "ctgov"]


@pytest.mark.parametrize(
    ("digests", "counts"),
    [
        ({"aea": "short"}, {"aea": 1}),
        ({"aea": 5}, {"aea": 1}),
        ({"aea": DIGEST}, {"aea": 1, "ctgov": 1}),
        ({"aea": DIGEST, "ctgov": DIGEST}, {"aea": 1}),
        ({"elsewhere": DIGEST}, {"elsewhere": 1}),
        (None, {"aea": 1}),
    ],
)
def test_bad_membership_digests_are_a_server_error(digests, counts):
    with pytest.raises(HTTPException) as raised:
        graph_v2._edge_source_membership_digests(digests, counts)
    assert raised.value.status_code == 500


# ---- choosing among mapped concepts (scripts/query_v2.py) -----------------


def test_study_limit_is_higher_for_ctgov():
    assert query_v2.source_study_limit("ctgov") == query_v2.CTGOV_STUDY_LIMIT
    assert query_v2.source_study_limit("aea") == query_v2.UNIQUE_STUDY_LIMIT
    assert query_v2.CTGOV_STUDY_LIMIT > query_v2.UNIQUE_STUDY_LIMIT


def test_direct_matches_without_a_root_are_distinct_and_sorted():
    candidates = [(BETA, "first"), (ALPHA, "Alpha"), ("", "no address"), (BETA, "last")]
    assert query_v2._direct_taxonomy_matches(candidates, None, "states.ttl") == [
        (ALPHA, "Alpha"),
        (BETA, "last"),
    ]


def test_direct_matches_keep_the_root_and_everything_beneath_it(small_tree):
    candidates = [(ALPHA_ONE, "Alpha one"), (ALPHA, "Alpha"), (BETA, "beta"), (OTHER, "Other")]
    matches = query_v2._direct_taxonomy_matches
    assert matches(candidates, ALPHA, "states.ttl") == [(ALPHA, "Alpha"), (ALPHA_ONE, "Alpha one")]
    assert matches(candidates, ROOT, "states.ttl") == [
        (ALPHA, "Alpha"),
        (ALPHA_ONE, "Alpha one"),
        (BETA, "beta"),
    ]
    assert matches(candidates, OTHER, "states.ttl") == [(OTHER, "Other")]
    assert matches([(BETA, "beta")], ALPHA, "states.ttl") == []


def test_specific_matches_drop_a_concept_when_a_narrower_one_also_matched(small_tree):
    candidates = [(ALPHA, "Alpha"), (ALPHA_ONE, "Alpha one"), (BETA, "beta"), ("", "no address")]
    specific = query_v2._specific_taxonomy_matches
    assert specific(candidates, None, "states.ttl") == [(ALPHA_ONE, "Alpha one"), (BETA, "beta")]
    assert specific(candidates, ALPHA, "states.ttl") == [(ALPHA_ONE, "Alpha one")]
    assert specific(candidates, BETA, "states.ttl") == [(BETA, "beta")]
    assert specific([(ALPHA, "Alpha"), (BETA, "beta")], ROOT, "states.ttl") == [
        (ALPHA, "Alpha"),
        (BETA, "beta"),
    ]
    assert specific([], ROOT, "states.ttl") == []


def test_state_roles_without_any_root_keep_everything(small_tree):
    conditions = [(OTHER, "Other"), (ALPHA_ONE, "Alpha one")]
    outcomes = [(BETA, "beta")]
    assert query_v2._direct_state_role_matches(conditions, outcomes, {}) == (
        [(ALPHA_ONE, "Alpha one"), (OTHER, "Other")],
        [(BETA, "beta")],
        [(ALPHA_ONE, "Alpha one"), (BETA, "beta"), (OTHER, "Other")],
    )


def test_a_condition_root_leaves_outcomes_out(small_tree):
    conditions = [(OTHER, "Other"), (ALPHA_ONE, "Alpha one")]
    outcomes = [(ALPHA, "Alpha")]
    assert query_v2._direct_state_role_matches(conditions, outcomes, {"condition": ALPHA}) == (
        [(ALPHA_ONE, "Alpha one")],
        [],
        [(ALPHA_ONE, "Alpha one")],
    )
    assert query_v2._direct_state_role_matches(conditions, outcomes, {"outcome": ALPHA}) == (
        [],
        [(ALPHA, "Alpha")],
        [(ALPHA, "Alpha")],
    )


def test_a_state_root_applies_to_both_roles_and_adds_to_a_role_root(small_tree):
    conditions = [(OTHER, "Other"), (ALPHA_ONE, "Alpha one")]
    outcomes = [(BETA, "beta"), (ALPHA, "Alpha")]
    assert query_v2._direct_state_role_matches(conditions, outcomes, {"state": ROOT}) == (
        [(ALPHA_ONE, "Alpha one")],
        [(ALPHA, "Alpha"), (BETA, "beta")],
        [(ALPHA, "Alpha"), (ALPHA_ONE, "Alpha one"), (BETA, "beta")],
    )
    assert query_v2._direct_state_role_matches(
        conditions, outcomes, {"state": BETA, "condition": ALPHA}
    ) == (
        [(ALPHA_ONE, "Alpha one")],
        [(BETA, "beta")],
        [(ALPHA_ONE, "Alpha one"), (BETA, "beta")],
    )


def test_mapping_provenance_lists_conditions_then_outcomes():
    assert query_v2._mapping_provenance([(BETA, "beta"), (ALPHA, "Alpha")], [(BETA, "beta")]) == [
        {"uri": ALPHA, "role": "condition"},
        {"uri": BETA, "role": "condition"},
        {"uri": BETA, "role": "outcome"},
    ]


# ---- taxonomy tree for the graph page (api/routes/graph_v2.py) ------------


def test_label_falls_back_from_preferred_to_plain_to_the_address():
    graph = _small_tree()
    assert graph_v2._label(graph, URIRef(ALPHA)) == "alpha"
    assert graph_v2._label(graph, URIRef(ALPHA_ONE)) == "Alpha one"
    assert graph_v2._label(graph, URIRef(OTHER)) == "Other"
    assert graph_v2._label(graph, URIRef(f"{TREE}Unlabelled/")) == "Unlabelled"


def test_forest_is_listed_by_depth_then_label_whatever_the_case():
    forest = graph_v2._taxonomy_forest([ROOT], graph=_small_tree(), class_name="State", limit=10)
    assert [(node["id"], node["depth"], node["selected"]) for node in forest["nodes"]] == [
        (ROOT, 0, True),
        (ALPHA, 1, False),
        (BETA, 1, False),
        (ALPHA_ONE, 2, False),
    ]
    assert forest["nodes"][3] == {
        "id": ALPHA_ONE,
        "label": "Alpha one",
        "class": "State",
        "studyCount": 0,
        "depth": 2,
        "selected": False,
    }
    assert forest["pairs"] == [(ROOT, ALPHA), (ROOT, BETA), (ALPHA, ALPHA_ONE)]
    assert (forest["total"], forest["omitted"], forest["roots"]) == (4, 0, [ROOT])


def test_forest_limit_keeps_the_shallowest_and_counts_the_rest():
    forest = graph_v2._taxonomy_forest([ROOT], graph=_small_tree(), class_name="State", limit=2)
    assert [node["id"] for node in forest["nodes"]] == [ROOT, ALPHA]
    assert forest["pairs"] == [(ROOT, ALPHA)]
    assert (forest["total"], forest["omitted"]) == (4, 2)


def test_forest_with_two_roots_orders_them_by_label():
    forest = graph_v2._taxonomy_forest(
        [BETA, ALPHA, BETA], graph=_small_tree(), class_name="State", limit=10
    )
    assert forest["roots"] == [ALPHA, BETA]
    assert [(node["id"], node["depth"], node["selected"]) for node in forest["nodes"]] == [
        (ALPHA, 0, True),
        (BETA, 0, True),
        (ALPHA_ONE, 1, False),
    ]
    assert forest["pairs"] == [(ALPHA, ALPHA_ONE)]


def test_forest_refuses_a_root_the_taxonomy_does_not_hold():
    with pytest.raises(ValueError, match="state is not present"):
        graph_v2._taxonomy_forest([OTHER], graph=_small_tree(), class_name="State", limit=10)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"state": [ROOT], "condition": [ALPHA], "outcome": []}, ("condition", "outcome")),
        ({"state": [], "condition": [ALPHA], "outcome": []}, ("condition",)),
        ({"state": [], "condition": [], "outcome": [BETA]}, ("outcome",)),
        ({"state": [], "condition": [ALPHA], "outcome": [BETA]}, ("condition", "outcome")),
        ({"state": [], "condition": [], "outcome": []}, ("condition", "outcome")),
    ],
)
def test_projection_roles(values, expected):
    assert graph_v2._stored_projection_roles(SimpleNamespace(values=values)) == expected
