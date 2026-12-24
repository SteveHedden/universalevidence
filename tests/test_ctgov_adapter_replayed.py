"""The ClinicalTrials.gov search adapter, run end to end against a stored answer.

The other tests of this adapter read a reviewed crosswalk file that is not in
the repository, so they cannot run from a fresh clone. Here that one lookup is
replaced by an empty mapping, the registry's answer is a made-up study stored
by the test itself, and the replay layer refuses every other outside request.
The study, its number and its wording are invented.
"""
from __future__ import annotations

import asyncio
import importlib
import json

import httpx
import pytest

import replay_layer
import scripts.query_v2 as engine

# The engine puts scripts/ on the import path and imports these by bare name.
identity = importlib.import_module("live_result_identity")
rules = importlib.import_module("live_result_rules")
v1 = engine.v1

STATE = "https://universalevidence.com/vocab/states/MadeUpState"
STATE_LABEL = "Made-up state"
MESH = "http://id.nlm.nih.gov/mesh/D999999"
INTERVENTION = "https://universalevidence.com/vocab/interventions/MadeUpProgramme"
STUDY_ID = "NCT99999991"


def _raw_study(study_id=STUDY_ID, country="Madeupland"):
    return {
        "protocolSection": {
            "identificationModule": {"nctId": study_id, "briefTitle": "A made-up trial"},
            "statusModule": {
                "overallStatus": "COMPLETED",
                "startDateStruct": {"date": "2020-01"},
            },
            "conditionsModule": {"conditions": ["Made-up condition"]},
            "armsInterventionsModule": {
                "interventions": [{"type": "BEHAVIORAL", "name": "Made-up programme"}]
            },
            "outcomesModule": {"primaryOutcomes": [{"measure": "Made-up measure"}]},
            "contactsLocationsModule": {"locations": [{"country": country}]},
        },
        "derivedSection": {
            "conditionBrowseModule": {"meshes": [{"id": "D999999", "term": "Made-up condition"}]}
        },
        "hasResults": False,
    }


async def _resolve(uri):
    assert uri == STATE
    return engine.ConceptResolution(label=STATE_LABEL, terms=("made-up term",), mesh_uris=())


def _expected_address(**extra):
    params = {
        "format": "json",
        "pageSize": str(engine.CTGOV_STUDY_LIMIT),
        "fields": engine.CTGOV_V2_FIELDS,
        "query.term": (
            '(AREA[ConditionSearch]("made-up term") OR AREA[OutcomeSearch]("made-up term"))'
        ),
        **extra,
    }
    return str(httpx.URL(v1.CTGOV_API_BASE, params=params))


@pytest.fixture
def offline_lookups(monkeypatch):
    """Replace every lookup that would read an untracked file or the database."""
    looked_up: dict[str, list] = {"mesh": [], "labels": []}
    monkeypatch.setattr(identity, "reviewed_interventions", lambda: {})
    # The rules module keeps its own reference to the same lookup.
    monkeypatch.setattr(rules, "reviewed_interventions", lambda: {})
    monkeypatch.setattr(v1, "_source_endpoint", lambda source, fallback: fallback)
    monkeypatch.setattr(v1, "_load_ctgov_intervention_concept_map", lambda: {})

    def states_by_mesh(mesh_uris):
        looked_up["mesh"].extend(mesh_uris)
        return {MESH: (STATE, STATE_LABEL)}

    def interventions_by_label(names):
        looked_up["labels"].extend(names)
        return {"Made-up programme": (INTERVENTION, "Made-up programme")}

    monkeypatch.setattr(engine, "_local_states_by_mesh", states_by_mesh)
    monkeypatch.setattr(v1, "lookup_intervention_concepts_by_label", interventions_by_label)
    monkeypatch.setattr(v1, "lookup_interventions_by_mesh", lambda mesh_uris: {})
    return looked_up


def _run(spec, budget=None):
    adapter = engine.CtgovAdapter(concept_resolver=_resolve)
    return asyncio.run(
        adapter.execute(spec, budget or engine.SourceBudget(), engine.default_region_index())
    )


def _store(directory, address, payload, status=200):
    replay_layer.write_response(
        directory, "GET", address, None, status, "application/json", json.dumps(payload).encode()
    )


def test_state_search_turns_a_stored_registry_answer_into_one_row(
    monkeypatch, tmp_path, offline_lookups
):
    _store(tmp_path, _expected_address(), {"studies": [_raw_study()]})
    with replay_layer.replaying(monkeypatch, tmp_path) as layer:
        branch = _run({"state": STATE})

    assert len(layer.served) == 1 and layer.unused() == []
    assert (branch.truncated, branch.approximate, branch.budget_exhausted) == (False, False, False)
    assert branch.state_enrichment_partial is False
    [row] = branch.rows
    results = row.pop("api_results")
    assert results["status"] == "no_api_numerical_results" and results["rows"] == []
    assert row == {
        "study_id": STUDY_ID,
        "source": "CT.gov",
        "title": "A made-up trial",
        "url": f"https://clinicaltrials.gov/study/{STUDY_ID}",
        "intervention": "Made-up programme",
        "country": "Madeupland",
        "status": "completed",
        "year": 2020,
        "outcomes": [{"type": "pre-specified-measure", "measure": "Made-up measure"}],
        "condition_concept_uri": STATE,
        "condition_concept": STATE_LABEL,
        "state_mappings": [{"uri": STATE, "label": STATE_LABEL, "role": "condition"}],
        "intervention_concept_uri": INTERVENTION,
        "intervention_concept": "Made-up programme",
    }
    assert offline_lookups == {"mesh": [MESH], "labels": ["Made-up programme"]}


def test_a_request_with_no_stored_answer_is_refused_not_sent(
    monkeypatch, tmp_path, offline_lookups
):
    # Only an answer for a different question is stored.
    _store(tmp_path, _expected_address(**{"query.intr": '"something else"'}), {"studies": []})
    with pytest.raises(replay_layer.ReplayMiss):
        with replay_layer.replaying(monkeypatch, tmp_path):
            _run({"state": STATE})


def test_second_page_is_asked_for_with_the_token_from_the_first(
    monkeypatch, tmp_path, offline_lookups
):
    _store(tmp_path, _expected_address(), {"studies": [_raw_study()], "nextPageToken": "made-up-token"})
    _store(
        tmp_path,
        _expected_address(pageToken="made-up-token"),
        {"studies": [_raw_study("NCT99999992")]},
    )
    with replay_layer.replaying(monkeypatch, tmp_path) as layer:
        branch = _run({"state": STATE})

    assert [row["study_id"] for row in branch.rows] == [STUDY_ID, "NCT99999992"]
    assert len(layer.served) == 2 and layer.unused() == []
    assert (branch.truncated, branch.approximate, branch.budget_exhausted) == (False, False, False)


def test_stopping_at_the_page_limit_marks_the_answer_incomplete(
    monkeypatch, tmp_path, offline_lookups
):
    _store(tmp_path, _expected_address(), {"studies": [_raw_study()], "nextPageToken": "made-up-token"})
    with replay_layer.replaying(monkeypatch, tmp_path) as layer:
        branch = _run({"state": STATE}, engine.SourceBudget(max_pages_per_branch=1))

    assert [row["study_id"] for row in branch.rows] == [STUDY_ID]
    assert len(layer.served) == 1
    assert (branch.truncated, branch.approximate, branch.budget_exhausted) == (True, True, True)


@pytest.mark.parametrize("status", [429, 503])
def test_a_busy_or_failing_registry_makes_the_source_unavailable(
    monkeypatch, tmp_path, offline_lookups, status
):
    _store(tmp_path, _expected_address(), {"error": "made up"}, status=status)
    with replay_layer.replaying(monkeypatch, tmp_path):
        with pytest.raises(engine.SourceUnavailable, match=f"CT.gov returned {status}"):
            _run({"state": STATE})


def test_a_study_with_no_usable_number_is_left_out(monkeypatch, tmp_path, offline_lookups):
    blank = _raw_study()
    blank["protocolSection"]["identificationModule"]["nctId"] = ""
    _store(tmp_path, _expected_address(), {"studies": [blank, _raw_study("NCT99999993")]})
    with replay_layer.replaying(monkeypatch, tmp_path):
        branch = _run({"state": STATE})

    assert [row["study_id"] for row in branch.rows] == ["NCT99999993"]
