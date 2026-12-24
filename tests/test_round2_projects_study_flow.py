"""Direct tests for study_projects graph_bytes, bind_followups, prepare, active, cached, project_cards and main."""
import copy
import hashlib
import importlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
projects = importlib.import_module("study_projects")
tx = importlib.import_module("reviewed_snapshot")
kit = importlib.import_module("round2_projects_kit")
base = importlib.import_module("test_round2_projects_study")

REPO = Path(__file__).resolve().parents[1]
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
PICO = "http://data.cochrane.org/ontologies/pico/"
DCT = "http://purl.org/dc/terms/"
PROV = "http://www.w3.org/ns/prov#"
SCHEMA = "https://schema.org/"
UEO = "https://universalevidence.com/ontology/"
SNAPSHOT = "https://universalevidence.com/study-implementation/snapshot"


@pytest.fixture(autouse=True)
def fresh_cache():
    projects.cached.cache_clear()
    yield
    projects.cached.cache_clear()


def plain_sha(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    return hashlib.sha256(text.encode()).hexdigest()


def triples(raw):
    return {(str(s), str(p), o) for s, p, o in Graph().parse(data=raw.decode(), format="nt")}


def uri(text):
    return URIRef(text)


def expected_minimal_triples(data):
    ev = data["studies"][0]["roles"][0]["evidence"][0]
    node = "https://universalevidence.com/study-implementation/evidence/" + plain_sha(ev)
    role = "https://universalevidence.com/study-implementation/roles/" + plain_sha(data["studies"][0]["roles"][0])
    group = base.COMPONENT + "/group"
    rows = [
        (SNAPSHOT, RDF_TYPE, uri(PROV + "Entity")),
        (SNAPSHOT, DCT + "description", Literal(json.dumps(data, ensure_ascii=False, sort_keys=True))),
        (base.STUDY, RDF_TYPE, uri(UEO + "Study")),
        (base.STUDY, DCT + "title", Literal("Example Study")),
        (base.STUDY, DCT + "source", uri("https://example.invalid/ctgov/NCT99999991")),
        (base.STUDY, UEO + "studyContext", uri(base.CONTEXT)),
        (base.CONTEXT, RDF_TYPE, uri(PICO + "PICO")),
        (base.CONTEXT, SCHEMA + "creativeWorkStatus", Literal("active")),
        (base.CONTEXT, DCT + "description", Literal("Stunting is the stated target")),
        (base.CONTEXT, PROV + "generatedAtTime", Literal("2026-01-01T00:00:00+00:00", datatype=uri("http://www.w3.org/2001/XMLSchema#dateTime"))),
        (base.CONTEXT, UEO + "intendedState", uri(base.STATE)),
        (base.CONTEXT, PICO + "interventionGroup", uri(group)),
        (base.CONTEXT, PROV + "wasDerivedFrom", uri(node)),
        (group, RDF_TYPE, uri(PICO + "InterventionGroup")),
        (group, PICO + "intervention", uri(base.COMPONENT)),
        (base.COMPONENT, RDF_TYPE, uri(PICO + "Intervention")),
        (base.COMPONENT, UEO + "taxonomyConcept", uri(base.INTERVENTION)),
        (base.COMPONENT, DCT + "description", Literal("Supplement")),
        (node, RDF_TYPE, uri(PROV + "Entity")),
        (node, DCT + "source", uri(ev["url"])),
        (node, DCT + "identifier", Literal(ev["sha256"])),
        (node, DCT + "description", Literal(json.dumps(ev, sort_keys=True))),
        (role, RDF_TYPE, uri(SCHEMA + "Role")),
        (role, SCHEMA + "about", uri(base.CONTEXT)),
        (role, SCHEMA + "member", uri(base.OCCURRENCE)),
        (role, SCHEMA + "roleName", Literal("implementer")),
        (role, DCT + "description", Literal(json.dumps(data["studies"][0]["roles"][0], sort_keys=True))),
        (role, PROV + "wasDerivedFrom", uri(node)),
    ]
    return {(s, p, o) for s, p, o in rows}


def test_graph_bytes_pins_every_triple_of_a_minimal_snapshot():
    data = base.snapshot_doc()
    raw = projects.graph_bytes(data)
    assert triples(raw) == expected_minimal_triples(data)
    assert len(raw.splitlines()) == 28


def test_graph_bytes_is_sorted_deterministic_and_does_not_change_input():
    data = base.snapshot_doc()
    before = copy.deepcopy(data)
    raw = projects.graph_bytes(data)
    lines = raw.decode().splitlines(keepends=True)
    assert lines == sorted(lines)
    assert projects.graph_bytes(data) == raw
    assert data == before


def test_graph_bytes_marks_comparator_and_context_status():
    data = base.snapshot_doc()
    context = data["studies"][0]["contexts"][0]
    context["status"] = "withdrawn"
    context["interventions"][0]["arm"] = "comparator"
    rows = triples(projects.graph_bytes(data))
    group = base.COMPONENT + "/group"
    assert (base.CONTEXT, PICO + "comparatorGroup", uri(group)) in rows
    assert (base.CONTEXT, PICO + "interventionGroup", uri(group)) not in rows
    assert (base.CONTEXT, SCHEMA + "creativeWorkStatus", Literal("withdrawn")) in rows


def test_graph_bytes_empty_snapshot_is_only_the_dataset_node():
    data = {"studies": []}
    assert triples(projects.graph_bytes(data)) == {
        (SNAPSHOT, RDF_TYPE, uri(PROV + "Entity")),
        (SNAPSHOT, DCT + "description", Literal('{"studies": []}'))}


def test_bind_followups_fingerprints_matching_studies_without_review_time():
    data = base.snapshot_doc()
    data["agents_transaction"] = "tx-1"
    data["studies"][0]["aliases"] = [{"source": "isrctn", "study_id": "ISRCTN99999991", "verification": {"n": 1}}]
    data["assignments"] = [{"id": "a", "source": "ctgov", "study_id": "NCT99999991"},
                           {"id": "b", "source": "isrctn", "study_id": "ISRCTN99999991"},
                           {"id": "c", "source": "ctgov", "study_id": "NCT99999994"}]
    projects.bind_followups(data)
    semantic = [{k: v for k, v in data["studies"][0].items() if k != "reviewed_at"}]
    assert [a["proposed_facts_sha256"] for a in data["assignments"]] == [plain_sha(semantic), plain_sha(semantic), plain_sha([])]
    assert {a["identity_snapshot"] for a in data["assignments"]} == {"tx-1"}
    assert "reviewed_at" in data["studies"][0]


def test_bind_followups_changes_with_facts_but_not_with_review_time():
    def fingerprint(change):
        data = base.snapshot_doc()
        data["agents_transaction"] = "t"
        change(data["studies"][0])
        projects.bind_followups(data)
        return data["assignments"][0]["proposed_facts_sha256"]
    original = fingerprint(lambda s: None)
    assert fingerprint(lambda s: s.update(reviewed_at="2030-01-01T00:00:00Z")) == original
    assert fingerprint(lambda s: s.update(title="Different")) != original


def seal(value, real):
    if isinstance(value, dict):
        return dict(real) if value == base.evidence() else {k: seal(v, real) for k, v in value.items()}
    if isinstance(value, list):
        return [seal(v, real) for v in value]
    return value


def build_world(root, monkeypatch, mutate=None, name="projects.json", agents=None):
    root = Path(root)
    real = kit.evidence_item(root)
    agents_receipt = kit.publish_store(root, projects.AGENTS, {"agents.json": tx.encoded(agents or base.agents_doc())},
                                       proposer="agents-a", reviewer="agents-b", tag="agents")
    data = seal(base.snapshot_doc(), real)
    data.update(cohort=kit.put(root, "inputs/cohort.json", base.cohort_doc()), agents_transaction=agents_receipt["transaction"],
                contract={"sha256": "c" * 64},
                model_review=kit.put(root, "inputs/model-review.json",
                                     {"approved": True, "contract_sha256": "c" * 64, "reviewer": "model-reviewer"}))
    if mutate:
        mutate(data)
    kit.put(root, "inputs/" + name, data)
    for shape in ("study-implementation-shapes.ttl", "study-implementation.ttl"):
        (root / "ontology").mkdir(exist_ok=True)
        shutil.copy(REPO / "ontology" / shape, root / "ontology" / shape)
    kit.put(root, "scripts/study_projects.py", b"# stand-in for the sealed script\n")
    monkeypatch.setattr(projects, "__file__", str(root / "scripts/study_projects.py"))
    return data, agents_receipt


def approve_and_publish(root, out="out/p1"):
    proposal_raw = (Path(root) / out / "proposal.json").read_bytes()
    approval = kit.put(root, out + "/approval.json", {"approved": True, "reviewer": "reviewer-y", "proposal_sha256": tx.sha(proposal_raw),
                                                      "rationale": "r", "checks": ["c"], "reviewed_at": base.REVIEWED})
    return tx.publish(root, projects.STORE, out + "/proposal.json", approval["path"], "reviewer-y")


def test_prepare_seals_outputs_evidence_and_proposal(tmp_path, monkeypatch):
    data, agents_receipt = build_world(tmp_path, monkeypatch)
    proposal = projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "proposer-x")
    out = tmp_path / "out/p1"
    assert sorted(p.name for p in out.iterdir()) == ["projects.json", "projects.ttl", "proposal.json"]
    assert json.loads((out / "proposal.json").read_bytes()) == proposal
    assert (proposal["proposer"], proposal["parent"]) == ("proposer-x", None)
    assert proposal["outputs"] == {"projects.json": tx.reference(tmp_path, out / "projects.json"),
                                   "projects.ttl": tx.reference(tmp_path, out / "projects.ttl")}
    assert [r["path"] for r in proposal["evidence"]] == [
        "evidence/agents/transactions/" + agents_receipt["transaction"] + "/agents.json", "evidence/e1.txt",
        "inputs/cohort.json", "inputs/model-review.json", "inputs/projects.json",
        "ontology/study-implementation-shapes.ttl", "ontology/study-implementation.ttl", "scripts/study_projects.py"]
    written = json.loads((out / "projects.json").read_bytes())
    assert written["studies"][0]["source_records"] == [base.agents_doc()["source_inventory"][0]]
    assert written["assignments"][0]["identity_snapshot"] == agents_receipt["transaction"]
    assert written["assignments"][0]["proposed_facts_sha256"] == plain_sha(
        [{k: v for k, v in written["studies"][0].items() if k != "reviewed_at"}])
    assert (out / "projects.ttl").read_bytes() == projects.graph_bytes(written)


def test_prepare_twice_is_idempotent_and_publishable(tmp_path, monkeypatch):
    build_world(tmp_path, monkeypatch)
    first = projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "proposer-x")
    assert projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "proposer-x") == first
    receipt = approve_and_publish(tmp_path)
    assert receipt["proposer"] == "proposer-x"
    assert sorted(receipt["outputs"]) == ["projects.json", "projects.ttl"]


def test_prepare_refuses_to_overwrite_a_different_sealed_output(tmp_path, monkeypatch):
    build_world(tmp_path, monkeypatch)
    projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "proposer-x")
    with pytest.raises(ValueError, match="Immutable transaction collision"):
        projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "someone-else")


def test_prepare_rejects_input_or_output_outside_root(tmp_path, monkeypatch):
    build_world(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        projects.prepare(tmp_path, "inputs/projects.json", "../out", "p")
    with pytest.raises(ValueError):
        projects.prepare(tmp_path, "../projects.json", "out/p1", "p")


def test_prepare_requires_current_agents_snapshot(tmp_path, monkeypatch):
    build_world(tmp_path, monkeypatch, mutate=lambda d: d.update(agents_transaction="0" * 64))
    with pytest.raises(ValueError, match="^Stale Agents snapshot$"):
        projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "p")


def test_prepare_requires_an_agents_snapshot_at_all(tmp_path, monkeypatch):
    build_world(tmp_path, monkeypatch)
    shutil.rmtree(tmp_path / projects.AGENTS)
    with pytest.raises(ValueError, match="^Stale Agents snapshot$"):
        projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "p")


def test_prepare_rejects_study_missing_from_frozen_inventory(tmp_path, monkeypatch):
    agents = base.agents_doc()
    agents["source_inventory"] = []
    build_world(tmp_path, monkeypatch, agents=agents)
    with pytest.raises(ValueError, match="^Study must belong to reviewed frozen source inventory$"):
        projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "p")


@pytest.mark.parametrize("review", [
    {"approved": False, "contract_sha256": "c" * 64, "reviewer": "model-reviewer"},
    {"approved": True, "contract_sha256": "d" * 64, "reviewer": "model-reviewer"},
    {"approved": True, "contract_sha256": "c" * 64, "reviewer": "proposer-x"},
    {"contract_sha256": "c" * 64, "reviewer": "model-reviewer"},
])
def test_prepare_needs_independent_exact_model_approval(tmp_path, monkeypatch, review):
    def swap(data):
        data["model_review"] = kit.put(tmp_path, "inputs/model-review.json", review)
    build_world(tmp_path, monkeypatch, mutate=swap)
    with pytest.raises(ValueError, match="^Independent exact model contract approval required$"):
        projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "proposer-x")


def test_prepare_rejects_changed_evidence_and_failed_shape_checks(tmp_path, monkeypatch):
    build_world(tmp_path, monkeypatch)
    (tmp_path / "evidence/e1.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Stale or changed evidence/output: evidence/e1.txt"):
        projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "p")
    (tmp_path / "evidence/e1.txt").write_bytes(b"captured e1\n")
    pyshacl = importlib.import_module("pyshacl")
    monkeypatch.setattr(pyshacl, "validate", lambda *a, **k: (False, None, "shape report text"))
    with pytest.raises(ValueError, match="^shape report text$"):
        projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "p")
    assert not (tmp_path / "out/p1/proposal.json").exists()


def test_prepare_revision_needs_the_prior_study_hash_and_records_parent(tmp_path, monkeypatch):
    build_world(tmp_path, monkeypatch)
    projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "proposer-x")
    first = approve_and_publish(tmp_path)
    old_study = json.loads((tmp_path / "out/p1/projects.json").read_bytes())["studies"][0]
    build_world(tmp_path, monkeypatch, name="projects2.json")
    with pytest.raises(ValueError, match="^Changed study requires prior reviewed payload hash$"):
        projects.prepare(tmp_path, "inputs/projects2.json", "out/p2", "proposer-x")
    revised = json.loads((tmp_path / "inputs/projects2.json").read_bytes())
    revised["studies"][0]["revision_of"] = tx.sha(tx.encoded(old_study))
    kit.put(tmp_path, "inputs/projects2.json", revised)
    proposal = projects.prepare(tmp_path, "inputs/projects2.json", "out/p2", "proposer-x")
    assert proposal["parent"] == first["transaction"]


def published_world(root, monkeypatch):
    build_world(root, monkeypatch)
    projects.prepare(root, "inputs/projects.json", "out/p1", "proposer-x")
    return approve_and_publish(root)


def test_active_is_none_until_both_heads_exist(tmp_path, monkeypatch):
    assert projects.active(tmp_path) is None
    build_world(tmp_path, monkeypatch)
    assert projects.active(tmp_path) is None
    projects.prepare(tmp_path, "inputs/projects.json", "out/p1", "proposer-x")
    approve_and_publish(tmp_path)
    shutil.rmtree(tmp_path / projects.AGENTS / "head.json", ignore_errors=True)
    (tmp_path / projects.AGENTS / "head.json").unlink()
    assert projects.active(tmp_path) is None


def test_active_returns_data_agents_and_both_receipts(tmp_path, monkeypatch):
    receipt = published_world(tmp_path, monkeypatch)
    data, agents, project_receipt, agent_receipt = projects.active(tmp_path)
    assert project_receipt == receipt == tx.read_head(tmp_path, projects.STORE)
    assert agent_receipt == tx.read_head(tmp_path, projects.AGENTS)
    assert agents == base.agents_doc()
    assert data == json.loads((tmp_path / "out/p1/projects.json").read_bytes())
    assert data["studies"][0]["title"] == "Example Study"


def test_active_rejects_json_and_rdf_that_disagree(tmp_path, monkeypatch):
    published_world(tmp_path, monkeypatch)
    monkeypatch.setattr(projects, "graph_bytes", lambda data: b"different\n")
    with pytest.raises(ValueError, match="^Reviewed JSON/RDF disagreement$"):
        projects.active(tmp_path)


def heads(root):
    return [(Path(root) / store / "head.json").read_bytes() for store in (projects.STORE, projects.AGENTS)]


def test_cached_returns_the_snapshot_and_remembers_it(tmp_path, monkeypatch):
    published_world(tmp_path, monkeypatch)
    project_head, agent_head = heads(tmp_path)
    calls = []
    real_active = projects.active
    monkeypatch.setattr(projects, "active", lambda root: calls.append(root) or real_active(root))
    first = projects.cached(str(tmp_path), project_head, agent_head)
    assert first[2]["transaction"] == json.loads(project_head)["transaction"]
    assert first[3]["transaction"] == json.loads(agent_head)["transaction"]
    assert projects.cached(str(tmp_path), project_head, agent_head) is first
    assert calls == [Path(tmp_path)]
    projects.cached(str(tmp_path), project_head + b" ", agent_head)
    assert len(calls) == 2


@pytest.mark.parametrize("which", [0, 1])
def test_cached_rejects_heads_that_moved_during_the_read(tmp_path, monkeypatch, which):
    published_world(tmp_path, monkeypatch)
    given = [json.loads(h) for h in heads(tmp_path)]
    given[which]["transaction"] = "f" * 64
    with pytest.raises(ValueError, match="^Snapshot changed during read; retry$"):
        projects.cached(str(tmp_path), *[json.dumps(h).encode() for h in given])


def test_cached_without_any_snapshot_is_none(tmp_path):
    assert projects.cached(str(tmp_path), b"{}", b"{}") is None


def card_inputs():
    data, agents = base.snapshot_doc(), base.agents_doc()
    data["studies"][0]["source_records"] = copy.deepcopy(agents["source_inventory"])
    return data, agents


def short(items):
    return [{k: e[k] for k in ("url", "locator", "quote")} for e in items]


def test_project_cards_pins_a_full_card():
    data, agents = card_inputs()
    cards, stale = projects.project_cards(data, agents, base.STATE, base.INTERVENTION)
    role = {"name": "Example Org", "organization_id": base.ORG, "identity_status": "verified", "role": "implementer",
            "scope": {"kind": "context", "id": base.CONTEXT}, "evidence": short([base.evidence()])}
    study = data["studies"][0]
    assert stale == []
    assert cards == [{
        "id": base.STUDY, "title": "Example Study", "source": "ctgov", "study_id": "NCT99999991", "aliases": [],
        "source_url": "https://example.invalid/ctgov/NCT99999991", "source_date": None, "reviewed_at": base.REVIEWED,
        "geography": [], "dates": [], "status": "completed", "provenance": "reviewed-study",
        "match_reasons": ["Stunting is the stated target"],
        "contexts": [{"id": base.CONTEXT, "components": study["contexts"][0]["interventions"]}],
        "implementers": [role], "other_roles": [], "gaps": [], "missing_role": None}]


@pytest.mark.parametrize("state,intervention", [
    (base.STATE + "Other", base.INTERVENTION), (base.STATE, base.INTERVENTION + "Other")])
def test_project_cards_need_both_state_and_intervention(state, intervention):
    data, agents = card_inputs()
    assert projects.project_cards(data, agents, state, intervention) == ([], [])


def change_study(change):
    data, agents = card_inputs()
    change(data["studies"][0], agents)
    return projects.project_cards(data, agents, base.STATE, base.INTERVENTION)


def test_project_cards_skip_inactive_contexts_comparators_and_revisions():
    assert change_study(lambda s, a: s["contexts"][0].update(status="withdrawn")) == ([], [])
    assert change_study(lambda s, a: s["contexts"][0]["interventions"][0].update(arm="comparator")) == ([], [])
    assert change_study(lambda s, a: s.update(revision_status="withdrawn")) == ([], [])
    cards, _ = change_study(lambda s, a: s.update(revision_status="active"))
    assert [c["id"] for c in cards] == [base.STUDY]


def test_project_cards_report_stale_source_records():
    cards, stale = change_study(lambda s, a: a["source_inventory"][0].update(record="rev-2"))
    assert (cards, stale) == ([], [base.STUDY])
    cards, stale = change_study(lambda s, a: s.pop("source_records"))
    assert [c["id"] for c in cards] == [base.STUDY] and stale == []


def test_project_cards_role_scoping_identity_and_missing_implementer():
    def reshape(study, agents):
        agents["organizations"][0]["roles"] = []
        study["roles"] = [
            {"occurrence": "o1", "name": "Reported Name", "role": "implementer", "scope": {"kind": "context", "id": base.CONTEXT}, "evidence": []},
            {"occurrence": "o2", "name": "Funder", "role": "funder", "scope": {"kind": "study", "id": base.STUDY}, "evidence": []},
            {"occurrence": "o3", "name": "Elsewhere", "role": "funder", "scope": {"kind": "context", "id": "other"}, "evidence": []},
            {"occurrence": "o4", "name": "Component", "role": "advisor", "scope": {"kind": "component", "id": base.COMPONENT}, "evidence": []}]
    (card,), _ = change_study(reshape)
    assert [(r["name"], r["identity_status"], r["organization_id"]) for r in card["other_roles"]] == [
        ("Reported Name", "unresolved", None), ("Funder", "unresolved", None), ("Component", "unresolved", None)]
    assert card["implementers"] == []
    assert card["missing_role"] == "Implementing organization not yet verified"


def test_project_cards_sort_by_title_then_identity_and_keep_optional_fields():
    data, agents = card_inputs()
    second = copy.deepcopy(data["studies"][0])
    second.update(id=base.UE + "studies/ctgov/NCT99999992", title="alpha", geography=["XM"], dates=[{"d": 1}], gaps=["g"],
                  source_date="2020", aliases=[{"source": "x"}])
    third = copy.deepcopy(second)
    third.update(id=base.UE + "studies/ctgov/NCT99999990")
    data["studies"] += [second, third]
    cards, _ = projects.project_cards(data, agents, base.STATE, base.INTERVENTION)
    assert [c["id"] for c in cards] == [third["id"], second["id"], base.STUDY]
    assert (cards[0]["geography"], cards[0]["dates"], cards[0]["gaps"], cards[0]["source_date"]) == (["XM"], [{"d": 1}], ["g"], "2020")


def run_main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["study_projects", *argv])
    projects.main()
    return capsys.readouterr().out


def test_main_prepare_passes_arguments_and_prints_json(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(projects, "prepare", lambda *args: seen.append(args) or {"ok": "é"})
    out = run_main(monkeypatch, capsys, "--root", "/r", "prepare", "--input", "i.json", "--output", "o", "--worker", "w")
    assert seen == [("/r", "i.json", "o", "w")]
    assert out == '{\n  "ok": "é"\n}\n'


def test_main_lookup_passes_state_intervention_and_root(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(projects, "lookup", lambda *args, **kw: seen.append((args, kw)) or {"status": "x"})
    out = run_main(monkeypatch, capsys, "--root", "/r", "lookup", "--state", "S", "--intervention", "I")
    assert seen == [(("S", "I"), {"root": "/r"})]
    assert out == '{\n  "status": "x"\n}\n'


def test_main_requires_a_known_command(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run_main(monkeypatch, capsys, "unknown")


def prepared(root, monkeypatch, approval=None):
    build_world(root, monkeypatch)
    projects.prepare(root, "inputs/projects.json", "out/p1", "proposer-x")
    proposal_raw = (Path(root) / "out/p1/proposal.json").read_bytes()
    kit.put(root, "out/p1/approval.json", {"approved": True, "reviewer": "reviewer-y", "proposal_sha256": tx.sha(proposal_raw),
                                           "rationale": "r", "checks": ["c"], "reviewed_at": base.REVIEWED, **(approval or {})})
    return ["--root", str(root), "publish", "--proposal", "out/p1/proposal.json", "--approval", "out/p1/approval.json",
            "--worker", "reviewer-y"]


def test_main_publish_activates_snapshot_and_retry_skips_revalidation(tmp_path, monkeypatch, capsys):
    argv = prepared(tmp_path, monkeypatch)
    out = run_main(monkeypatch, capsys, *argv)
    receipt = tx.read_head(tmp_path, projects.STORE)
    assert json.loads(out) == receipt
    assert out == json.dumps(receipt, indent=2, ensure_ascii=False) + "\n"
    monkeypatch.setattr(projects, "validate", lambda *a: pytest.fail("validated an exact retry"))
    assert run_main(monkeypatch, capsys, *argv) == out


def test_main_publish_requires_a_dated_approval(tmp_path, monkeypatch, capsys):
    argv = prepared(tmp_path, monkeypatch, approval={"reviewed_at": ""})
    with pytest.raises(ValueError, match="^Review date required$"):
        run_main(monkeypatch, capsys, *argv)
    assert tx.read_head(tmp_path, projects.STORE) is None


def test_main_publish_detects_agents_changed_after_preparation(tmp_path, monkeypatch, capsys):
    argv = prepared(tmp_path, monkeypatch)
    agents = tx.read_head(tmp_path, projects.AGENTS)
    kit.publish_store(tmp_path, projects.AGENTS, {"agents.json": tx.encoded(base.agents_doc())}, proposer="agents-a",
                      reviewer="agents-b", parent=agents["transaction"], tag="agents2")
    with pytest.raises(ValueError, match="^Agents changed after preparation; rebase and review$"):
        run_main(monkeypatch, capsys, *argv)


def test_main_publish_detects_rdf_and_json_disagreement(tmp_path, monkeypatch, capsys):
    argv = prepared(tmp_path, monkeypatch)
    proposal = json.loads((tmp_path / "out/p1/proposal.json").read_bytes())
    (tmp_path / "out/p1/projects.ttl").write_bytes(b"<https://example.invalid/a> <https://example.invalid/b> <https://example.invalid/c> .\n")
    proposal["outputs"]["projects.ttl"] = tx.reference(tmp_path, tmp_path / "out/p1/projects.ttl")
    kit.put(tmp_path, "out/p1/proposal.json", proposal)
    kit.put(tmp_path, "out/p1/approval.json", {"approved": True, "reviewer": "reviewer-y", "reviewed_at": base.REVIEWED,
                                               "proposal_sha256": tx.sha((tmp_path / "out/p1/proposal.json").read_bytes()),
                                               "rationale": "r", "checks": ["c"]})
    with pytest.raises(ValueError, match="^RDF and JSON snapshots disagree$"):
        run_main(monkeypatch, capsys, *argv)


def test_main_publish_detects_agents_changed_during_publication(tmp_path, monkeypatch, capsys):
    argv = prepared(tmp_path, monkeypatch)
    calls = iter([None])
    real = tx.read_head

    def moving(root, store):
        head = real(root, store)
        if store == projects.AGENTS and next(calls, "later") == "later":
            head = {**head, "transaction": "moved"}
        return head
    monkeypatch.setattr(projects.tx, "read_head", moving)
    with pytest.raises(ValueError, match="^Agents changed during publication$"):
        run_main(monkeypatch, capsys, *argv)
