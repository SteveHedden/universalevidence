"""Direct tests for scripts/study_projects.py (validation, RDF, preparation, active snapshot, cards, CLI)."""
import copy
import hashlib
import importlib
import json
import shutil
import sys
from pathlib import Path

import pytest

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
projects = importlib.import_module("study_projects")
tx = importlib.import_module("reviewed_snapshot")
kit = importlib.import_module("round2_projects_kit")

REPO = Path(__file__).resolve().parents[1]
UE = "https://universalevidence.com/"
STUDY = UE + "studies/ctgov/NCT99999991"
CONTEXT = STUDY + "/contexts/1"
COMPONENT = STUDY + "/components/1"
ORG = UE + "agents/example-org"
OCCURRENCE = "https://example.invalid/occurrences/1"
STATE = projects.STATE + "Stunting"
INTERVENTION = projects.INTERVENTION + "OralNutritionalSupplementation"
REVIEWED = "2026-01-01T00:00:00Z"


@pytest.fixture(autouse=True)
def fresh_cache():
    projects.cached.cache_clear()
    yield
    projects.cached.cache_clear()


def evidence():
    return {"path": "evidence/e1.txt", "sha256": "a" * 64, "locator": "e1#p1",
            "url": "https://example.invalid/e1", "quote": "exact words"}


def agents_doc():
    return {"organizations": [{"id": ORG, "name": "Example Org",
                               "roles": [{"uri": OCCURRENCE, "study_uri": STUDY}]}],
            "unresolved": [], "sites": [],
            "source_inventory": [{"source": "ctgov", "study_id": "NCT99999991", "record": "rev-1"}]}


def study_doc():
    return {"id": STUDY, "title": "Example Study", "source": "ctgov", "study_id": "NCT99999991",
            "source_url": "https://example.invalid/ctgov/NCT99999991", "reviewed_at": REVIEWED, "status": "completed",
            "contexts": [{"id": CONTEXT, "state": STATE, "reason": "Stunting is the stated target",
                          "intent_evidence": [evidence()],
                          "interventions": [{"uri": INTERVENTION, "component_id": COMPONENT, "label": "Supplement",
                                             "arm": "intervention"}]}],
            "roles": [{"occurrence": OCCURRENCE, "name": "Example Org", "role": "implementer",
                       "scope": {"kind": "context", "id": CONTEXT}, "delivery_rationale": "delivers doses",
                       "evidence": [evidence()], "organization_id": ORG}]}


def snapshot_doc():
    return {"version": 1, "reviewed_at": REVIEWED,
            "assignments": [{"id": "slice-1", "source": "ctgov", "study_id": "NCT99999991", "status": "eligible",
                             "reason": "in scope", "evidence": [evidence()]}],
            "studies": [study_doc()]}


def cohort_doc():
    return {"slices": [{"id": "slice-1"}]}


def check(data=None, cohort=None, agents=None, previous=None):
    projects.validate(data or snapshot_doc(), cohort or cohort_doc(), agents or agents_doc(), previous)


def test_iri_accepts_absolute_http_and_https():
    assert projects.iri("https://example.invalid/a") == "https://example.invalid/a"
    assert projects.iri("http://example.invalid") == "http://example.invalid"


@pytest.mark.parametrize("value", ["ftp://example.invalid/a", "/relative/path", "https://", "https://example.invalid/a b",
                                   "https://example.invalid/a\nb", "example.invalid"])
def test_iri_rejects_other_identities(value):
    with pytest.raises(ValueError) as caught:
        projects.iri(value)
    assert str(caught.value) == "Invalid absolute identity: " + value


def test_date_requires_value_and_timezone():
    assert projects.date("2026-01-01T00:00:00Z") is None
    assert projects.date("2026-01-01T00:00:00+02:00") is None
    for empty in ("", None):
        with pytest.raises(ValueError, match="^Review date required$"):
            projects.date(empty)
    with pytest.raises(ValueError, match="^Review timestamp requires timezone$"):
        projects.date("2026-01-01T00:00:00")
    with pytest.raises(ValueError):
        projects.date("not a date")


def test_refs_finds_nested_sealed_references_only():
    value = {"a": {"path": "p1", "sha256": "h1", "extra": 1}, "b": [{"path": "p2"}, [{"c": {"path": "p3", "sha256": "h3"}}]],
             "sha256": "lonely"}
    assert list(projects.refs(value)) == [{"path": "p1", "sha256": "h1"}, {"path": "p3", "sha256": "h3"}]
    assert list(projects.refs("text")) == []
    assert list(projects.refs({"path": "p", "sha256": "h"})) == [{"path": "p", "sha256": "h"}]


def test_support_accepts_complete_evidence():
    assert projects.support([evidence()]) is None


@pytest.mark.parametrize("items,message", [
    ([], "Located source evidence required"),
    (None, "Located source evidence required"),
    ([{**evidence(), "locator": ""}], "Evidence requires capture, hash, locator and source URL"),
    ([{k: v for k, v in evidence().items() if k != "path"}], "Evidence requires capture, hash, locator and source URL"),
    ([{k: v for k, v in evidence().items() if k != "sha256"}], "Evidence requires capture, hash, locator and source URL"),
    ([{k: v for k, v in evidence().items() if k != "url"}], "Evidence requires capture, hash, locator and source URL"),
    ([evidence(), {**evidence(), "url": "not-a-url"}], "Invalid absolute identity: not-a-url"),
])
def test_support_rejects_incomplete_evidence(items, message):
    with pytest.raises(ValueError) as caught:
        projects.support(items)
    assert str(caught.value) == message


def test_identity_index_maps_role_uris_to_organizations():
    agents = {"organizations": [{"id": "o1", "name": "One", "roles": [{"uri": "u1", "study_uri": "s1"}, {"uri": "u2", "study_uri": "s2"}]},
                                {"id": "o2", "name": "Two"}]}
    assert projects.identity_index(agents) == {"u1": {"id": "o1", "name": "One", "study_uri": "s1"},
                                               "u2": {"id": "o1", "name": "One", "study_uri": "s2"}}
    assert projects.identity_index({}) == {}


def test_validate_accepts_the_minimal_reviewed_snapshot():
    assert projects.validate(snapshot_doc(), cohort_doc(), agents_doc()) is None


def test_validate_accepts_scopes_aliases_and_other_registries():
    data = snapshot_doc()
    study = data["studies"][0]
    study["aliases"] = [{"source": "isrctn", "study_id": "ISRCTN99999991", "verification": {"note": "same trial"}}]
    study["roles"].append({"occurrence": OCCURRENCE, "name": "Example Org", "role": "funder",
                           "scope": {"kind": "study", "id": STUDY}, "evidence": [evidence()]})
    study["roles"].append({"occurrence": OCCURRENCE, "name": "Example Org", "role": "implementer",
                           "scope": {"kind": "component", "id": COMPONENT}, "delivery_rationale": "x", "evidence": [evidence()]})
    check(data)
    other = snapshot_doc()
    other["studies"][0].update(source="iati", study_id="anything goes here")
    check(other, agents=agents_doc())


def mutate(change):
    data, agents = snapshot_doc(), agents_doc()
    change(data, agents)
    return data, agents


def run_invalid(change, cohort=None):
    data, agents = mutate(change)
    with pytest.raises(ValueError) as caught:
        projects.validate(data, cohort or cohort_doc(), agents)
    return str(caught.value)


HEADER = [
    (lambda d, a: d.update(version=2), "Unsupported project snapshot version"),
    (lambda d, a: d.pop("version"), "Unsupported project snapshot version"),
    (lambda d, a: d.update(reviewed_at=""), "Review date required"),
    (lambda d, a: d.update(reviewed_at="2026-01-01T00:00:00"), "Review timestamp requires timezone"),
    (lambda d, a: d["assignments"].append(copy.deepcopy(d["assignments"][0])), "Every frozen assignment needs exactly one disposition"),
    (lambda d, a: d["assignments"][0].update(id="other-slice"), "Every frozen assignment needs exactly one disposition"),
    (lambda d, a: d["assignments"][0].update(status="maybe"), "Assignment needs an evidenced disposition"),
    (lambda d, a: d["assignments"][0].update(reason=""), "Assignment needs an evidenced disposition"),
    (lambda d, a: d["assignments"][0].update(evidence=[]), "Assignment needs an evidenced disposition"),
]


@pytest.mark.parametrize("change,message", HEADER)
def test_validate_rejects_bad_header_or_assignments(change, message):
    assert run_invalid(change) == message


@pytest.mark.parametrize("status", ["eligible", "excluded", "blocked", "unresolved", "duplicate"])
def test_validate_accepts_each_assignment_status(status):
    data = snapshot_doc()
    data["assignments"][0]["status"] = status
    check(data)


STUDY_LEVEL = [
    (lambda d, a: d["studies"][0].update(id="not-a-url"), "Invalid absolute identity: not-a-url"),
    (lambda d, a: d["studies"][0].update(source_url="mailto:x"), "Invalid absolute identity: mailto:x"),
    (lambda d, a: d["studies"][0].update(reviewed_at="2026-01-01T00:00:00"), "Review timestamp requires timezone"),
    (lambda d, a: d["studies"][0].update(study_id="NCT1234"), "Malformed registry study identifier"),
    (lambda d, a: d["studies"][0].update(source="aea", study_id="AEARCTR-123"), "Malformed registry study identifier"),
    (lambda d, a: d["studies"][0].update(source="isrctn", study_id="ISRCTN1"), "Malformed registry study identifier"),
    (lambda d, a: d["studies"][0].update(id="https://example.invalid/studies/1"), "Use reviewed UE study identity"),
    (lambda d, a: d["studies"][0].update(title=""), "Duplicate/malformed study"),
    (lambda d, a: d["studies"][0].update(status="current"), "Retained study metadata cannot assert current operation"),
    (lambda d, a: d["studies"][0].update(status="operating"), "Retained study metadata cannot assert current operation"),
    (lambda d, a: d["studies"][0].update(status="verified-current"), "Retained study metadata cannot assert current operation"),
    (lambda d, a: d["studies"][0].update(aliases=[{"source": "ctgov", "study_id": "NCT1"}]), "Malformed registry alias"),
    (lambda d, a: d["studies"][0].update(aliases=[{"source": "isrctn", "study_id": "ISRCTN99999991"}]),
     "Cross-registry alias needs independent verification"),
]


@pytest.mark.parametrize("change,message", STUDY_LEVEL)
def test_validate_rejects_bad_study_identity(change, message):
    assert run_invalid(change) == message


def test_validate_rejects_duplicate_study_ids():
    def duplicate(d, a):
        d["studies"].append(copy.deepcopy(d["studies"][0]))
        d["assignments"].append({**d["assignments"][0], "id": "slice-2"})
    assert run_invalid(duplicate, {"slices": [{"id": "slice-1"}, {"id": "slice-2"}]}) == "Duplicate/malformed study"


def test_validate_rejects_alias_shared_between_study_cards():
    def share(d, a):
        second = {**study_doc(), "id": UE + "studies/ctgov/NCT99999992", "study_id": "NCT99999992", "contexts": [], "roles": [],
                  "aliases": [{"source": "ctgov", "study_id": "NCT99999991", "verification": {"n": 1}}]}
        d["studies"].append(second)
        d["assignments"].append({**d["assignments"][0], "id": "slice-2"})
    message = run_invalid(share, {"slices": [{"id": "slice-1"}, {"id": "slice-2"}]})
    assert message == "Registry alias belongs to multiple study cards"


def first_context(d):
    return d["studies"][0]["contexts"][0]


CONTEXT_LEVEL = [
    (lambda d, a: first_context(d).update(id="bad id"), "Invalid absolute identity: bad id"),
    (lambda d, a: first_context(d).update(status="deleted"), "Invalid attribution revision status"),
    (lambda d, a: first_context(d).update(state="https://example.invalid/states/Stunting"), "Reviewed State intent rationale required"),
    (lambda d, a: first_context(d).update(reason=""), "Reviewed State intent rationale required"),
    (lambda d, a: first_context(d).update(intent_evidence=[]), "Located source evidence required"),
    (lambda d, a: first_context(d).update(interventions=[]), "Context requires intervention attribution"),
    (lambda d, a: first_context(d)["interventions"][0].update(uri="https://example.invalid/i"), "Canonical intervention required"),
    (lambda d, a: first_context(d)["interventions"][0].update(component_id="bad id"), "Invalid absolute identity: bad id"),
    (lambda d, a: first_context(d)["interventions"][0].update(arm="both"), "Explicit arm required"),
]


@pytest.mark.parametrize("change,message", CONTEXT_LEVEL)
def test_validate_rejects_bad_contexts(change, message):
    assert run_invalid(change) == message


def test_validate_accepts_each_context_status_and_comparator_arm():
    for status in ("active", "withdrawn", "superseded"):
        data = snapshot_doc()
        first_context(data)["status"] = status
        check(data)
    data = snapshot_doc()
    first_context(data)["interventions"][0]["arm"] = "comparator"
    check(data)


def test_validate_rejects_repeated_context_and_reused_component():
    def repeat(d, a):
        d["studies"][0]["contexts"].append(copy.deepcopy(first_context(d)))
    assert run_invalid(repeat) == "Duplicate context identity"

    def reuse(d, a):
        second = copy.deepcopy(first_context(d))
        second["id"] = STUDY + "/contexts/2"
        d["studies"][0]["contexts"].append(second)
    assert run_invalid(reuse) == "Component scope reused across contexts"


def first_role(d):
    return d["studies"][0]["roles"][0]


def drop_occurrence(d, a):
    a["organizations"][0]["roles"] = []


ROLE_LEVEL = [
    (lambda d, a: first_role(d).update(occurrence="bad id"), "Invalid absolute identity: bad id"),
    (lambda d, a: first_role(d).update(evidence=[]), "Located source evidence required"),
    (lambda d, a: first_role(d).update(name=""), "Reported name and role required"),
    (lambda d, a: first_role(d).update(role=""), "Reported name and role required"),
    (lambda d, a: first_role(d).update(scope={"kind": "context", "id": "elsewhere"}), "Role outside supported study/context/component scope"),
    (lambda d, a: first_role(d).update(scope={"kind": "galaxy", "id": STUDY}), "Role outside supported study/context/component scope"),
    (lambda d, a: first_role(d).update(scope={"kind": "study", "id": STUDY}), "Implementation requires explicit scoped delivery evidence"),
    (lambda d, a: first_role(d).pop("delivery_rationale"), "Implementation requires explicit scoped delivery evidence"),
    (drop_occurrence, "Source occurrence does not belong to this verified study"),
    (lambda d, a: a["organizations"][0]["roles"][0].update(study_uri=UE + "studies/ctgov/NCT99999994"),
     "Source occurrence does not belong to this verified study"),
    (lambda d, a: first_role(d).update(organization_id=UE + "agents/someone-else"), "Organization identity must match active reviewed occurrence"),
]


@pytest.mark.parametrize("change,message", ROLE_LEVEL)
def test_validate_rejects_bad_roles(change, message):
    assert run_invalid(change) == message


def test_validate_finds_occurrences_in_unresolved_and_sites():
    def move_to_unresolved(d, a):
        a["unresolved"] = [{"roles": a["organizations"][0]["roles"]}]
        a["organizations"][0]["roles"] = []
        first_role(d).pop("organization_id")
    data, agents = mutate(move_to_unresolved)
    projects.validate(data, cohort_doc(), agents)
    data, agents = mutate(lambda d, a: first_role(d).pop("organization_id"))
    agents["organizations"][0]["roles"] = []
    agents["sites"] = [{"uri": OCCURRENCE, "study_uri": STUDY}]
    projects.validate(data, cohort_doc(), agents)


def test_validate_accepts_occurrence_belonging_to_alias_study():
    data, agents = mutate(lambda d, a: d["studies"][0].update(
        aliases=[{"source": "isrctn", "study_id": "ISRCTN99999991", "verification": {"n": 1}}]))
    agents["organizations"][0]["roles"][0]["study_uri"] = UE + "studies/isrctn/ISRCTN99999991"
    projects.validate(data, cohort_doc(), agents)


def test_validate_revision_rules_against_previous_snapshot():
    previous = snapshot_doc()
    check(snapshot_doc(), previous=previous)
    data = snapshot_doc()
    data["studies"][0]["title"] = "Corrected title"
    with pytest.raises(ValueError, match="^Changed study requires prior reviewed payload hash$"):
        check(data, previous=previous)
    data["studies"][0]["revision_of"] = tx.sha(tx.encoded(previous["studies"][0]))
    check(data, previous=previous)
    data["studies"][0]["revision_of"] = "0" * 64
    with pytest.raises(ValueError, match="^Changed study requires prior reviewed payload hash$"):
        check(data, previous=previous)


def test_validate_requires_old_studies_and_contexts_retained():
    previous = snapshot_doc()
    previous["studies"].append({**study_doc(), "id": UE + "studies/ctgov/NCT99999993", "contexts": [], "roles": [], "study_id": "NCT99999993"})
    with pytest.raises(ValueError, match="^Retain withdrawn study identities in revisions$"):
        check(snapshot_doc(), previous=previous)
    previous = snapshot_doc()
    extra = copy.deepcopy(first_context(previous))
    extra.update(id=STUDY + "/contexts/9")
    extra["interventions"][0]["component_id"] = COMPONENT + "9"
    previous["studies"][0]["contexts"].append(extra)
    data = snapshot_doc()
    data["studies"][0]["revision_of"] = tx.sha(tx.encoded(previous["studies"][0]))
    with pytest.raises(ValueError, match="^Retain withdrawn/superseded contexts in revisions$"):
        check(data, previous=previous)
