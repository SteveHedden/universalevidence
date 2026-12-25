"""A stored study's outcome concepts leave out a concept when a narrower one also matches."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import query_interventions as qi  # noqa: E402

rdflib = pytest.importorskip("rdflib")

ST = "https://universalevidence.com/vocab/states/"
STUDY = "https://universalevidence.com/source/who-ictrp/trial/EXAMPLE-1"
OTHER = "https://universalevidence.com/source/who-ictrp/trial/EXAMPLE-2"


def _dataset():
    dataset = rdflib.Dataset()
    ue = rdflib.Namespace(qi.UE)
    skos = rdflib.Namespace("http://www.w3.org/2004/02/skos/core#")
    source = dataset.graph(rdflib.URIRef(qi.WHO_ICTRP_GRAPH_URI))
    taxonomy = dataset.graph(rdflib.URIRef(qi.TAXONOMY_GRAPH_URI))
    for name in ("Health", "Nutrition", "Stunting", "Income"):
        concept = rdflib.URIRef(ST + name)
        taxonomy.add((concept, rdflib.RDF.type, ue.State))
        taxonomy.add((concept, skos.prefLabel, rdflib.Literal(name)))
    # Health > Nutrition > Stunting; Income stands alone.
    taxonomy.add((rdflib.URIRef(ST + "Health"), skos.narrowerTransitive, rdflib.URIRef(ST + "Nutrition")))
    taxonomy.add((rdflib.URIRef(ST + "Health"), skos.narrowerTransitive, rdflib.URIRef(ST + "Stunting")))
    taxonomy.add((rdflib.URIRef(ST + "Nutrition"), skos.narrowerTransitive, rdflib.URIRef(ST + "Stunting")))
    for name in ("Health", "Nutrition", "Stunting", "Income"):
        source.add((rdflib.URIRef(STUDY), ue.matchesOutcome, rdflib.URIRef(ST + name)))
    # The second study matches only the broad concept, so it must keep it.
    source.add((rdflib.URIRef(OTHER), ue.matchesOutcome, rdflib.URIRef(ST + "Health")))
    return dataset


def _run(dataset):
    def select(query):
        result = dataset.query(query)
        return [
            {str(var): str(row[var]) for var in result.vars if row[var] is not None}
            for row in result
        ]

    return select


def test_broader_concepts_are_dropped_when_a_narrower_one_matches(monkeypatch):
    monkeypatch.setattr(qi, "sparql_select", _run(_dataset()))
    result = qi.lookup_matched_outcome_concepts([STUDY, OTHER], qi.WHO_ICTRP_GRAPH_URI)
    assert sorted(result[STUDY]) == [(ST + "Income", "Income"), (ST + "Stunting", "Stunting")]
    assert result[OTHER] == [(ST + "Health", "Health")]
