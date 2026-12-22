"""Concept selection must not depend on the order Fuseki returns rows in."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import query_interventions as qi  # noqa: E402

MESH = "http://id.nlm.nih.gov/mesh/D004035"
MESH_HTTPS = "https://id.nlm.nih.gov/mesh/D004035"
IV = "https://universalevidence.com/vocab/interventions/"
ST = "https://universalevidence.com/vocab/states/"

CACHED_LOADERS = (
    qi._load_mesh_intervention_map,
    qi._load_mesh_state_map,
    qi._load_aea_outcome_concept_map,
    qi._load_ctgov_outcome_concept_map,
    qi._load_ctgov_intervention_concept_map,
)


@pytest.fixture(autouse=True)
def _clear_caches():
    for loader in CACHED_LOADERS:
        loader.cache_clear()
    yield
    for loader in CACHED_LOADERS:
        loader.cache_clear()


def _run_both_orders(monkeypatch, rows, call):
    results = []
    for ordered in (list(rows), list(reversed(rows))):
        monkeypatch.setattr(qi, "sparql_select", lambda _query, _rows=ordered: list(_rows))
        for loader in CACHED_LOADERS:
            loader.cache_clear()
        results.append(call())
    assert results[0] == results[1]
    return results[0]


def test_mesh_intervention_map_prefers_exact_then_uri(monkeypatch):
    # "Z..." sorts after "N...", so URI order alone would pick the close match;
    # exact must win regardless of row order.
    rows = [
        {"meshUri": MESH, "interventionUri": IV + "NutritionalSupport",
         "interventionLabel": "Nutritional support", "matchType": "close"},
        {"meshUri": MESH, "interventionUri": IV + "ZNutritionTherapy",
         "interventionLabel": "Nutrition therapy", "matchType": "exact"},
        {"meshUri": MESH_HTTPS, "interventionUri": IV + "NutritionalSupport",
         "interventionLabel": "Nutritional support", "matchType": "close"},
        {"meshUri": MESH_HTTPS, "interventionUri": IV + "AAlsoClose",
         "interventionLabel": "Also close", "matchType": "close"},
    ]
    result = _run_both_orders(
        monkeypatch, rows, lambda: qi.lookup_interventions_by_mesh([MESH, MESH_HTTPS])
    )
    assert result == {
        MESH: (IV + "ZNutritionTherapy", "Nutrition therapy"),
        MESH_HTTPS: (IV + "AAlsoClose", "Also close"),
    }


def test_mesh_state_map_prefers_exact_then_uri(monkeypatch):
    rows = [
        {"meshUri": MESH, "stateUri": ST + "A", "stateLabel": "A", "matchType": "close"},
        {"meshUri": MESH, "stateUri": ST + "C", "stateLabel": "C", "matchType": "exact"},
        {"meshUri": MESH, "stateUri": ST + "B", "stateLabel": "B", "matchType": "exact"},
    ]
    result = _run_both_orders(monkeypatch, rows, lambda: qi.lookup_states_by_mesh([MESH]))
    assert result == {MESH: (ST + "B", "B")}


@pytest.mark.parametrize(
    "loader, base",
    [
        (qi._load_ctgov_intervention_concept_map, IV),
        (qi._load_ctgov_outcome_concept_map, ST),
        (qi._load_aea_outcome_concept_map, ST),
    ],
)
def test_raw_text_crosswalks_prefer_exact_then_uri(monkeypatch, loader, base):
    rows = [
        {"rawText": "x", "conceptUri": base + "A", "conceptLabel": "A", "matchType": "close"},
        {"rawText": "x", "conceptUri": base + "D", "conceptLabel": "D", "matchType": "exact"},
        {"rawText": "x", "conceptUri": base + "C", "conceptLabel": "C", "matchType": "exact"},
        {"rawText": "y", "conceptUri": base + "F", "conceptLabel": "F", "matchType": "close"},
        {"rawText": "y", "conceptUri": base + "E", "conceptLabel": "E", "matchType": "close"},
    ]
    result = _run_both_orders(monkeypatch, rows, loader)
    assert result == {"x": (base + "C", "C"), "y": (base + "E", "E")}


def test_label_lookup_picks_lowest_concept_uri(monkeypatch):
    rows = [
        {"text": "Nutrition", "concept": IV + "Z", "prefLabel": "Z"},
        {"text": "Nutrition", "concept": IV + "M", "prefLabel": "M"},
    ]
    result = _run_both_orders(
        monkeypatch, rows, lambda: qi.lookup_intervention_concepts_by_label(["Nutrition"])
    )
    assert result == {"Nutrition": (IV + "M", "M")}


def _captured_query(monkeypatch, call) -> str:
    seen: list[str] = []
    monkeypatch.setattr(qi, "sparql_select", lambda query: seen.append(query) or [])
    call()
    assert len(seen) == 1
    return seen[0]


@pytest.mark.parametrize(
    "call, concept_var, ranks_match_type",
    [
        (qi._load_mesh_intervention_map, "?interventionUri", True),
        (qi._load_mesh_state_map, "?stateUri", True),
        (qi._load_ctgov_intervention_concept_map, "?conceptUri", True),
        (qi._load_ctgov_outcome_concept_map, "?conceptUri", True),
        (qi._load_aea_outcome_concept_map, "?conceptUri", True),
        (lambda: qi.lookup_intervention_concepts_by_label(["x"]), "?concept", False),
    ],
)
def test_queries_have_total_order_ending_in_concept(
    monkeypatch, call, concept_var, ranks_match_type
):
    query = _captured_query(monkeypatch, call)
    order = re.search(r"ORDER BY ([^\n]+)", query)
    assert order, query
    clause = order.group(1).strip()
    assert clause.split()[-1] == concept_var
    if ranks_match_type:
        assert "DESC(?matchType)" in clause
        assert 'BIND("exact" AS ?matchType)' in query
        assert 'BIND("close" AS ?matchType)' in query
