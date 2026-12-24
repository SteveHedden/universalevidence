"""Start-up tree loading and the organisations search service, with every outside call replaced."""
import asyncio
import importlib

import pytest

taxonomy = importlib.import_module("api.routes.taxonomy")
organizations = importlib.import_module("api.routes.organizations")

BASE = "https://example.invalid/vocab/"
ROWS = [{"uri": BASE + "Parent", "label": "Parent"},
        {"uri": BASE + "Child", "label": "Child", "broader": BASE + "Parent"}]
CASH = "https://universalevidence.com/vocab/interventions/UnconditionalCashTransfer"


@pytest.fixture
def caches(monkeypatch):
    trees, flats = {}, {}
    monkeypatch.setattr(taxonomy, "_TREE_CACHE", trees)
    monkeypatch.setattr(taxonomy, "_FLAT_CACHE", flats)
    monkeypatch.setattr(taxonomy, "CLASS_MAP", {"state": BASE + "State", "region": BASE + "Region"})
    monkeypatch.setattr(taxonomy, "build_collection_query", lambda: "COLLECTIONS")
    monkeypatch.setattr(taxonomy, "build_tree_query", lambda class_uri: "TREE " + class_uri)
    return trees, flats


def sparql(monkeypatch, failing=()):
    calls = []

    async def fake(query, endpoint=None, timeout=30):
        calls.append((query, timeout))
        if query in failing:
            raise RuntimeError("store unavailable")
        return [] if query == "COLLECTIONS" else [dict(row) for row in ROWS]

    monkeypatch.setattr(taxonomy, "run_sparql", fake)
    return calls


def test_prewarm_fills_both_caches_for_every_class(caches, monkeypatch):
    trees, flats = caches
    calls = sparql(monkeypatch)
    asyncio.run(taxonomy.prewarm_trees())

    assert calls == [("COLLECTIONS", 60), ("TREE " + BASE + "State", 120), ("TREE " + BASE + "Region", 120)]
    assert sorted(trees) == sorted(flats) == ["region", "state"]
    assert [node["uri"] for node in trees["state"]] == [BASE + "Parent"]
    assert [child["uri"] for child in trees["state"][0]["children"]] == [BASE + "Child"]
    assert [record["uri"] for record in flats["state"]] == [BASE + "Parent", BASE + "Child"]


def test_prewarm_skips_a_class_that_is_already_loaded(caches, monkeypatch):
    trees, flats = caches
    trees["state"] = ["kept"]
    calls = sparql(monkeypatch)
    asyncio.run(taxonomy.prewarm_trees())

    assert [query for query, _ in calls] == ["COLLECTIONS", "TREE " + BASE + "Region"]
    assert trees["state"] == ["kept"]
    assert sorted(flats) == ["region"]


def test_prewarm_carries_on_when_the_collections_or_one_class_cannot_be_read(caches, monkeypatch):
    trees, flats = caches
    calls = sparql(monkeypatch, failing=("COLLECTIONS", "TREE " + BASE + "State"))
    asyncio.run(taxonomy.prewarm_trees())

    assert len(calls) == 3
    assert sorted(trees) == sorted(flats) == ["region"]
    assert [node["uri"] for node in trees["region"]] == [BASE + "Parent"]


class Engine:
    def __init__(self, name, seen):
        self.name, self.seen = name, seen

    async def lookup(self, state, intervention, context):
        self.seen.append((self.name, state, intervention, context))
        return {"engine": self.name}


@pytest.fixture
def built(monkeypatch):
    seen, made = [], []
    monkeypatch.setattr(organizations, "ProjectSearch", lambda: Engine("projects", seen))
    monkeypatch.setattr(organizations, "RuleBook", lambda path: made.append(path) or "rules")
    monkeypatch.setattr(organizations, "Organizations", lambda rules: Engine("legacy:" + rules, seen))
    organizations.service.cache_clear()
    yield seen, made
    organizations.service.cache_clear()


def test_service_is_built_once_and_reads_the_rules_setting(built, monkeypatch):
    _, made = built
    monkeypatch.setenv("UE_IATI_RULES", "/made-up/rules.json")
    first = organizations.service()
    assert organizations.service() is first
    assert made == ["/made-up/rules.json"]
    assert (first.projects.name, first.legacy.name) == ("projects", "legacy:rules")


def test_service_passes_no_path_when_the_rules_setting_is_empty(built, monkeypatch):
    _, made = built
    monkeypatch.setenv("UE_IATI_RULES", "")
    organizations.service()
    assert made == [None]


def test_lookup_sends_only_the_cash_transfer_concept_to_the_older_engine(built, monkeypatch):
    seen, _ = built
    monkeypatch.delenv("UE_IATI_RULES", raising=False)
    engine = organizations.service()

    assert asyncio.run(engine.lookup("s", CASH, "c")) == {"engine": "legacy:rules"}
    assert asyncio.run(engine.lookup("s", CASH + "X", "c")) == {"engine": "projects"}
    assert asyncio.run(engine.lookup()) == {"engine": "projects"}
    assert seen == [("legacy:rules", "s", CASH, "c"), ("projects", "s", CASH + "X", "c"), ("projects", "", "", "")]
