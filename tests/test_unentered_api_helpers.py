"""Direct tests for API helper functions that no default test ran.

A line tracer showed the default test run never entered these functions in
``api/routes/graph.py``, ``api/routes/taxonomy.py``, ``api/query_cache.py``,
``api/routes/query.py``, ``api/routes/graph_v2.py``, ``api/routes/actors.py``
and ``api/local_results.py``. These tests record present behaviour, including
odd corners, and do not claim it is the right behaviour. All inputs are made up
and nothing touches the network or a database.
"""

from __future__ import annotations

import asyncio

import httpx

import api.local_results as local_results
import api.query_cache as query_cache
import api.routes.actors as actors
import api.routes.graph as graph
import api.routes.graph_v2 as graph_v2
import api.routes.query as query_routes
import api.routes.taxonomy as taxonomy

# ---------------------------------------------------------------- graph.py


def test_local_name_takes_last_path_or_fragment_segment():
    assert graph.local_name("https://example.invalid/vocab/Thing") == "Thing"
    assert graph.local_name("https://example.invalid/vocab#Frag") == "Frag"
    assert graph.local_name("https://example.invalid/vocab/Thing/") == "Thing"
    assert graph.local_name("https://example.invalid/vocab/a#b") == "b"
    assert graph.local_name("plain") == "plain"


def test_display_label_splits_camel_case_for_urls_only():
    assert graph.display_label("https://example.invalid/vocab/CashTransferProgram") == "Cash Transfer Program"
    assert graph.display_label("http://example.invalid/vocab/snake_case_name") == "snake case name"
    assert graph.display_label("https://example.invalid/vocab/ABC") == "A B C"
    assert graph.display_label("NotAUrlCamelCase") == "NotAUrlCamelCase"
    assert graph.display_label("  spaced   out  ") == "spaced out"


def test_truncate_label_collapses_whitespace_and_cuts_at_word_boundary():
    assert graph.truncate_label("a   b \n c") == "a b c"
    assert graph.truncate_label("x" * 72) == "x" * 72
    assert graph.truncate_label("alpha beta, gamma delta", limit=15) == "alpha beta..."
    assert graph.truncate_label("alpha beta gamma delta", limit=12) == "alpha beta..."
    # A single long word has no space to cut at, so it is cut by length.
    assert graph.truncate_label("y" * 100, limit=10) == "yyyyyyyyy..."


def test_truncate_label_default_limit_is_72_characters():
    text = " ".join(["word"] * 30)
    result = graph.truncate_label(text)
    assert result == " ".join(["word"] * 14) + "..."
    assert len(result) == 72


def test_stable_text_node_id_ignores_case_and_outer_whitespace():
    assert graph.stable_text_node_id("cash transfer") == "urn:ue:intervention-text:e6bcde4a9b61"
    assert graph.stable_text_node_id("  Cash Transfer ") == "urn:ue:intervention-text:e6bcde4a9b61"
    assert graph.stable_text_node_id("cash  transfer") != graph.stable_text_node_id("cash transfer")


def test_compile_taxonomy_builds_length_and_pattern_pairs():
    compiled = graph.compile_taxonomy(
        [
            {"uri": "urn:t:1", "label": "One", "keywords": ["cash", "a.b"]},
            {"uri": "urn:t:2", "label": "Two"},
        ]
    )
    assert [(t["uri"], t["label"]) for t in compiled] == [("urn:t:1", "One"), ("urn:t:2", "Two")]
    assert compiled[1]["patterns"] == []
    lengths = [length for length, _ in compiled[0]["patterns"]]
    assert lengths == [4, 3]
    cash, dotted = (pattern for _, pattern in compiled[0]["patterns"])
    assert cash.search("some cash here")
    assert not cash.search("cashew")
    assert dotted.search("a.b")
    assert not dotted.search("axb")


CASH_URI = "https://example.invalid/tax/cash"
FOOD_URI = "https://example.invalid/tax/food"
TAXONOMY = [
    {"uri": CASH_URI, "label": "Cash transfer", "keywords": ["cash", "cash transfer"]},
    {"uri": FOOD_URI, "label": "Food aid", "keywords": ["food"]},
]


def test_normalize_intervention_picks_longest_keyword_match():
    compiled = graph.compile_taxonomy(TAXONOMY)
    assert graph.normalize_intervention("Monthly Cash Transfer pilot", compiled) == (
        CASH_URI,
        "Cash transfer",
    )
    assert graph.normalize_intervention("food parcels", compiled) == (FOOD_URI, "Food aid")


def test_normalize_intervention_respects_word_boundaries():
    compiled = graph.compile_taxonomy(TAXONOMY)
    uri, label = graph.normalize_intervention("cashew and foodstuff", compiled)
    assert uri == graph.stable_text_node_id("cashew and foodstuff")
    assert label == "cashew and foodstuff"


def test_normalize_intervention_works_with_uncompiled_taxonomy():
    assert graph.normalize_intervention("Food and cash transfer", TAXONOMY) == (
        CASH_URI,
        "Cash transfer",
    )
    assert graph.normalize_intervention("nothing here", TAXONOMY)[0].startswith("urn:ue:intervention-text:")


def test_normalize_intervention_earlier_term_wins_a_length_tie():
    compiled = graph.compile_taxonomy(
        [
            {"uri": "urn:t:first", "label": "First", "keywords": ["abcd"]},
            {"uri": "urn:t:second", "label": "Second", "keywords": ["wxyz"]},
        ]
    )
    assert graph.normalize_intervention("abcd and wxyz", compiled) == ("urn:t:first", "First")


def test_infer_study_design_prefers_explicit_design_then_source_default():
    assert graph.infer_study_design({"study_design": "Randomised controlled trial"}) == "rct"
    assert graph.infer_study_design({"study_design": "Quasi-experimental"}) == "quasi_experimental"
    assert graph.infer_study_design({"study_design": "observational cohort"}) == "observational"
    assert graph.infer_study_design({"study_design": "Systematic Review"}) == "systematic_review"
    assert graph.infer_study_design({"study_design": "RCT"}) == "rct"
    assert graph.infer_study_design({"study_design": "Randomized field study"}) == "rct"
    assert graph.infer_study_design({"study_design": "quasi experiment with matching"}) == "quasi_experimental"
    assert graph.infer_study_design({"study_design": "Observational study"}) == "observational"
    assert graph.infer_study_design({"study_design": "systematic literature scan"}) == "systematic_review"


def test_infer_study_design_falls_back_to_the_source_default():
    assert graph.infer_study_design({"study_design": "observational", "source": "AEA"}) == "observational"
    assert graph.infer_study_design({"source": " AEA RCT Registry "}) == "rct"
    assert graph.infer_study_design({"source": "ClinicalTrials.gov"}) == "unknown"
    assert graph.infer_study_design({"study_design": "mystery", "source": "aea"}) == "rct"
    assert graph.infer_study_design({}) == "unknown"
    assert graph.infer_study_design({"source": None}) == "unknown"


def test_design_weight_uses_table_and_falls_back_to_unknown():
    assert graph.design_weight("systematic_review") == 4.0
    assert graph.design_weight("rct") == 2.0
    assert graph.design_weight("quasi_experimental") == 1.5
    assert graph.design_weight("observational") == 1.0
    assert graph.design_weight("something else") == 1.0


def test_parse_source_filter_splits_strips_and_casefolds():
    assert graph.parse_source_filter(None) == set()
    assert graph.parse_source_filter("") == set()
    assert graph.parse_source_filter(" AEA , ,CT.gov,aea") == {"aea", "ct.gov"}


def test_source_allowed_matches_casefolded_source_or_passes_when_no_filter():
    assert graph.source_allowed({"source": "anything"}, set()) is True
    assert graph.source_allowed({"source": "AEA"}, {"aea"}) is True
    assert graph.source_allowed({"source": "isrctn"}, {"aea"}) is False
    assert graph.source_allowed({}, {"aea"}) is False
    # Surrounding whitespace on the result's source is not stripped here.
    assert graph.source_allowed({"source": " aea"}, {"aea"}) is False


def test_study_payload_copies_five_fields_and_ignores_the_rest():
    result = {
        "source": "aea",
        "study_id": "S-1",
        "title": "A made-up trial",
        "url": "https://example.invalid/s1",
        "extra": "dropped",
    }
    assert graph.study_payload(result, "rct") == {
        "source": "aea",
        "study_id": "S-1",
        "title": "A made-up trial",
        "url": "https://example.invalid/s1",
        "study_design": "rct",
    }
    assert graph.study_payload({}, "unknown") == {
        "source": None,
        "study_id": None,
        "title": None,
        "url": None,
        "study_design": "unknown",
    }


CONDITION = "a made-up condition"
CONDITION_ID = "urn:ue:condition-label:9ac8b2329080"
VOUCHER_URI = "https://example.invalid/vocab/VoucherScheme"


def _results():
    return [
        {"study_id": "S-1", "source": "AEA", "intervention": "Cash transfer program"},
        {"study_id": "S-2", "source": "isrctn", "study_design": "Randomised trial", "intervention": "monthly cash"},
        {"study_id": "S-1", "source": "AEA", "intervention": "cash transfer again"},
        {"study_id": "S-3", "source": "ct.gov", "intervention": "unmatchable thing"},
        {"study_id": "S-4", "source": "ct.gov"},
        {"study_id": "S-5", "source": "ct.gov", "study_design": "observational", "intervention_uri": VOUCHER_URI},
    ]


def test_build_graph_payload_aggregates_matches_and_counts_omissions():
    payload = graph.build_graph_payload(_results(), CONDITION, taxonomy=TAXONOMY)
    assert payload == {
        "nodes": [
            {"id": CONDITION_ID, "label": "a made-up condition", "class": "Condition", "studyCount": 3},
            {"id": CASH_URI, "label": "Cash transfer", "class": "Intervention", "studyCount": 2},
        ],
        "edges": [
            {
                "source": CASH_URI,
                "target": CONDITION_ID,
                "weight": 2,
                "weighted_score": 4.0,
                "confidence": "medium",
                "studyIds": ["S-1", "S-2"],
                "studies": [
                    {"source": "AEA", "study_id": "S-1", "title": None, "url": None, "study_design": "rct"},
                    {"source": "isrctn", "study_id": "S-2", "title": None, "url": None, "study_design": "rct"},
                ],
                "study_design_counts": {"rct": 2},
            }
        ],
        "metadata": {"omittedMissingIntervention": 1, "omittedUnmatchedIntervention": 1},
    }


def test_build_graph_payload_falls_back_to_all_edges_when_none_reach_min_weight():
    payload = graph.build_graph_payload(
        [{"study_id": "S-5", "source": "ct.gov", "study_design": "observational", "intervention_uri": VOUCHER_URI}],
        CONDITION,
    )
    assert [n["label"] for n in payload["nodes"]] == ["a made-up condition", "Voucher Scheme"]
    (edge,) = payload["edges"]
    assert (edge["source"], edge["weight"], edge["weighted_score"], edge["confidence"]) == (
        VOUCHER_URI,
        1,
        1.0,
        "low",
    )
    assert edge["study_design_counts"] == {"observational": 1}
    assert payload["metadata"] == {"omittedMissingIntervention": 0, "omittedUnmatchedIntervention": 0}


def test_build_graph_payload_keeps_weak_edges_out_when_a_strong_edge_exists():
    results = _results()[:2] + [
        {"study_id": "S-5", "source": "ct.gov", "intervention_uri": VOUCHER_URI},
    ]
    payload = graph.build_graph_payload(results, CONDITION, taxonomy=TAXONOMY)
    assert [e["source"] for e in payload["edges"]] == [CASH_URI]
    assert [n["id"] for n in payload["nodes"]] == [CONDITION_ID, CASH_URI]
    low = graph.build_graph_payload(results, CONDITION, taxonomy=TAXONOMY, min_weight=1)
    assert [e["source"] for e in low["edges"]] == [CASH_URI, VOUCHER_URI]


def test_build_graph_payload_source_filter_and_url_condition_and_labels():
    condition = "https://example.invalid/vocab/SevereStunting"
    payload = graph.build_graph_payload(
        _results(),
        condition,
        source="aea",
        taxonomy=TAXONOMY,
        labels={condition: "Stunting (preferred)", CASH_URI: "Cash (preferred)"},
    )
    assert payload["nodes"] == [
        {"id": condition, "label": "Stunting (preferred)", "class": "Condition", "studyCount": 1},
        {"id": CASH_URI, "label": "Cash transfer", "class": "Intervention", "studyCount": 1},
    ]
    (edge,) = payload["edges"]
    assert edge["weight"] == 1 and edge["studyIds"] == ["S-1"] and edge["target"] == condition


def test_build_graph_payload_uses_all_intervention_concepts_with_label_overrides():
    results = [
        {
            "study_id": "S-9",
            "source": "who ictrp",
            "all_intervention_concepts": [["urn:c:a", "Concept A"], ["urn:c:b", "Concept B"], ["urn:c:a", "Dup"]],
            "intervention": "ignored free text",
        },
        {"study_id": "S-10", "all_intervention_concepts": [("urn:c:a", "Concept A")], "study_design": "systematic review"},
    ]
    payload = graph.build_graph_payload(results, CONDITION, labels={"urn:c:b": "Better B"})
    assert [(n["id"], n["label"], n["studyCount"]) for n in payload["nodes"]] == [
        (CONDITION_ID, "a made-up condition", 3),
        ("urn:c:a", "Concept A", 2),
    ]
    (edge,) = [e for e in payload["edges"] if e["source"] == "urn:c:a"]
    assert edge["weight"] == 2
    assert edge["weighted_score"] == 5.0
    assert edge["confidence"] == "medium"
    assert edge["study_design_counts"] == {"systematic_review": 1, "unknown": 1}
    assert [e["source"] for e in payload["edges"]] == ["urn:c:a"]


def test_build_graph_payload_without_taxonomy_unmatched_text_is_omitted_not_kept():
    payload = graph.build_graph_payload(
        [{"study_id": "S-1", "intervention": "free text only"}], CONDITION
    )
    assert payload["edges"] == []
    assert [n["id"] for n in payload["nodes"]] == [CONDITION_ID]
    assert payload["metadata"] == {"omittedMissingIntervention": 0, "omittedUnmatchedIntervention": 1}


def test_build_graph_payload_confidence_thresholds_and_max_nodes():
    results = [
        {"study_id": f"R-{i}", "study_design": "systematic_review", "all_intervention_concepts": [["urn:c:big", "Big"]]}
        for i in range(2)
    ]
    results += [
        {"study_id": f"O-{i}", "study_design": "observational", "all_intervention_concepts": [["urn:c:mid", "Mid"]]}
        for i in range(3)
    ]
    results += [
        {"study_id": f"L-{i}", "study_design": "observational", "all_intervention_concepts": [["urn:c:low", "Low"]]}
        for i in range(2)
    ]
    payload = graph.build_graph_payload(results, CONDITION)
    assert [(e["source"], e["weighted_score"], e["confidence"]) for e in payload["edges"]] == [
        ("urn:c:big", 8.0, "high"),
        ("urn:c:low", 2.0, "low"),
        ("urn:c:mid", 3.0, "medium"),
    ]
    capped = graph.build_graph_payload(results, CONDITION, max_nodes=1)
    assert [e["source"] for e in capped["edges"]] == ["urn:c:mid"]
    assert [n["id"] for n in capped["nodes"]] == [CONDITION_ID, "urn:c:mid"]


# ------------------------------------------------------------- taxonomy.py


def test_inject_collections_returns_roots_unchanged_without_collection_rows():
    roots = [{"uri": "urn:n:b", "label": "B"}, {"uri": "urn:n:a", "label": "A"}]
    assert taxonomy.inject_collections(roots, []) is roots


def test_inject_collections_groups_roots_and_sorts_labels_case_sensitively():
    roots = [
        {"uri": "urn:n:1", "label": "Zeta"},
        {"uri": "urn:n:2", "label": "Alpha"},
        {"uri": "urn:n:3", "label": "Loose B"},
        {"uri": "urn:n:4", "label": "Loose A"},
    ]
    rows = [
        {"collection": "urn:c:z", "label": "Zed group", "member": "urn:n:1"},
        {"collection": "urn:c:z", "label": "Zed group", "member": "urn:n:2"},
        {"collection": "urn:c:empty", "label": "Empty", "member": "urn:n:absent"},
        {"collection": "urn:c:a", "member": "urn:n:2"},
        {"label": "no collection key", "member": "urn:n:3"},
    ]
    assert taxonomy.inject_collections(roots, rows) == [
        {
            "uri": "urn:c:z",
            "label": "Zed group",
            "collection": True,
            "children": [
                {"uri": "urn:n:2", "label": "Alpha"},
                {"uri": "urn:n:1", "label": "Zeta"},
            ],
        },
        {
            "uri": "urn:c:a",
            "label": "urn:c:a",
            "collection": True,
            "children": [{"uri": "urn:n:2", "label": "Alpha"}],
        },
        {"uri": "urn:n:4", "label": "Loose A"},
        {"uri": "urn:n:3", "label": "Loose B"},
    ]


def test_build_tree_nests_children_sorted_by_label_with_optional_fields():
    concepts = {
        "https://example.invalid/c/root": {"label": "Root", "definition": "The top."},
        "https://example.invalid/c/kidB": {
            "label": "Kid B",
            "broader": ["https://example.invalid/c/root"],
            "altLabels": ["other name"],
        },
        "https://example.invalid/c/kidA": {
            "label": "Kid A",
            "broader": ["https://example.invalid/c/root", "https://example.invalid/c/missing"],
        },
        "https://example.invalid/c/nolabel": {},
        "https://example.invalid/c/grand": {
            "label": "Grand",
            "broader": ["https://example.invalid/c/kidA"],
            "definition": "",
            "altLabels": [],
        },
    }
    assert taxonomy.build_tree(concepts) == [
        {"uri": "https://example.invalid/c/nolabel", "label": "nolabel", "children": []},
        {
            "uri": "https://example.invalid/c/root",
            "label": "Root",
            "children": [
                {
                    "uri": "https://example.invalid/c/kidA",
                    "label": "Kid A",
                    "children": [
                        {"uri": "https://example.invalid/c/grand", "label": "Grand", "children": []}
                    ],
                },
                {
                    "uri": "https://example.invalid/c/kidB",
                    "label": "Kid B",
                    "children": [],
                    "altLabels": ["other name"],
                },
            ],
            "definition": "The top.",
        },
    ]


def test_build_tree_of_empty_input_is_empty():
    assert taxonomy.build_tree({}) == []


def test_flatten_tree_walks_depth_first_and_drops_extra_fields():
    tree = [
        {
            "uri": "urn:a",
            "label": "A",
            "definition": "dropped",
            "children": [
                {"uri": "urn:a1", "label": "A1", "children": [{"uri": "urn:a1x", "label": "A1x"}]},
                {"uri": "urn:a2", "label": "A2", "children": []},
            ],
        },
        {"uri": "urn:b", "label": "B"},
    ]
    assert taxonomy._flatten_tree(tree) == [
        {"uri": "urn:a", "label": "A", "broader": []},
        {"uri": "urn:a1", "label": "A1", "broader": []},
        {"uri": "urn:a1x", "label": "A1x", "broader": []},
        {"uri": "urn:a2", "label": "A2", "broader": []},
        {"uri": "urn:b", "label": "B", "broader": []},
    ]
    assert taxonomy._flatten_tree([]) == []


def test_run_sparql_posts_query_and_keeps_only_bindings_with_values(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        seen["accept"] = request.headers["accept"]
        return httpx.Response(
            200,
            json={
                "results": {
                    "bindings": [
                        {"uri": {"value": "urn:x:1"}, "label": {"value": "One"}, "skip": {"type": "literal"}},
                        {"uri": {"value": "urn:x:2"}},
                    ]
                }
            },
        )

    factory = httpx.AsyncClient
    monkeypatch.setattr(
        taxonomy.httpx,
        "AsyncClient",
        lambda **kwargs: factory(transport=httpx.MockTransport(handler), **kwargs),
    )
    rows = asyncio.run(taxonomy.run_sparql("SELECT 1", endpoint="https://example.invalid/sparql"))
    assert rows == [{"uri": "urn:x:1", "label": "One"}, {"uri": "urn:x:2"}]
    assert seen["url"] == "https://example.invalid/sparql"
    assert seen["body"] == "query=SELECT+1"
    assert seen["accept"] == "application/sparql-results+json"


def test_run_sparql_with_no_results_section_returns_empty_list(monkeypatch):
    factory = httpx.AsyncClient
    monkeypatch.setattr(
        taxonomy.httpx,
        "AsyncClient",
        lambda **kwargs: factory(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})), **kwargs
        ),
    )
    assert asyncio.run(taxonomy.run_sparql("SELECT 1", endpoint="https://example.invalid/sparql")) == []


# ------------------------------------------------------- other small helpers


def test_deep_size_bytes_counts_nested_containers_once_per_object():
    import sys

    shared = "shared-value-text"
    assert query_cache._deep_size_bytes("abc") == sys.getsizeof("abc")
    assert query_cache._deep_size_bytes([shared, shared]) == sys.getsizeof([shared, shared]) + sys.getsizeof(shared)
    value = {"k": [shared, (shared,)]}
    expected = (
        sys.getsizeof(value)
        + sys.getsizeof("k")
        + sys.getsizeof(value["k"])
        + sys.getsizeof(shared)
        + sys.getsizeof((shared,))
    )
    assert query_cache._deep_size_bytes(value) == expected
    assert query_cache._deep_size_bytes({"a", "b"}) == sys.getsizeof({"a", "b"}) + sys.getsizeof("a") + sys.getsizeof("b")


def test_query_local_name_strips_trailing_slash_but_not_fragment():
    assert query_routes._local_name("https://example.invalid/vocab/Thing") == "Thing"
    assert query_routes._local_name("https://example.invalid/vocab/Thing/") == "Thing"
    assert query_routes._local_name("https://example.invalid/vocab#Frag") == "vocab#Frag"
    assert query_routes._local_name("plain") == "plain"


def test_stored_direct_maps_runs_one_crosswalk_per_role_plus_intervention(monkeypatch):
    calls = []

    def state_crosswalk(source_id, role):
        calls.append(("state", source_id, role))
        return {f"{role}-key": [f"{role}-value"]}

    def intervention_crosswalk(source_id):
        calls.append(("intervention", source_id))
        return {"i-key": ["i-value"]}

    monkeypatch.setattr(graph_v2, "_source_direct_state_crosswalk", state_crosswalk)
    monkeypatch.setattr(graph_v2, "_source_direct_intervention_crosswalk", intervention_crosswalk)
    state_maps, intervention_map = asyncio.run(graph_v2._stored_direct_maps("made-up-source", ["outcome", "mediator"]))
    assert state_maps == {
        "outcome": {"outcome-key": ["outcome-value"]},
        "mediator": {"mediator-key": ["mediator-value"]},
    }
    assert list(state_maps) == ["outcome", "mediator"]
    assert intervention_map == {"i-key": ["i-value"]}
    assert sorted(calls) == [
        ("intervention", "made-up-source"),
        ("state", "made-up-source", "mediator"),
        ("state", "made-up-source", "outcome"),
    ]


def test_stored_direct_maps_with_no_roles_returns_empty_state_maps(monkeypatch):
    monkeypatch.setattr(graph_v2, "_source_direct_intervention_crosswalk", lambda source_id: {"only": [source_id]})
    assert asyncio.run(graph_v2._stored_direct_maps("src", [])) == ({}, {"only": ["src"]})


def test_actors_unresolved_asks_the_store_for_unresolved_participants(monkeypatch):
    captured = {}

    class FakeConn:
        pass

    class FakeReader:
        def __enter__(self):
            return FakeConn()

        def __exit__(self, *exc):
            return False

    def fake_lookup(conn, **kwargs):
        captured["conn"] = conn
        captured["kwargs"] = kwargs
        return {"rows": []}

    monkeypatch.setattr(actors.store, "reader", lambda: FakeReader())
    monkeypatch.setattr(actors.store, "lookup", fake_lookup)
    result = actors.unresolved(
        state="urn:s", intervention="urn:i", role="funder", limit=5, offset=10, snapshot="snap-1"
    )
    assert result == {"rows": []}
    assert isinstance(captured["conn"], FakeConn)
    assert captured["kwargs"] == {
        "state": "urn:s",
        "intervention": "urn:i",
        "role": "funder",
        "limit": 5,
        "offset": 10,
        "snapshot": "snap-1",
        "unresolved": True,
    }


def test_local_results_home_returns_review_form_with_default_example_uris():
    html = local_results.home()
    assert html.startswith('<!doctype html><meta charset="utf-8"><title>UE local result search</title>')
    assert '<form action="query/results">' in html
    assert 'name="state"' in html and 'name="intervention"' in html
    assert '<input type="hidden" name="format" value="html">' in html
    assert "https://universalevidence.com/vocab/states/Stunting" in html
    assert "https://universalevidence.com/vocab/interventions/NutritionEducation" in html
