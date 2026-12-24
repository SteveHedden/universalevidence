"""Shared world builder for the organization follow-up tests (holds no tests of its own)."""
import copy
import importlib
import json
from pathlib import Path

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
lifecycle = importlib.import_module("scripts.organization_followups")
tx = importlib.import_module("reviewed_snapshot")
kit = importlib.import_module("round2_projects_kit")

UE = "https://universalevidence.com/"
TYPE = UE + "vocab/organization-types/"
ROLE = UE + "vocab/agent-roles/"
STATE = UE + "vocab/states/Stunting"
INTERVENTION = UE + "vocab/interventions/Supplement"
ORG = UE + "agents/example-org"
STUDY_ID = "XM-EXAMPLE-0001"
PROJECT = UE + "projects/iati/" + STUDY_ID
SLICE = "slice-1"

CLASSIFICATION = f"""@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<{TYPE}Ngo> a skos:Concept ; skos:inScheme <{TYPE}> .
<{TYPE}Other> a skos:Concept .
<{ROLE}Implementer> a skos:Concept ; skos:inScheme <{ROLE}> .
<{ROLE}Funder> a skos:Concept ; skos:inScheme <{ROLE}> .
"""
STATES = f"@prefix skos: <http://www.w3.org/2004/02/skos/core#> .\n<{STATE}> a skos:Concept .\n"
INTERVENTIONS = f"""@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<{INTERVENTION}> a skos:Concept .
<{INTERVENTION}Other> a skos:Concept .
"""


def evidence(root, name="e1"):
    return kit.evidence_item(root, name)


def organization(root):
    return {"id": ORG, "name": "Example Org", "identity_evidence": [evidence(root)],
            "identity_rationale": "Legal entity named in the capture", "identifier_reconciliation": "No existing match",
            "types": [{"uri": TYPE + "Ngo", "evidence": [evidence(root)]}]}


def project(root):
    return {"id": PROJECT, "source": "iati", "study_id": STUDY_ID, "source_url": "https://example.invalid/iati/" + STUDY_ID,
            "title": "Example Project", "status": "historical", "identity_reconciliation": "Same identifier",
            "identity_evidence": [evidence(root)], "geography": ["XM"], "dates": [], "gaps": ["budget"],
            "relevance": [{"basis": "explicit-stunting-objective", "state": STATE, "reason": "States the target",
                           "evidence": [evidence(root)],
                           "interventions": [{"uri": INTERVENTION, "label": "Supplement", "arm": "intervention",
                                              "evidence": [evidence(root)]}]}],
            "roles": [{"organization_id": ORG, "role": ROLE + "Implementer", "scope": "project",
                       "evidence": [evidence(root)], "rationale": "Delivered the supplement"}]}


def review(root, disposition="publish", study_id=STUDY_ID, slice_id=SLICE):
    base = {"version": 1, "slice_id": slice_id, "source": "iati", "study_id": study_id, "reviewer": "hygiene-a",
            "reason": "Checked the capture", "reviewed_at": "2026-01-01T00:00:00Z", "evidence": [evidence(root)],
            "disposition": disposition, "identity_transaction": None, "organizations": [], "project": None}
    if disposition == "publish":
        base.update(organizations=[organization(root)], project=project(root))
    return base


def item(study_id=STUDY_ID, slice_id=SLICE):
    return {"id": slice_id, "findings": [{"check": lifecycle.CHECK, "study_work": {"source": "iati", "study_id": study_id}}]}


def world(root):
    """Vocabularies, an admissions list and a config under root; returns (cfg, item)."""
    root = Path(root)
    for name, text in (("agent-classification", CLASSIFICATION), ("states", STATES), ("interventions", INTERVENTIONS)):
        kit.put(root, f"vocabularies/{name}.ttl", text.encode())
    admissions = kit.put(root, "config/admissions.json", [{"study_work": {"source": "iati", "study_id": STUDY_ID}}])
    adapter = kit.put(root, "config/adapter.py", b"# stand-in adapter\n")
    return {"admissions": admissions, "adapter": adapter, "queue": "queue.json", "dependencies": []}, item()


def write_review(root, value, rel="reviews/r1.json"):
    return kit.put(root, rel, value)


def publish_record(root, value, agent="executor", status="committed", slice_id=None):
    """Write an immutable record plus the durable receipt that activates it."""
    root = Path(root)
    sid = slice_id or value["slice_id"]
    record = {"version": 1, "slice_id": sid, "review": value, "rdf": lifecycle.rdf(value)}
    path = root / lifecycle.target(sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(tx.encoded(record))
    receipt = {"slice_id": sid, "agent": agent, "commit": "c1"}
    log = root / "data/taxonomy-expansion/hygiene-commits.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as handle:
        handle.write(json.dumps(receipt) + "\n")
    journal = root / "data/taxonomy-expansion/adapter-transactions" / (sid + ".json")
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(json.dumps({"receipt": receipt, "output_sha256": tx.sha(path.read_bytes()), "status": status,
                                   "target": lifecycle.target(sid)}))
    return record, path, journal


def edited(value, edit):
    value = copy.deepcopy(value)
    edit(value)
    return value
