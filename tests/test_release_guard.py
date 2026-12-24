import json

import pytest

from scripts import release_guard as guard

SKOS = guard.SKOS
TYPE = guard.RDF_TYPE
A, B, C = "https://example.org/a", "https://example.org/b", "https://example.org/c"


def _inventory(*triples):
    return guard.inventory_from_triples(triples)


LIVE = _inventory(
    (A, TYPE, guard.SKOS_CONCEPT),
    (B, TYPE, guard.SKOS_CONCEPT),
    (B, SKOS + "broader", A),
    (B, SKOS + "exactMatch", C),
)


def test_identical_candidate_is_accepted():
    assert guard.require_no_unlisted_removals(LIVE, LIVE).ok


def test_added_content_is_accepted():
    candidate = _inventory(
        (A, TYPE, guard.SKOS_CONCEPT),
        (B, TYPE, guard.SKOS_CONCEPT),
        (C, TYPE, guard.SKOS_CONCEPT),
        (B, SKOS + "broader", A),
        (B, SKOS + "exactMatch", C),
    )
    assert guard.require_no_unlisted_removals(LIVE, candidate).ok


def test_dropped_concept_is_refused():
    candidate = _inventory((A, TYPE, guard.SKOS_CONCEPT))
    with pytest.raises(guard.RemovalGuardError) as error:
        guard.require_no_unlisted_removals(LIVE, candidate)
    assert B in str(error.value)


def test_dropped_link_is_refused_even_when_concepts_remain():
    candidate = _inventory(
        (A, TYPE, guard.SKOS_CONCEPT),
        (B, TYPE, guard.SKOS_CONCEPT),
        (B, SKOS + "broader", A),
    )
    report = guard.compare(LIVE, candidate)
    assert report.unlisted_concepts == ()
    assert report.unlisted_links == ((B, SKOS + "exactMatch", C),)
    assert not report.ok


def test_reviewed_removals_are_accepted(tmp_path):
    candidate = _inventory((A, TYPE, guard.SKOS_CONCEPT))
    removals = tmp_path / "removals.json"
    removals.write_text(
        json.dumps(
            {
                "concepts": [B],
                "links": [[B, SKOS + "broader", A], [B, SKOS + "exactMatch", C]],
            }
        )
    )
    report = guard.require_no_unlisted_removals(LIVE, candidate, guard.load_removals(removals))
    assert report.removed_concepts == (B,)


def test_a_partly_reviewed_removal_is_still_refused(tmp_path):
    candidate = _inventory((A, TYPE, guard.SKOS_CONCEPT))
    removals = tmp_path / "removals.json"
    removals.write_text(json.dumps({"concepts": [B]}))
    with pytest.raises(guard.RemovalGuardError):
        guard.require_no_unlisted_removals(LIVE, candidate, guard.load_removals(removals))


def test_empty_live_graph_accepts_any_candidate():
    assert guard.require_no_unlisted_removals(guard.Inventory(), LIVE).ok


def test_files_are_read_as_ntriples_and_turtle(tmp_path):
    export = tmp_path / "live.nt"
    export.write_text(
        f"<{A}> <{TYPE}> <{guard.SKOS_CONCEPT}> .\n"
        f'<{A}> <{SKOS}prefLabel> "a"@en .\n'
        f"<{B}> <{SKOS}broader> <{A}> .\n"
    )
    turtle = tmp_path / "candidate.ttl"
    turtle.write_text(
        f"@prefix skos: <{SKOS}> .\n<{A}> a skos:Concept .\n<{B}> skos:broader <{A}> .\n"
    )
    assert guard.inventory_from_files([export]) == guard.inventory_from_files([turtle])


def test_command_exits_non_zero_and_writes_the_review_list(tmp_path, capsys):
    export = tmp_path / "live.nt"
    export.write_text(f"<{A}> <{TYPE}> <{guard.SKOS_CONCEPT}> .\n")
    candidate = tmp_path / "candidate.nt"
    candidate.write_text("")
    removed = tmp_path / "removed.json"
    code = guard.main(
        ["--live-export", str(export), "--candidate", str(candidate), "--write-removed", str(removed)]
    )
    assert code == 1
    assert json.loads(removed.read_text())["concepts"] == [A]
    assert guard.main(
        ["--live-export", str(export), "--candidate", str(candidate), "--removals", str(removed)]
    ) == 0


def test_loader_refuses_before_writing_when_live_content_would_be_removed(monkeypatch, tmp_path):
    from scripts import load_fuseki

    source = tmp_path / "taxonomy.ttl"
    source.write_text(f"@prefix skos: <{SKOS}> .\n<{A}> a skos:Concept .\n")
    monkeypatch.setattr(load_fuseki, "DEFAULT_TAXONOMY_SOURCES", (source,))
    monkeypatch.setattr(guard, "inventory_from_endpoint", lambda url, graph: LIVE)
    with pytest.raises(guard.RemovalGuardError):
        load_fuseki.check_taxonomy_removals("http://store.invalid/ue/data")


def test_loader_check_passes_when_nothing_is_removed(monkeypatch, tmp_path):
    from scripts import load_fuseki

    source = tmp_path / "taxonomy.ttl"
    source.write_text(f"@prefix skos: <{SKOS}> .\n<{A}> a skos:Concept .\n")
    monkeypatch.setattr(load_fuseki, "DEFAULT_TAXONOMY_SOURCES", (source,))
    monkeypatch.setattr(
        guard, "inventory_from_endpoint", lambda url, graph: _inventory((A, TYPE, guard.SKOS_CONCEPT))
    )
    load_fuseki.check_taxonomy_removals("http://store.invalid/ue/data")
