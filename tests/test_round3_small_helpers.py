import importlib

importlib.import_module("scripts.query_v2")

import hashlib
import json

import pytest

rdf_store = importlib.import_module("rdf_store")
location_context = importlib.import_module("ctgov_location_context")
taxonomy = importlib.import_module("api.routes.taxonomy")
query_v2 = importlib.import_module("api.routes.query_v2")


# ---- rdf_store.digest ----


def test_digest_matches_sha256_of_compact_sorted_json():
    expected = hashlib.sha256(b'{"a":1,"b":[1,2]}').hexdigest()
    assert rdf_store.digest({"b": [1, 2], "a": 1}) == expected


def test_digest_ignores_key_order_and_differs_by_value():
    assert rdf_store.digest({"x": 1, "y": 2}) == rdf_store.digest({"y": 2, "x": 1})
    assert rdf_store.digest({"x": 1}) != rdf_store.digest({"x": 2})


def test_digest_keeps_non_ascii_text_unescaped():
    expected = hashlib.sha256('"café"'.encode()).hexdigest()
    assert rdf_store.digest("café") == expected


def test_digest_rejects_non_finite_numbers():
    with pytest.raises(ValueError):
        rdf_store.digest({"value": float("nan")})


# ---- ctgov_location_context.json_line ----


def _context(**overrides):
    values = {
        "study_id": "NCT99999991",
        "location_index": 2,
        "facility": "Clinique Test Étude",
        "city": "Exampletown",
        "state": "",
        "postal_code": "00000",
        "country": "Exampleland",
        "latitude": 1.5,
        "longitude": None,
        "geopoint_status": "partial",
    }
    values.update(overrides)
    return location_context.LocationContext(**values)


def test_json_line_is_single_sorted_line_with_location_id():
    line = location_context.json_line(_context())
    assert "\n" not in line
    parsed = json.loads(line)
    assert parsed["location_id"] == "NCT99999991:location:0002"
    assert parsed["latitude"] == 1.5
    assert parsed["longitude"] is None
    assert list(parsed) == sorted(parsed)


def test_json_line_keeps_non_ascii_characters():
    line = location_context.json_line(_context())
    assert "Clinique Test Étude" in line
    assert "\\u00c9" not in line


def test_json_line_round_trips_to_evidence_mapping():
    context = _context(location_index=7)
    assert json.loads(location_context.json_line(context)) == context.as_evidence()


# ---- taxonomy.get_sparql_endpoint ----


def test_get_sparql_endpoint_default_without_env(monkeypatch):
    monkeypatch.delenv("FUSEKI_URL", raising=False)
    assert taxonomy.get_sparql_endpoint() == taxonomy.DEFAULT_FUSEKI_QUERY_URL


def test_get_sparql_endpoint_uses_env_value(monkeypatch):
    monkeypatch.setenv("FUSEKI_URL", "http://fuseki.invalid:3030/ue/query")
    assert taxonomy.get_sparql_endpoint() == "http://fuseki.invalid:3030/ue/query"


# ---- query_v2.query_v2_cache_stats ----


class _FakeCache:
    def stats(self):
        return {"cache_namespace": "fake", "entries": 4}


def test_query_v2_cache_stats_returns_cache_stats(monkeypatch):
    monkeypatch.setattr(query_v2, "query_v2_cache", _FakeCache())
    assert query_v2.query_v2_cache_stats() == {"cache_namespace": "fake", "entries": 4}


def test_query_v2_cache_stats_real_cache_has_counters():
    stats = query_v2.query_v2_cache_stats()
    for key in ("cache_namespace", "entries", "inflight", "hits", "misses"):
        assert key in stats
    assert stats["backend_executions_avoided"] == stats["hits"] + stats["coalesced_callers"]
