"""The removal guard, tried on the repository's own indicator vocabulary.

deploy/INDICATOR_MIGRATION.md records that a store may still hold indicator
concepts under their earlier addresses, which api/resources/
indicator-migrations.json maps to the current ones. A load built from
vocabularies/indicators.ttl would remove every one of those earlier concepts
and their links. This test builds that situation from the two files and
checks that the guard stops the load, names the concepts, and lets the load
through only when a reviewed list covers every removal.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import release_guard as guard

REPO = Path(__file__).resolve().parents[1]
INDICATORS = REPO / "vocabularies" / "indicators.ttl"
MIGRATIONS = REPO / "api" / "resources" / "indicator-migrations.json"


@pytest.fixture(scope="module")
def candidate() -> guard.Inventory:
    return guard.inventory_from_files([INDICATORS])


@pytest.fixture(scope="module")
def earlier(candidate) -> guard.Inventory:
    """The same content with each migrated concept under its earlier address."""
    back = {new: old for old, new in json.loads(MIGRATIONS.read_text()).items()}
    return guard.Inventory(
        frozenset(back.get(concept, concept) for concept in candidate.concepts),
        frozenset(
            (back.get(subject, subject), predicate, back.get(obj, obj))
            for subject, predicate, obj in candidate.links
        ),
    )


def test_the_files_describe_a_real_move(candidate, earlier):
    moved = earlier.concepts - candidate.concepts
    assert len(moved) > 100
    assert all("/vocab/states/" in concept for concept in moved)
    assert len(earlier.concepts) == len(candidate.concepts)


def test_a_load_that_drops_the_earlier_indicator_concepts_is_stopped(candidate, earlier):
    moved = earlier.concepts - candidate.concepts
    with pytest.raises(guard.RemovalGuardError) as stopped:
        guard.require_no_unlisted_removals(earlier, candidate)
    report = guard.compare(earlier, candidate)
    assert set(report.unlisted_concepts) == moved
    assert report.unlisted_links
    assert all(
        subject in moved or obj in moved for subject, _predicate, obj in report.unlisted_links
    )
    assert report.unlisted_concepts[0] in str(stopped.value)


def test_listing_only_the_concepts_is_not_enough(candidate, earlier, tmp_path):
    moved = sorted(earlier.concepts - candidate.concepts)
    removals = tmp_path / "removals.json"
    removals.write_text(json.dumps({"concepts": moved}))
    with pytest.raises(guard.RemovalGuardError):
        guard.require_no_unlisted_removals(earlier, candidate, guard.load_removals(removals))


def test_a_reviewed_list_of_every_removal_lets_the_load_through(candidate, earlier, tmp_path):
    report = guard.compare(earlier, candidate)
    removals = tmp_path / "removals.json"
    removals.write_text(
        json.dumps(
            {
                "concepts": list(report.removed_concepts),
                "links": [list(link) for link in report.removed_links],
            }
        )
    )
    passed = guard.require_no_unlisted_removals(
        earlier, candidate, guard.load_removals(removals)
    )
    assert passed.ok
    assert passed.removed_concepts == report.removed_concepts


def test_loading_the_earlier_content_over_the_current_one_is_stopped_too(candidate, earlier):
    with pytest.raises(guard.RemovalGuardError):
        guard.require_no_unlisted_removals(candidate, earlier)
