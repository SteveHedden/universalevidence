"""Direct tests for organization_followups publications, cards, hand-off, execute, reopen and main."""
import copy
import importlib
import json
import sys
import types
from pathlib import Path

import pytest

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
ok = importlib.import_module("round2_projects_orgkit")
lifecycle, tx = ok.lifecycle, ok.tx
NOW = "2026-02-02T00:00:00Z"


@pytest.fixture(autouse=True)
def calm_environment(monkeypatch):
    monkeypatch.delenv("TEACHER_ROOT", raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))


def publish_default(tmp_path, **kwargs):
    return ok.publish_record(tmp_path, ok.review(tmp_path), **kwargs)


def test_publications_without_a_commit_log_is_empty(tmp_path):
    assert lifecycle.publications(tmp_path) == []
    assert lifecycle.publications(str(tmp_path)) == []


def test_publications_returns_committed_independently_executed_records(tmp_path):
    record, _, _ = publish_default(tmp_path)
    assert lifecycle.publications(tmp_path) == [record]


def test_publications_ignore_blank_log_lines_and_sort_by_path(tmp_path):
    first = ok.publish_record(tmp_path, ok.review(tmp_path, slice_id="s-a", study_id="XM-EXAMPLE-0002"))[0]
    second = ok.publish_record(tmp_path, ok.review(tmp_path, slice_id="s-b", study_id="XM-EXAMPLE-0003"))[0]
    log = tmp_path / "data/taxonomy-expansion/hygiene-commits.jsonl"
    log.write_text("\n   \n" + log.read_text())
    expected = sorted([first, second], key=lambda r: lifecycle.target(r["slice_id"]))
    assert lifecycle.publications(tmp_path) == expected


def test_publications_skip_records_without_a_journal(tmp_path):
    _, _, journal = publish_default(tmp_path)
    journal.unlink()
    assert lifecycle.publications(tmp_path) == []


def test_publications_skip_duplicated_receipts(tmp_path):
    _, _, _ = publish_default(tmp_path)
    log = tmp_path / "data/taxonomy-expansion/hygiene-commits.jsonl"
    log.write_text(log.read_text() * 2)
    assert lifecycle.publications(tmp_path) == []


def test_publications_skip_when_the_journal_receipt_differs(tmp_path):
    _, _, journal = publish_default(tmp_path)
    data = json.loads(journal.read_text())
    data["receipt"]["commit"] = "c2"
    journal.write_text(json.dumps(data))
    assert lifecycle.publications(tmp_path) == []


def test_publications_skip_when_the_output_hash_differs(tmp_path):
    _, _, journal = publish_default(tmp_path)
    data = json.loads(journal.read_text())
    data["output_sha256"] = "0" * 64
    journal.write_text(json.dumps(data))
    assert lifecycle.publications(tmp_path) == []


def test_publications_skip_uncommitted_journals(tmp_path):
    publish_default(tmp_path, status="prepared")
    assert lifecycle.publications(tmp_path) == []


def test_publications_skip_when_executor_is_the_reviewer(tmp_path):
    publish_default(tmp_path, agent="hygiene-a")
    assert lifecycle.publications(tmp_path) == []


def test_publications_skip_when_the_journal_targets_another_file(tmp_path):
    _, _, journal = publish_default(tmp_path)
    data = json.loads(journal.read_text())
    data["target"] = "evidence/organization-followups/other.json"
    journal.write_text(json.dumps(data))
    assert lifecycle.publications(tmp_path) == []


def test_publications_reject_rdf_that_no_longer_matches_the_review(tmp_path):
    _, path, journal = publish_default(tmp_path)
    record = json.loads(path.read_text())
    record["rdf"] = ""
    path.write_bytes(tx.encoded(record))
    data = json.loads(journal.read_text())
    data["output_sha256"] = tx.sha(path.read_bytes())
    journal.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="^RDF/JSON publication mismatch$"):
        lifecycle.publications(tmp_path)


def test_publications_reject_changed_sealed_evidence(tmp_path):
    publish_default(tmp_path)
    (tmp_path / "evidence/e1.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="^Stale or changed evidence/output: evidence/e1.txt$"):
        lifecycle.publications(tmp_path)


def test_cards_pin_a_complete_card(tmp_path):
    record, _, _ = publish_default(tmp_path)
    review = record["review"]
    role = review["project"]["roles"][0]
    organization = review["organizations"][0]
    assert lifecycle.cards(tmp_path, ok.STATE, ok.INTERVENTION) == [{
        "id": ok.PROJECT, "title": "Example Project", "source": "iati", "study_id": ok.STUDY_ID,
        "source_url": "https://example.invalid/iati/" + ok.STUDY_ID, "reviewed_at": "2026-01-01T00:00:00Z",
        "geography": ["XM"], "dates": [], "status": "historical", "aliases": [],
        "provenance": "reviewed-organization-followup", "relevance_bases": ["explicit-stunting-objective"],
        "match_reasons": ["States the target"],
        "contexts": [{"id": ok.PROJECT, "components": review["project"]["relevance"][0]["interventions"]}],
        "implementers": [{"name": "Example Org", "organization_id": ok.ORG, "organization_types": organization["types"],
                          "identity_status": "verified", "role": "implementer",
                          "scope": {"kind": "context", "id": ok.PROJECT}, "evidence": role["evidence"]}],
        "other_roles": [], "gaps": ["budget"], "missing_role": None}]


def test_cards_skip_other_states_interventions_and_projectless_records(tmp_path):
    publish_default(tmp_path)
    ok.publish_record(tmp_path, ok.review(tmp_path, "no-change", study_id="XM-EXAMPLE-0002", slice_id="s2"))
    assert lifecycle.cards(tmp_path, ok.UE + "vocab/states/Other", ok.INTERVENTION) == []
    assert lifecycle.cards(tmp_path, ok.STATE, ok.INTERVENTION + "Other") == []


def test_cards_hide_broader_nutrition_unless_requested(tmp_path):
    value = ok.review(tmp_path)
    value["project"]["relevance"][0]["basis"] = "broader-nutrition"
    ok.publish_record(tmp_path, value)
    assert lifecycle.cards(tmp_path, ok.STATE, ok.INTERVENTION) == []
    (card,) = lifecycle.cards(tmp_path, ok.STATE, ok.INTERVENTION, include_broader=True)
    assert card["relevance_bases"] == ["broader-nutrition"]


def test_cards_ignore_comparator_arms(tmp_path):
    value = ok.review(tmp_path)
    value["project"]["relevance"][0]["interventions"][0]["arm"] = "comparator"
    ok.publish_record(tmp_path, value)
    assert lifecycle.cards(tmp_path, ok.STATE, ok.INTERVENTION) == []


def test_cards_split_roles_by_scope_and_flag_missing_implementers(tmp_path):
    value = ok.review(tmp_path)
    roles = value["project"]["roles"]
    roles[0].update(role=ok.ROLE + "Funder")
    roles.append({**copy.deepcopy(roles[0]), "scope": "intervention", "intervention": ok.INTERVENTION})
    roles.append({**copy.deepcopy(roles[0]), "scope": "intervention", "intervention": ok.INTERVENTION + "Other"})
    ok.publish_record(tmp_path, value)
    (card,) = lifecycle.cards(tmp_path, ok.STATE, ok.INTERVENTION)
    assert [(r["role"], r["scope"]["kind"]) for r in card["other_roles"]] == [("Funder", "context"), ("Funder", "component")]
    assert card["implementers"] == []
    assert card["missing_role"] == "Implementing organization not yet verified"


def test_merge_cards_adds_new_projects_and_leaves_input_untouched(tmp_path):
    publish_default(tmp_path)
    existing = [{"source": "ctgov", "study_id": "NCT99999991", "implementers": [], "other_roles": []}]
    before = copy.deepcopy(existing)
    merged = ok.lifecycle.merge_cards(tmp_path, existing, ok.STATE, ok.INTERVENTION)
    assert existing == before
    assert [p["study_id"] for p in merged] == ["NCT99999991", ok.STUDY_ID]
    assert merged[1]["implementers"][0]["organization_types"] == [{"uri": ok.TYPE + "Ngo", "evidence": merged[1]["implementers"][0]["organization_types"][0]["evidence"]}]


def test_merge_cards_extends_matching_projects_without_duplicates(tmp_path):
    publish_default(tmp_path)
    (card,) = lifecycle.cards(tmp_path, ok.STATE, ok.INTERVENTION)
    existing = {"source": "iati", "study_id": ok.STUDY_ID, "implementers": [], "other_roles": [], "contexts": [],
                "match_reasons": ["Earlier reason"], "relevance_bases": ["broader-nutrition"], "missing_role": "gap"}
    merged = lifecycle.merge_cards(tmp_path, [existing], ok.STATE, ok.INTERVENTION)
    again = lifecycle.merge_cards(tmp_path, merged, ok.STATE, ok.INTERVENTION)
    assert again == merged
    (project,) = merged
    assert project["match_reasons"] == ["Earlier reason", "States the target"]
    assert project["relevance_bases"] == ["broader-nutrition", "explicit-stunting-objective"]
    assert project["contexts"] == card["contexts"]
    assert project["gaps"] == ["budget"]
    assert project["implementers"] == card["implementers"]
    assert project["missing_role"] is None


def test_merge_cards_keeps_missing_role_when_no_implementer_arrives(tmp_path):
    value = ok.review(tmp_path)
    value["project"]["roles"][0].update(role=ok.ROLE + "Funder")
    ok.publish_record(tmp_path, value)
    existing = {"source": "iati", "study_id": ok.STUDY_ID, "implementers": [], "other_roles": [], "missing_role": "gap"}
    (project,) = lifecycle.merge_cards(tmp_path, [existing], ok.STATE, ok.INTERVENTION)
    assert project["missing_role"] == "gap"
    assert [r["role"] for r in project["other_roles"]] == ["Funder"]


def test_merge_cards_refreshes_organization_types_on_existing_roles(tmp_path):
    publish_default(tmp_path)
    old_role = {"organization_id": ok.ORG, "name": "Example Org", "role": "implementer"}
    stranger = {"organization_id": ok.UE + "agents/other", "name": "Other", "role": "funder", "organization_types": ["keep"]}
    existing = {"source": "ctgov", "study_id": "NCT99999991", "implementers": [old_role], "other_roles": [stranger]}
    merged = lifecycle.merge_cards(tmp_path, [existing], ok.STATE, ok.INTERVENTION)
    assert merged[0]["implementers"][0]["organization_types"][0]["uri"] == ok.TYPE + "Ngo"
    assert merged[0]["other_roles"][0]["organization_types"] == ["keep"]


def test_merge_cards_without_publications_is_a_copy(tmp_path):
    existing = [{"source": "a", "study_id": "b", "implementers": [], "other_roles": []}]
    merged = lifecycle.merge_cards(tmp_path, existing, ok.STATE, ok.INTERVENTION)
    assert merged == existing and merged is not existing and merged[0] is not existing[0]


def fake_teacher(monkeypatch, data, lock, calls):
    coordinator = types.SimpleNamespace(
        _load_queue_locked=lambda queue: calls.append(("load", queue)) or (data, lock),
        _now=lambda: NOW,
        _save_queue=lambda d, lk, operation, details: calls.append(("save", operation, details)))
    workflow = types.SimpleNamespace(
        digest=lambda payload: tx.sha(tx.encoded(payload))[:12],
        transition=lambda root, item, agent, kind, packet, now: calls.append(("transition", agent, kind, packet, now)))

    def run(*args):
        calls.append(("execute", *args, lifecycle._executing))
        return {"done": True}
    adapter = types.SimpleNamespace(validate=lambda root, item, payload: calls.append(("validate", payload)), execute=run)
    package = types.ModuleType("teacher")
    package.coordinator, package.result_workflow, package.staged_adapter = coordinator, workflow, adapter
    monkeypatch.setitem(sys.modules, "teacher", package)
    return coordinator, workflow, adapter


class Lock:
    closed = False

    def close(self):
        self.closed = True


def test_teacher_returns_the_three_modules(monkeypatch):
    parts = fake_teacher(monkeypatch, {}, Lock(), [])
    assert lifecycle._teacher() == parts


def test_teacher_root_is_put_first_on_the_import_path(monkeypatch, tmp_path):
    fake_teacher(monkeypatch, {}, Lock(), [])
    monkeypatch.setenv("TEACHER_ROOT", str(tmp_path))
    lifecycle._teacher()
    assert sys.path[0] == str(tmp_path)


def hand_world(tmp_path):
    cfg, item = ok.world(tmp_path)
    cfg_ref = ok.kit.put(tmp_path, "config/config.json", cfg)
    queue = tmp_path / "queue.json"
    queue.write_text("{}")
    item.update(status="claimed", claimed_by="hygiene-a", result_workflow={"stage": "hygiene"})
    review_ref = ok.write_review(tmp_path, ok.review(tmp_path))
    data = {"project_root": str(tmp_path), "slices": [item]}
    return cfg, cfg_ref, queue, data, review_ref


def run_handoff(tmp_path, monkeypatch, agent="hygiene-a"):
    cfg, cfg_ref, queue, data, review_ref = hand_world(tmp_path)
    lock, calls = Lock(), []
    fake_teacher(monkeypatch, data, lock, calls)
    result = lifecycle.handoff(queue, tmp_path / "config/config.json", tmp_path / "reviews/r1.json", agent, "operations")
    return result, (lock, calls), cfg_ref, review_ref


def test_handoff_writes_the_operation_and_transitions_the_slice(tmp_path, monkeypatch):
    result, (lock, calls), cfg_ref, review_ref = run_handoff(tmp_path, monkeypatch)
    ops = list((tmp_path / "operations").glob("operation-*.json"))
    assert len(ops) == 1
    payload = json.loads(ops[0].read_bytes())
    assert result == {"slice": "slice-1", "operation": str(ops[0]), "stage": "execute"}
    assert ops[0].name == "operation-" + tx.sha(tx.encoded(payload))[:12] + ".json"
    assert payload["slice_id"] == "slice-1" and payload["config"] == cfg_ref
    assert payload["review"] == review_ref and payload["reviewer"] == "hygiene-a"
    assert payload["expected_outputs"] == [lifecycle.target("slice-1")]
    assert payload["evidence"][0] == review_ref
    assert [c[0] for c in calls] == ["load", "validate", "transition", "save"]
    assert lock.closed is True


def test_handoff_packet_and_queue_save(tmp_path, monkeypatch):
    result, (_, calls), cfg_ref, _ = run_handoff(tmp_path, monkeypatch)
    op_ref = tx.reference(tmp_path, result["operation"])
    payload = calls[1][1]
    packet = calls[2][3]
    assert calls[2][:3] == ("transition", "hygiene-a", "handoff") and calls[2][4] == NOW
    assert packet == {"slice_id": "slice-1", "author": "hygiene-a", "summary": "Checked the capture",
                      "evidence": [op_ref, cfg_ref, ok.world(tmp_path)[0]["adapter"], *payload["evidence"]],
                      "operations": [{"kind": "adapter-submission", "payload": op_ref}],
                      "expected_outputs": [lifecycle.target("slice-1")]}
    assert calls[3] == ("save", "organization-followup-handoff", {"slice": "slice-1", "agent": "hygiene-a"})


@pytest.mark.parametrize("edit,message", [
    (lambda s, c: c.update(queue="elsewhere.json"), "Queue mismatch"),
    (lambda s, c: s.update(status="pending"), "Owned Hygiene claim required"),
    (lambda s, c: s.update(claimed_by="another"), "Owned Hygiene claim required"),
    (lambda s, c: s.update(result_workflow={"stage": "execute"}), "Owned Hygiene claim required"),
])
def test_handoff_rejects_unowned_or_mismatched_work_and_closes_the_lock(tmp_path, monkeypatch, edit, message):
    cfg, cfg_ref, queue, data, _ = hand_world(tmp_path)
    edit(data["slices"][0], cfg)
    if "queue" in cfg:
        ok.kit.put(tmp_path, "config/config.json", cfg)
    lock, calls = Lock(), []
    fake_teacher(monkeypatch, data, lock, calls)
    with pytest.raises(ValueError, match="^" + message + "$"):
        lifecycle.handoff(queue, tmp_path / "config/config.json", tmp_path / "reviews/r1.json", "hygiene-a", "operations")
    assert lock.closed is True
    assert [c[0] for c in calls] == ["load"]
    assert not (tmp_path / "operations").exists()


def test_handoff_requires_the_review_author_to_be_the_claiming_agent(tmp_path, monkeypatch):
    cfg, cfg_ref, queue, data, _ = hand_world(tmp_path)
    data["slices"][0]["claimed_by"] = "hygiene-b"
    lock = Lock()
    fake_teacher(monkeypatch, data, lock, [])
    with pytest.raises(ValueError, match="^Review author must be actual Hygiene worker$"):
        lifecycle.handoff(queue, tmp_path / "config/config.json", tmp_path / "reviews/r1.json", "hygiene-b", "operations")
    assert lock.closed is True


def test_handoff_on_an_unknown_slice_raises_stop_iteration_and_closes_the_lock(tmp_path, monkeypatch):
    cfg, cfg_ref, queue, data, _ = hand_world(tmp_path)
    data["slices"][0]["id"] = "other"
    lock = Lock()
    fake_teacher(monkeypatch, data, lock, [])
    with pytest.raises(StopIteration):
        lifecycle.handoff(queue, tmp_path / "config/config.json", tmp_path / "reviews/r1.json", "hygiene-a", "operations")
    assert lock.closed is True


def test_execute_holds_the_publication_lock_and_forwards_arguments(tmp_path, monkeypatch):
    queue = tmp_path / "queue.json"
    queue.write_text(json.dumps({"project_root": str(tmp_path)}))
    calls = []
    fake_teacher(monkeypatch, {}, Lock(), calls)
    assert lifecycle.execute(str(queue), "slice-1", "executor", str(tmp_path / "p.json")) == {"done": True}
    assert calls == [("execute", queue, "slice-1", "executor", tmp_path / "p.json", False, True)]
    assert lifecycle._executing is False
    assert (tmp_path / lifecycle.STORE / ".publish.lock").exists()
    lifecycle.execute(str(queue), "slice-1", "executor", str(tmp_path / "p.json"), True)
    assert calls[1][-2:] == (True, True)


def test_execute_resets_the_guard_when_the_adapter_fails(tmp_path, monkeypatch):
    queue = tmp_path / "queue.json"
    queue.write_text(json.dumps({"project_root": str(tmp_path)}))
    fake_teacher(monkeypatch, {}, Lock(), [])

    def boom(*args):
        raise RuntimeError("adapter failed")
    sys.modules["teacher"].staged_adapter.execute = boom
    with pytest.raises(RuntimeError, match="^adapter failed$"):
        lifecycle.execute(queue, "s", "a", tmp_path / "p.json")
    assert lifecycle._executing is False


def reopen_world(tmp_path, worker="engineer-b"):
    ok.world(tmp_path)
    evidence = ok.kit.put(tmp_path, "approvals/evidence.txt", b"engineering notes\n")
    approval = {"approved": True, "reviewer": "engineer-a", "evidence": [evidence]}
    ok.kit.put(tmp_path, "approvals/approval.json", approval)
    item = ok.item()
    item.update(status="blocked", claimed_by="hygiene-a", claimed_at="t0", claimed_capabilities=["x"],
                result_workflow={"stage": "hygiene"}, blocker={"review_kind": "engineering", "why": "tooling"})
    return {"project_root": str(tmp_path), "slices": [item]}, tmp_path / "approvals/approval.json"


def run_reopen(tmp_path, monkeypatch, data, approval, worker="engineer-b", ids=("slice-1",)):
    lock, calls = Lock(), []
    fake_teacher(monkeypatch, data, lock, calls)
    queue = tmp_path / "queue.json"
    try:
        return lifecycle.reopen(queue, list(ids), approval, worker)
    finally:
        calls.append(lock.closed)
        run_reopen.calls = calls


def test_reopen_returns_blocked_work_to_hygiene_and_keeps_the_history(tmp_path, monkeypatch):
    data, approval = reopen_world(tmp_path)
    assert run_reopen(tmp_path, monkeypatch, data, approval) == {"reopened": 1, "stage": "hygiene"}
    (item,) = data["slices"]
    proof = tx.reference(tmp_path, approval)
    assert item["status"] == "pending" and "blocker" not in item
    assert [k for k in ("claimed_by", "claimed_at", "claimed_capabilities") if k in item] == []
    assert item["blocker_history"] == [{
        "review_kind": "engineering", "why": "tooling", "resumed_at": NOW, "resumed_by": "engineer-b",
        "previous_owner": "hygiene-a", "engineering_review": proof,
        "resolution": "Independently reviewed supplemental publication route available. Outstanding research remains Hygiene work."}]
    assert run_reopen.calls == [("load", tmp_path / "queue.json"),
                                ("save", "organization-followup-engineering-reopen",
                                 {"slices": ["slice-1"], "agent": "engineer-b", "engineering_review": proof}), True]


@pytest.mark.parametrize("edit", [
    lambda a: a.update(approved=False),
    lambda a: a.pop("approved"),
    lambda a: a.update(reviewer=""),
    lambda a: a.update(reviewer="engineer-b"),
])
def test_reopen_needs_independent_engineering_approval(tmp_path, monkeypatch, edit):
    data, approval = reopen_world(tmp_path)
    value = json.loads(approval.read_text())
    edit(value)
    approval.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="^Independent engineering review required$"):
        run_reopen(tmp_path, monkeypatch, data, approval)
    assert run_reopen.calls == [("load", tmp_path / "queue.json"), True]
    assert data["slices"][0]["status"] == "blocked"


def test_reopen_rejects_changed_approval_evidence(tmp_path, monkeypatch):
    data, approval = reopen_world(tmp_path)
    (tmp_path / "approvals/evidence.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="^Stale or changed evidence/output: approvals/evidence.txt$"):
        run_reopen(tmp_path, monkeypatch, data, approval)


@pytest.mark.parametrize("edit", [
    lambda s: s["findings"][0].update(check="other"),
    lambda s: s.update(status="pending"),
    lambda s: s.update(result_workflow={"stage": "execute"}),
    lambda s: s.pop("result_workflow"),
    lambda s: s.update(commit_receipt={"r": 1}),
    lambda s: s.update(commit_intent={"i": 1}),
    lambda s: s["blocker"].update(review_kind="research"),
    lambda s: s.pop("blocker"),
])
def test_reopen_refuses_anything_but_uncommitted_engineering_blocked_hygiene(tmp_path, monkeypatch, edit):
    data, approval = reopen_world(tmp_path)
    edit(data["slices"][0])
    expected = copy.deepcopy(data["slices"][0])
    with pytest.raises(ValueError, match="^Only uncommitted engineering-blocked follow-up Hygiene can reopen$"):
        run_reopen(tmp_path, monkeypatch, data, approval)
    assert data["slices"][0] == expected and run_reopen.calls[-1] is True


def test_reopen_is_all_or_nothing_across_several_slices(tmp_path, monkeypatch):
    data, approval = reopen_world(tmp_path)
    second = copy.deepcopy(data["slices"][0])
    second.update(id="slice-2", status="pending")
    data["slices"].append(second)
    with pytest.raises(ValueError, match="^Only uncommitted engineering-blocked follow-up Hygiene can reopen$"):
        run_reopen(tmp_path, monkeypatch, data, approval, ids=("slice-1", "slice-2"))
    assert data["slices"][0]["status"] == "blocked" and "blocker_history" not in data["slices"][0]


def run_main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["organization_followups", *argv])
    lifecycle.main()
    return capsys.readouterr().out


def test_main_prepare_runs_the_handoff(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(lifecycle, "handoff", lambda *a: seen.append(a) or {"stage": "execute"})
    out = run_main(monkeypatch, capsys, "prepare", "--queue", "q.json", "--config", "c.json", "--review", "r.json",
                   "--agent", "hygiene-a", "--output", "ops")
    assert seen == [(Path("q.json"), Path("c.json"), Path("r.json"), "hygiene-a", Path("ops"))]
    assert out == '{\n  "stage": "execute"\n}\n'


@pytest.mark.parametrize("flags,dry", [([], False), (["--dry-run"], True)])
def test_main_execute_runs_the_adapter_through_the_importable_module(monkeypatch, capsys, flags, dry):
    seen = []
    monkeypatch.setattr(lifecycle, "execute", lambda *a: seen.append(a) or {"ok": 1})
    out = run_main(monkeypatch, capsys, "execute", "--queue", "q.json", "--slice", "s1", "--agent", "a",
                   "--payload", "p.json", *flags)
    assert seen == [(Path("q.json"), "s1", "a", Path("p.json"), dry)]
    assert out == '{\n  "ok": 1\n}\n'


def test_main_export_writes_every_active_publication(tmp_path, monkeypatch, capsys):
    record, _, _ = publish_default(tmp_path)
    out_dir = tmp_path / "export" / "nested"
    out = run_main(monkeypatch, capsys, "export", "--root", str(tmp_path), "--output", str(out_dir))
    assert json.loads(out) == {"publications": 1}
    assert (out_dir / "organizations.json").read_bytes() == tx.encoded([record])
    assert (out_dir / "agents-followups.ttl").read_text() == record["rdf"]


def test_main_export_without_publications_writes_empty_files(tmp_path, monkeypatch, capsys):
    out = run_main(monkeypatch, capsys, "export", "--root", str(tmp_path), "--output", str(tmp_path / "x"))
    assert json.loads(out) == {"publications": 0}
    assert (tmp_path / "x/organizations.json").read_bytes() == tx.encoded([])
    assert (tmp_path / "x/agents-followups.ttl").read_bytes() == b""


def test_main_requires_a_command(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run_main(monkeypatch, capsys)
