"""Direct tests for query_interventions helpers that talk to Fuseki or ISRCTN."""

from __future__ import annotations

import asyncio
import importlib
import logging

import pytest

v2 = importlib.import_module("scripts.query_v2")
v1 = v2.v1
fetch_isrctn = importlib.import_module("fetch_isrctn")

QUERY_URL = "http://database.invalid/ds/query"
GRAPH = "https://example.invalid/graph/test"
GRAPH_STORE = "http://database.invalid/ds/data?graph=https%3A%2F%2Fexample.invalid%2Fgraph%2Ftest"


class Resp:
    def __init__(self, payload=None, error=None):
        self._payload = payload
        self._error = error

    def raise_for_status(self):
        if self._error:
            raise self._error

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def fuseki_address(monkeypatch):
    monkeypatch.setenv("FUSEKI_URL", QUERY_URL)


def test_put_graph_sends_turtle_to_graph_store(monkeypatch):
    calls = []
    monkeypatch.setattr(v1.requests, "put", lambda url, **kw: calls.append((url, kw)) or Resp())
    assert v1.put_graph(GRAPH, b"<a> <b> <c> .") is None
    assert calls == [
        (
            GRAPH_STORE,
            {"data": b"<a> <b> <c> .", "headers": {"Content-Type": "text/turtle"}, "timeout": 30},
        )
    ]


def test_put_graph_propagates_http_error(monkeypatch):
    boom = RuntimeError("503")
    monkeypatch.setattr(v1.requests, "put", lambda url, **kw: Resp(error=boom))
    with pytest.raises(RuntimeError, match="503"):
        v1.put_graph(GRAPH, b"")


def test_delete_graph_calls_graph_store(monkeypatch):
    calls = []
    monkeypatch.setattr(v1.requests, "delete", lambda url, **kw: calls.append((url, kw)) or Resp())
    assert v1.delete_graph(GRAPH) is None
    assert calls == [(GRAPH_STORE, {"timeout": 30})]


def test_delete_graph_propagates_http_error(monkeypatch):
    monkeypatch.setattr(v1.requests, "delete", lambda url, **kw: Resp(error=RuntimeError("404")))
    with pytest.raises(RuntimeError, match="404"):
        v1.delete_graph(GRAPH)


@pytest.fixture
def ctgov_fakes(monkeypatch):
    monkeypatch.setattr(v1, "_first_api_param", lambda *args: None)
    monkeypatch.setattr(v1, "_source_endpoint", lambda key, fallback: "https://example.invalid/ctgov/studies")
    calls = []

    def fake_get(url, **kw):
        calls.append((url, kw))
        index = len(calls)
        return Resp({"studies": [{"id": f"NCT9999999{index}"}]})

    monkeypatch.setattr(v1.requests, "get", fake_get)
    return calls


def test_fetch_ctgov_studies_returns_empty_without_mesh_descriptors(ctgov_fakes):
    assert v1.fetch_ctgov_studies(["https://example.invalid/mesh/notadescriptor"], "Wakanda") == []
    assert ctgov_fakes == []


def test_fetch_ctgov_studies_one_request_per_chunk_with_default_region_param(monkeypatch, ctgov_fakes):
    monkeypatch.setattr(v1, "CTGOV_MESH_FILTER_CHUNK_SIZE", 20)
    mesh = [f"https://example.invalid/mesh/D00000{i}" for i in range(1, 4)]
    studies = v1.fetch_ctgov_studies(mesh, "Wakanda")
    assert studies == [{"id": "NCT99999991"}]
    assert ctgov_fakes == [
        (
            "https://example.invalid/ctgov/studies",
            {
                "params": {
                    "filter.advanced": "AREA[ConditionMeshId]D000001 OR AREA[ConditionMeshId]D000002 OR AREA[ConditionMeshId]D000003",
                    "query.locn": "Wakanda",
                },
                "timeout": 30,
            },
        )
    ]


def test_fetch_ctgov_studies_merges_chunks_and_uses_configured_region_param(monkeypatch, ctgov_fakes):
    monkeypatch.setattr(v1, "_first_api_param", lambda source, axis, role: f"{source}.{axis}.{role}")
    mesh = [f"https://example.invalid/mesh/D00000{i}" for i in range(1, 22)]
    studies = v1.fetch_ctgov_studies(mesh, "Wakanda")
    assert studies == [{"id": "NCT99999991"}, {"id": "NCT99999992"}]
    assert [list(kw["params"]) for _, kw in ctgov_fakes] == [
        ["filter.advanced", "ctgov.region.live_api_param"],
        ["filter.advanced", "ctgov.region.live_api_param"],
    ]
    assert ctgov_fakes[1][1]["params"]["filter.advanced"] == "AREA[ConditionMeshId]D0000021"


def test_fetch_ctgov_studies_missing_studies_key_adds_nothing(monkeypatch, ctgov_fakes):
    monkeypatch.setattr(v1.requests, "get", lambda url, **kw: Resp({}))
    assert v1.fetch_ctgov_studies(["https://example.invalid/mesh/D000001"], "Wakanda") == []


def test_fetch_ctgov_studies_propagates_http_error(monkeypatch, ctgov_fakes):
    monkeypatch.setattr(v1.requests, "get", lambda url, **kw: Resp(error=RuntimeError("429")))
    with pytest.raises(RuntimeError, match="429"):
        v1.fetch_ctgov_studies(["https://example.invalid/mesh/D000001"], "Wakanda")


XWALK_TTL = """@prefix ue: <{ue}> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<https://example.invalid/e/1> ue:rawText "  Raw   One " ; skos:exactMatch <https://example.invalid/c/exact> .
<https://example.invalid/e/2> ue:rawText "Raw Two" ; skos:closeMatch <https://example.invalid/c/close> .
<https://example.invalid/e/3> ue:rawText "Raw Three" .
<https://example.invalid/e/4> ue:rawText "" ; skos:exactMatch <https://example.invalid/c/blank> .
"""
XWALK_EXPECTED = {
    "Raw One": "https://example.invalid/c/exact",
    "Raw Two": "https://example.invalid/c/close",
}

GETTERS = [
    ("get_isrctn_conditions_xwalk", "_ISRCTN_CONDITIONS_XWALK", "isrctn-states-crosswalk.ttl"),
    ("get_isrctn_interventions_xwalk", "_ISRCTN_INTERVENTIONS_XWALK", "isrctn-interventions-crosswalk.ttl"),
    ("get_isrctn_regions_xwalk", "_ISRCTN_REGIONS_XWALK", "isrctn-regions-crosswalk.ttl"),
]


@pytest.fixture
def vocab_dir(monkeypatch, tmp_path):
    (tmp_path / "crosswalks").mkdir()
    monkeypatch.setattr(v1, "VOCABULARIES_DIR", tmp_path)
    return tmp_path


@pytest.mark.parametrize(("getter", "cache", "filename"), GETTERS)
def test_xwalk_getter_loads_local_ttl_and_caches(monkeypatch, vocab_dir, getter, cache, filename):
    (vocab_dir / "crosswalks" / filename).write_text(XWALK_TTL.format(ue=v1.UE))
    monkeypatch.setattr(v1, cache, None)
    monkeypatch.setattr(v1, "_load_fuseki_xwalk", lambda: pytest.fail("must not query Fuseki"))
    first = getattr(v1, getter)()
    assert first == XWALK_EXPECTED
    (vocab_dir / "crosswalks" / filename).write_text("")
    assert getattr(v1, getter)() is first
    assert getattr(v1, cache) is first


@pytest.mark.parametrize(("getter", "cache", "filename"), GETTERS)
def test_xwalk_getter_falls_back_to_fuseki_when_file_missing(monkeypatch, vocab_dir, getter, cache, filename):
    sentinel = {"fallback": "https://example.invalid/c/fb"}
    monkeypatch.setattr(v1, cache, None)
    monkeypatch.setattr(v1, "_load_fuseki_xwalk", lambda: sentinel)
    assert getattr(v1, getter)() is sentinel


@pytest.mark.parametrize(("getter", "cache", "filename"), GETTERS)
def test_xwalk_getter_returns_preset_cache_without_loading(monkeypatch, vocab_dir, getter, cache, filename):
    preset = {"preset": "https://example.invalid/c/p"}
    monkeypatch.setattr(v1, cache, preset)
    monkeypatch.setattr(v1, "_load_fuseki_xwalk", lambda: pytest.fail("no load expected"))
    assert getattr(v1, getter)() is preset


LABELS = {
    "https://example.invalid/c/drug-search": "Search Drug",
    "https://example.invalid/c/drug-x": "Drug X",
    "https://example.invalid/c/cond-x": "Cond X",
    "https://example.invalid/c/cond-search": "Search Cond",
    "https://example.invalid/c/state-x": "State X",
    "https://example.invalid/c/region-adm1": "Region Adm1",
    "https://example.invalid/c/region-country": "Region Country",
}


@pytest.fixture
def isrctn_env(monkeypatch):
    state = {
        "intr": {"Drug X": "https://example.invalid/c/drug-x"},
        "cond": {
            "Condition X": "https://example.invalid/c/cond-x",
            "Measure X": "https://example.invalid/c/state-x",
            "Measure Y": "https://example.invalid/c/not-a-state",
        },
        "region": {
            "Town, Wakanda": "https://example.invalid/c/region-adm1",
            "Wakanda": "https://example.invalid/c/region-country",
        },
        "fetched": [],
        "results": [],
    }

    async def fake_fetch(params):
        state["fetched"].append(params)
        return state["results"]

    monkeypatch.setattr(fetch_isrctn, "fetch_isrctn", fake_fetch)
    monkeypatch.setattr(v1, "get_concept_label", lambda uri: LABELS.get(uri))
    monkeypatch.setattr(v1, "get_isrctn_interventions_xwalk", lambda: state["intr"])
    monkeypatch.setattr(v1, "get_isrctn_conditions_xwalk", lambda: state["cond"])
    monkeypatch.setattr(v1, "get_isrctn_regions_xwalk", lambda: state["region"])
    monkeypatch.setattr(v1, "_load_state_concept_uris", lambda: {"https://example.invalid/c/state-x"})
    return state


def run_live(env, results, intr_terms=(), intervention=None, condition=None, cond_label=None, tracker=None):
    env["results"] = list(results)

    async def go():
        if tracker is not None:
            v1._SOURCE_COMPLETION.set(tracker)
        return await v1._run_isrctn_live(
            {"q": "x"}, list(intr_terms), intervention, condition, cond_label
        )

    return asyncio.run(go())


def test_run_isrctn_live_fetch_failure_marks_error_and_returns_empty(isrctn_env, monkeypatch, caplog):
    async def boom(params):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(fetch_isrctn, "fetch_isrctn", boom)
    tracker = {}
    with caplog.at_level(logging.WARNING, logger=v1.logger.name):
        assert run_live(isrctn_env, [], tracker=tracker) == []
    assert tracker == {"isrctn": "error"}
    assert "ISRCTN request failed: upstream down" in caplog.text


def test_run_isrctn_live_passes_params_and_pops_mesh_uris(isrctn_env):
    study = {"isrctn_id": "ISRCTN99999991", "intervention_mesh_uris": ["https://example.invalid/mesh/D000001"]}
    result = run_live(isrctn_env, [study])
    assert isrctn_env["fetched"] == [{"q": "x"}]
    assert result == [{"isrctn_id": "ISRCTN99999991"}]


def test_run_isrctn_live_stamps_intervention_from_search_term(isrctn_env):
    study = {"drug_names_list": ["Drug X"]}
    uri = "https://example.invalid/c/drug-search"
    result = run_live(isrctn_env, [study], intr_terms=["term"], intervention=uri)
    assert result == [
        {"drug_names_list": ["Drug X"], "intervention_concept": "Search Drug", "intervention_concept_uri": uri}
    ]


def test_run_isrctn_live_intervention_search_ignored_without_terms(isrctn_env):
    result = run_live(isrctn_env, [{}], intervention="https://example.invalid/c/drug-search")
    assert result == [{}]


def test_run_isrctn_live_intervention_crosswalk_uses_normalised_names(isrctn_env):
    study = {"drug_names_list": ["nothing"], "intervention_descriptions": ["Drug   X"]}
    isrctn_env["intr"] = {"Drug X": "https://example.invalid/c/drug-x"}
    result = run_live(isrctn_env, [study])
    assert result[0]["intervention_concept_uri"] == "https://example.invalid/c/drug-x"
    assert result[0]["intervention_concept"] == "Drug X"


def test_run_isrctn_live_condition_crosswalk_beats_search_axis(isrctn_env):
    study = {"condition_descriptions": ["unknown", "Condition  X"]}
    result = run_live(
        isrctn_env, [study], condition="https://example.invalid/c/cond-search", cond_label="Search Cond"
    )
    assert result == [
        {
            "condition_descriptions": ["unknown", "Condition  X"],
            "condition_concept_uri": "https://example.invalid/c/cond-x",
            "condition_concept": "Cond X",
        }
    ]


def test_run_isrctn_live_condition_falls_back_to_search_axis(isrctn_env):
    result = run_live(
        isrctn_env,
        [{"condition_descriptions": ["unknown"]}],
        condition="https://example.invalid/c/cond-search",
        cond_label="Search Cond",
    )
    assert result[0]["condition_concept"] == "Search Cond"
    assert result[0]["condition_concept_uri"] == "https://example.invalid/c/cond-search"


def test_run_isrctn_live_condition_fallback_needs_label_and_uri(isrctn_env):
    result = run_live(isrctn_env, [{}], condition="https://example.invalid/c/cond-search", cond_label=None)
    assert result == [{}]


def test_run_isrctn_live_outcome_states_only_when_known_state(isrctn_env):
    outcomes = [
        {"measure": " Measure  X "},
        {"measure": "Measure Y"},
        {"measure": "   "},
        {"measure": "Measure X", "state_concept_uri": "https://example.invalid/c/preset"},
        {},
    ]
    result = run_live(isrctn_env, [{"outcomes": outcomes}])
    assert result[0]["outcomes"] == [
        {
            "measure": " Measure  X ",
            "state_concept_uri": "https://example.invalid/c/state-x",
            "state_concept": "State X",
        },
        {"measure": "Measure Y"},
        {"measure": "   "},
        {"measure": "Measure X", "state_concept_uri": "https://example.invalid/c/preset"},
        {},
    ]


def test_run_isrctn_live_region_prefers_admin1_for_single_country(isrctn_env):
    study = {"countries": ["Wakanda"], "study_locations": ["Elsewhere", "Town"]}
    result = run_live(isrctn_env, [study])
    assert result[0]["location_concept_uri"] == "https://example.invalid/c/region-adm1"
    assert result[0]["location_concept"] == "Region Adm1"


def test_run_isrctn_live_region_country_fallback(isrctn_env):
    study = {"countries": ["Nowhere", "Wakanda"], "study_locations": ["Town"]}
    result = run_live(isrctn_env, [study])
    assert result[0]["location_concept_uri"] == "https://example.invalid/c/region-country"
    assert result[0]["location_concept"] == "Region Country"


def test_run_isrctn_live_region_skips_admin1_when_several_countries(isrctn_env):
    study = {"countries": ["Wakanda", "Nowhere"], "study_locations": ["Town"]}
    result = run_live(isrctn_env, [study])
    assert result[0]["location_concept_uri"] == "https://example.invalid/c/region-country"
    assert result[0]["location_concept"] == "Region Country"


def test_run_isrctn_live_region_preset_is_left_alone(isrctn_env):
    study = {"countries": ["Wakanda"], "location_concept_uri": "https://example.invalid/c/preset"}
    result = run_live(isrctn_env, [study])
    assert result == [study]
    assert "location_concept" not in result[0]


def test_run_isrctn_live_region_without_match_adds_nothing(isrctn_env):
    result = run_live(isrctn_env, [{"countries": ["Nowhere"], "study_locations": ["Town"]}])
    assert result == [{"countries": ["Nowhere"], "study_locations": ["Town"]}]
