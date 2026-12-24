"""Direct tests for scripts/reviewed_snapshot.py (hashing, paths, atomic writes, locking, heads, publication)."""
import fcntl
import importlib
import json

import pytest

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
tx = importlib.import_module("reviewed_snapshot")
kit = importlib.import_module("round2_projects_kit")

ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_sha_is_hex_sha256():
    assert tx.sha(b"abc") == ABC


def test_encoded_is_sorted_indented_utf8_with_newline():
    assert tx.encoded({"b": 1, "a": "é"}) == '{\n  "a": "é",\n  "b": 1\n}\n'.encode()


def test_inside_resolves_relative_and_rejects_escape(tmp_path):
    assert tx.inside(tmp_path, "a/../b.txt") == tmp_path.resolve() / "b.txt"
    with pytest.raises(ValueError):
        tx.inside(tmp_path, "../outside.txt")
    with pytest.raises(ValueError):
        tx.inside(tmp_path, "/elsewhere/file.txt")


def test_reference_has_relative_path_and_hash(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.txt").write_bytes(b"abc")
    assert tx.reference(tmp_path, "d/f.txt") == {"path": "d/f.txt", "sha256": ABC}
    assert tx.reference(tmp_path, tmp_path / "d" / "f.txt") == {"path": "d/f.txt", "sha256": ABC}
    with pytest.raises(ValueError):
        tx.reference(tmp_path, "../x")


def test_checked_returns_bytes_or_reports_stale(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"abc")
    assert tx.checked(tmp_path, {"path": "f.txt", "sha256": ABC}) == b"abc"
    with pytest.raises(ValueError) as caught:
        tx.checked(tmp_path, {"path": "f.txt", "sha256": "0" * 64})
    assert str(caught.value) == "Stale or changed evidence/output: f.txt"


def test_atomic_creates_parents_and_replaces(tmp_path):
    target = tmp_path / "x" / "y" / "f.bin"
    tx.atomic(target, b"one")
    tx.atomic(target, b"two")
    assert target.read_bytes() == b"two"
    assert sorted(p.name for p in target.parent.iterdir()) == ["f.bin"]


def test_atomic_failure_keeps_original_and_cleans_temp(tmp_path, monkeypatch):
    target = tmp_path / "f.bin"
    tx.atomic(target, b"old")

    def boom(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(tx.os, "replace", boom)
    with pytest.raises(OSError, match="replace failed"):
        tx.atomic(target, b"new")
    assert target.read_bytes() == b"old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.bin"]


def try_flock(path):
    with path.open("a") as other:
        try:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(other, fcntl.LOCK_UN)
        return True


def test_locked_excludes_others_and_releases_after_error(tmp_path):
    store = tmp_path / "s" / "store"
    lock_file = store / ".publish.lock"
    with tx.locked(store):
        assert lock_file.exists()
        assert try_flock(lock_file) is False
    assert try_flock(lock_file) is True
    with pytest.raises(RuntimeError):
        with tx.locked(store):
            raise RuntimeError("inside")
    assert try_flock(lock_file) is True


def test_immutable_writes_once_and_rejects_different_bytes(tmp_path, monkeypatch):
    path = tmp_path / "t" / "out.json"
    tx.immutable(path, b"one")
    calls = []
    monkeypatch.setattr(tx, "atomic", lambda *args: calls.append(args))
    tx.immutable(path, b"one")
    assert calls == []
    with pytest.raises(ValueError) as caught:
        tx.immutable(path, b"two")
    assert str(caught.value) == "Immutable transaction collision: " + str(path)
    assert path.read_bytes() == b"one"


@pytest.fixture
def published(tmp_path):
    receipt = kit.publish_store(tmp_path, "evidence/demo", {"data.json": b'{"k": 1}\n'})
    return tmp_path, receipt


def test_read_head_absent_store_is_none(tmp_path):
    assert tx.read_head(tmp_path, "evidence/none") is None


def test_publish_result_matches_read_head_and_layout(published):
    root, receipt = published
    assert tx.read_head(root, "evidence/demo") == receipt
    assert receipt["parent"] is None
    assert (receipt["proposer"], receipt["reviewer"]) == ("worker-a", "worker-b")
    assert sorted(receipt["outputs"]) == ["data.json"]
    txdir = root / "evidence/demo/transactions" / receipt["transaction"]
    assert sorted(p.name for p in txdir.iterdir()) == ["approval.json", "data.json", "proposal.json", "receipt.json"]
    assert [row["original"]["path"] for row in receipt["evidence"]] == ["stage/1/evidence/demo/evidence.txt"]
    archive = root / "evidence/demo/evidence" / receipt["evidence"][0]["original"]["sha256"]
    assert archive.read_bytes() == b"example evidence\n"


def test_exact_retry_returns_the_active_head(published):
    root, receipt = published
    again = tx.publish(root, "evidence/demo", "stage/1/evidence/demo/proposal.json",
                       "stage/1/evidence/demo/approval.json", "worker-b")
    assert again == receipt


def test_child_transaction_must_name_current_parent(published):
    root, receipt = published
    child = kit.publish_store(root, "evidence/demo", {"data.json": b"2\n"}, parent=receipt["transaction"], tag="2")
    assert child["parent"] == receipt["transaction"]
    assert tx.read_head(root, "evidence/demo")["transaction"] == child["transaction"]
    with pytest.raises(ValueError, match="Stale head; propose/review against current snapshot"):
        kit.publish_store(root, "evidence/demo", {"data.json": b"3\n"}, parent=receipt["transaction"], tag="3")
    with pytest.raises(ValueError, match="Stale head"):
        kit.publish_store(root, "evidence/demo", {"data.json": b"4\n"}, parent=None, tag="4")


def test_approval_evidence_is_archived(tmp_path):
    extra = kit.put(tmp_path, "stage/review-note.txt", b"reviewer note\n")
    receipt = kit.publish_store(tmp_path, "evidence/demo", {"a.txt": b"a"}, extra_evidence=[extra])
    originals = sorted(row["original"]["path"] for row in receipt["evidence"])
    assert originals == ["stage/1/evidence/demo/evidence.txt", "stage/review-note.txt"]


@pytest.mark.parametrize("stage,files", [
    ("prepared", ["approval.json", "proposal.json"]),
    ("outputs", ["approval.json", "data.json", "proposal.json"]),
])
def test_interruption_before_head_leaves_no_head_and_resumes(tmp_path, stage, files):
    with pytest.raises(RuntimeError, match="Simulated interruption after"):
        kit.publish_store(tmp_path, "evidence/demo", {"data.json": b"d"}, fail_after=stage)
    base = tmp_path / "evidence/demo"
    assert not (base / "head.json").exists()
    (txdir,) = (base / "transactions").iterdir()
    assert sorted(p.name for p in txdir.iterdir()) == files
    receipt = kit.publish_store(tmp_path, "evidence/demo", {"data.json": b"d"})
    assert tx.read_head(tmp_path, "evidence/demo") == receipt


def test_interruption_after_head_is_already_active(tmp_path):
    with pytest.raises(RuntimeError, match="Simulated interruption after head"):
        kit.publish_store(tmp_path, "evidence/demo", {"data.json": b"d"}, fail_after="head")
    active = tx.read_head(tmp_path, "evidence/demo")
    assert active["outputs"]["data.json"]["sha256"] == tx.sha(b"d")


def sealed(root, **overrides):
    """Write a proposal and approval pair by hand and return (proposal_path, approval_path, worker)."""
    out = kit.put(root, "h/out.txt", b"body")
    ev = kit.put(root, "h/ev.txt", b"ev")
    proposal = {"proposer": "worker-a", "parent": None, "evidence": [ev], "outputs": {"out.txt": out}}
    proposal.update(overrides.pop("proposal", {}))
    proposal_ref = kit.put(root, "h/proposal.json", proposal)
    approval = {"approved": True, "reviewer": "worker-b", "proposal_sha256": proposal_ref["sha256"],
                "rationale": "ok", "checks": ["c"]}
    approval.update(overrides.pop("approval", {}))
    kit.put(root, "h/approval.json", approval)
    return "h/proposal.json", "h/approval.json", overrides.pop("worker", "worker-b")


@pytest.mark.parametrize("overrides,message", [
    ({"worker": ""}, "Publishing worker must be the recorded independent reviewer"),
    ({"worker": "worker-c"}, "Publishing worker must be the recorded independent reviewer"),
    ({"proposal": {"proposer": "worker-b"}}, "Independent reviewer required"),
    ({"proposal": {"proposer": ""}}, "Independent reviewer required"),
    ({"approval": {"approved": "yes"}}, "Approval does not seal this proposal"),
    ({"approval": {"proposal_sha256": "0" * 64}}, "Approval does not seal this proposal"),
    ({"approval": {"rationale": ""}}, "Independent review rationale and checks required"),
    ({"approval": {"checks": []}}, "Independent review rationale and checks required"),
    ({"proposal": {"evidence": []}}, "Evidence and complete snapshot outputs required"),
    ({"proposal": {"outputs": {}}}, "Evidence and complete snapshot outputs required"),
])
def test_publish_rejects_unreviewed_or_incomplete_proposals(tmp_path, overrides, message):
    proposal, approval, worker = sealed(tmp_path, **overrides)
    with pytest.raises(ValueError) as caught:
        tx.publish(tmp_path, "evidence/demo", proposal, approval, worker)
    assert str(caught.value) == message
    assert not (tmp_path / "evidence/demo").exists()


@pytest.mark.parametrize("name", ["sub/out.txt", "proposal.json", "approval.json", "receipt.json", ".", "..", ""])
def test_publish_rejects_unsafe_output_names(tmp_path, name):
    out = kit.put(tmp_path, "h/out.txt", b"body")
    ev = kit.put(tmp_path, "h/ev.txt", b"ev")
    proposal = kit.put(tmp_path, "h/proposal.json", {"proposer": "a", "parent": None, "evidence": [ev], "outputs": {name: out}})
    kit.put(tmp_path, "h/approval.json", {"approved": True, "reviewer": "b", "proposal_sha256": proposal["sha256"],
                                          "rationale": "ok", "checks": ["c"]})
    with pytest.raises(ValueError, match="Output names must be plain filenames"):
        tx.publish(tmp_path, "evidence/demo", "h/proposal.json", "h/approval.json", "b")


def test_publish_rejects_changed_evidence_and_outputs(tmp_path):
    proposal, approval, worker = sealed(tmp_path)
    (tmp_path / "h/ev.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Stale or changed evidence/output: h/ev.txt"):
        tx.publish(tmp_path, "evidence/demo", proposal, approval, worker)
    (tmp_path / "h/ev.txt").write_bytes(b"ev")
    (tmp_path / "h/out.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Stale or changed evidence/output: h/out.txt"):
        tx.publish(tmp_path, "evidence/demo", proposal, approval, worker)


def test_read_head_returns_receipt_json_exactly(published):
    root, receipt = published
    base = root / "evidence/demo"
    head = json.loads((base / "head.json").read_bytes())
    on_disk = json.loads((base / "transactions" / head["transaction"] / "receipt.json").read_bytes())
    assert tx.read_head(root, "evidence/demo") == on_disk


def test_head_must_match_its_receipt(published):
    root, _ = published
    kit.reseal(root, "evidence/demo", head=lambda h: h.update(transaction="f" * 64))
    with pytest.raises(ValueError, match="Head/receipt mismatch"):
        tx.read_head(root, "evidence/demo")


def edit(**fields):
    return lambda part: part.update(fields)


PROVENANCE = [
    ("approval", edit(approved=False)),
    ("approval", edit(approved="true")),
    ("approval", edit(proposal_sha256="0" * 64)),
    ("approval", edit(reviewer="worker-z")),
    ("proposal", edit(proposer="worker-z")),
    ("proposal", edit(parent="f" * 64)),
    ("receipt", edit(transaction="e" * 64)),
    ("receipt", edit(parent="f" * 64)),
]


@pytest.mark.parametrize("part,change", PROVENANCE)
def test_receipt_provenance_must_agree(published, part, change):
    root, _ = published
    kit.reseal(root, "evidence/demo", **{part: change})
    with pytest.raises(ValueError, match="Receipt/review provenance mismatch"):
        tx.read_head(root, "evidence/demo")


def test_reviewer_equal_to_proposer_is_rejected(published):
    root, _ = published
    kit.reseal(root, "evidence/demo", proposal=edit(proposer="same"), approval=edit(reviewer="same"),
               receipt=edit(proposer="same", reviewer="same"))
    with pytest.raises(ValueError, match="Receipt/review provenance mismatch"):
        tx.read_head(root, "evidence/demo")


def test_proposal_and_receipt_outputs_must_have_same_names(published):
    root, _ = published
    kit.reseal(root, "evidence/demo", proposal=lambda p: p["outputs"].update(extra=p["outputs"]["data.json"]))
    with pytest.raises(ValueError, match="Receipt/proposal outputs differ"):
        tx.read_head(root, "evidence/demo")


def test_proposal_and_receipt_output_hashes_must_agree(published):
    root, _ = published
    kit.reseal(root, "evidence/demo", proposal=lambda p: p["outputs"]["data.json"].update(sha256="0" * 64))
    with pytest.raises(ValueError, match="Receipt/proposal output hashes differ"):
        tx.read_head(root, "evidence/demo")


def test_receipt_evidence_must_match_proposal(published):
    root, _ = published
    kit.reseal(root, "evidence/demo", receipt=edit(evidence=[]))
    with pytest.raises(ValueError, match="Receipt/proposal evidence differs"):
        tx.read_head(root, "evidence/demo")


def test_archive_hash_must_match_original(published):
    root, _ = published
    kit.reseal(root, "evidence/demo", receipt=lambda r: r["evidence"][0]["archive"].update(sha256="0" * 64))
    with pytest.raises(ValueError, match="Evidence archive hash differs"):
        tx.read_head(root, "evidence/demo")


def test_tampered_archive_or_output_is_stale(published):
    root, receipt = published
    archive = root / receipt["evidence"][0]["archive"]["path"]
    archive.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="Stale or changed evidence/output"):
        tx.read_head(root, "evidence/demo")
    archive.write_bytes(b"example evidence\n")
    assert tx.read_head(root, "evidence/demo") == receipt
    output = root / receipt["outputs"]["data.json"]["path"]
    output.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="Stale or changed evidence/output"):
        tx.read_head(root, "evidence/demo")
