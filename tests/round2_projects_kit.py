"""Shared builders for the round-2 project tests (holds no tests of its own).

Builds real reviewed-snapshot stores under a temporary root, and re-seals a
published transaction with edited pieces so each provenance check can be reached.
"""
import importlib
import json
from pathlib import Path

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
tx = importlib.import_module("reviewed_snapshot")


def put(root, rel, raw):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw if isinstance(raw, bytes) else tx.encoded(raw))
    return {"path": rel, "sha256": tx.sha(path.read_bytes())}


def publish_store(root, store, outputs, proposer="worker-a", reviewer="worker-b",
                  parent=None, tag="1", extra_evidence=None, fail_after=None):
    """Seal outputs (name -> bytes) with a proposal and an independent approval."""
    refs = {name: put(root, f"stage/{tag}/{store}/{name}", raw) for name, raw in outputs.items()}
    evidence = [put(root, f"stage/{tag}/{store}/evidence.txt", b"example evidence\n")]
    proposal_raw = tx.encoded({"proposer": proposer, "parent": parent, "evidence": evidence, "outputs": refs})
    proposal_ref = put(root, f"stage/{tag}/{store}/proposal.json", proposal_raw)
    approval = {"approved": True, "reviewer": reviewer, "proposal_sha256": tx.sha(proposal_raw),
                "rationale": "checked bytes", "checks": ["hashes"]}
    if extra_evidence:
        approval["evidence"] = extra_evidence
    approval_ref = put(root, f"stage/{tag}/{store}/approval.json", approval)
    return tx.publish(root, store, proposal_ref["path"], approval_ref["path"], reviewer, fail_after=fail_after)


def reseal(root, store, proposal=None, approval=None, receipt=None, head=None):
    """Rewrite the head transaction's files after editing them, keeping every hash consistent."""
    base = Path(root) / store
    old_head = json.loads((base / "head.json").read_bytes())
    txdir = base / "transactions" / old_head["transaction"]
    parts = {n: json.loads((txdir / f"{n}.json").read_bytes()) for n in ("proposal", "approval", "receipt")}
    if proposal:
        proposal(parts["proposal"])
    proposal_raw = tx.encoded(parts["proposal"])
    (txdir / "proposal.json").write_bytes(proposal_raw)
    parts["approval"]["proposal_sha256"] = tx.sha(proposal_raw)
    if approval:
        approval(parts["approval"])
    approval_raw = tx.encoded(parts["approval"])
    (txdir / "approval.json").write_bytes(approval_raw)
    parts["receipt"]["transaction"] = tx.sha(proposal_raw + b"\0" + approval_raw)
    parts["receipt"]["proposal"] = tx.reference(root, txdir / "proposal.json")
    parts["receipt"]["approval"] = tx.reference(root, txdir / "approval.json")
    if receipt:
        receipt(parts["receipt"])
    (txdir / "receipt.json").write_bytes(tx.encoded(parts["receipt"]))
    new_head = {"transaction": parts["receipt"]["transaction"], "receipt": tx.reference(root, txdir / "receipt.json")}
    if head:
        head(new_head)
    (base / "head.json").write_bytes(tx.encoded(new_head))
    return parts


def evidence_item(root, name="e1", quote="exact words"):
    """A sealed evidence capture with locator, source URL and quotation."""
    ref = put(root, f"evidence/{name}.txt", f"captured {name}\n".encode())
    return {**ref, "locator": f"{name}#p1", "url": f"https://example.invalid/{name}", "quote": quote}
