"""Direct tests for evidence_enrichment.main, validate_claim and review_store."""

from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from rdflib import Graph
from rdflib.compare import isomorphic

v2 = importlib.import_module("scripts.query_v2")
from scripts import evidence_enrichment as e

FIXTURE = Path(__file__).parent / "fixtures" / "enrichment" / "dual-registry.json"


@pytest.fixture(autouse=True)
def no_ambient_store(monkeypatch):
    monkeypatch.setenv("UE_ENRICHMENT_TTL", "placeholder")
    monkeypatch.delenv("UE_ENRICHMENT_TTL")


@pytest.fixture
def batch():
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def batch_file(tmp_path, batch):
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(batch))
    return path


@pytest.fixture
def store_path(tmp_path):
    return tmp_path / "store.ttl"


@pytest.fixture
def loaded_store(store_path, batch):
    conn = e.open_store(store_path)
    with conn:
        e.apply_batch(conn, batch)
    conn.close()
    return store_path


def run_main(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["evidence_enrichment", *argv])
    return e.main()


def work(records, identity="https://example.invalid/study/1"):
    return {"records": records, "identity": identity}


def submission(*records, study_id="https://example.invalid/study/1"):
    return {"study": {"id": study_id, "records": [{"source": s, "record_id": r} for s, r in records]}}


def test_validate_claim_accepts_matching_records_mapping_source_labels():
    claim = work(
        [
            {"source": "CT.gov", "study_id": "NCT99999991"},
            {"source": "ISRCTN", "study_id": "ISRCTN99999991"},
            {"source": "AEA", "study_id": 7},
            {"source": "WHO ICTRP", "study_id": "W1"},
        ]
    )
    sent = submission(("ctgov", "NCT99999991"), ("isrctn", "ISRCTN99999991"), ("aea", "7"), ("who-ictrp", "W1"))
    assert e.validate_claim(claim, sent) is None


def test_validate_claim_allows_extra_submitted_records():
    claim = work([{"source": "CT.gov", "study_id": "NCT99999991"}])
    assert e.validate_claim(claim, submission(("ctgov", "NCT99999991"), ("isrctn", "ISRCTN99999991"))) is None


def test_validate_claim_unknown_source_label_is_compared_verbatim():
    claim = work([{"source": "custom", "study_id": "X1"}])
    assert e.validate_claim(claim, submission(("custom", "X1"))) is None
    with pytest.raises(ValueError, match="does not preserve the claimed registry records"):
        e.validate_claim(claim, submission(("CT.gov", "X1")))


def test_validate_claim_rejects_missing_record():
    claim = work([{"source": "CT.gov", "study_id": "NCT99999991"}, {"source": "ISRCTN", "study_id": "ISRCTN99999991"}])
    with pytest.raises(ValueError, match="Batch does not preserve the claimed registry records"):
        e.validate_claim(claim, submission(("ctgov", "NCT99999991")))


def test_validate_claim_rejects_changed_http_identity():
    claim = work([{"source": "CT.gov", "study_id": "NCT99999991"}])
    sent = submission(("ctgov", "NCT99999991"), study_id="https://example.invalid/study/2")
    with pytest.raises(ValueError, match="Batch changes the claimed verified study identity"):
        e.validate_claim(claim, sent)


def test_validate_claim_ignores_identity_that_is_not_a_url():
    claim = work([{"source": "CT.gov", "study_id": "NCT99999991"}], identity="pending-identity")
    sent = submission(("ctgov", "NCT99999991"), study_id="https://example.invalid/study/2")
    assert e.validate_claim(claim, sent) is None


def test_review_store_reports_public_study_and_no_errors(loaded_store, batch):
    conn = e.open_store(loaded_store)
    try:
        result = e.review_store(conn)
        identity = batch["study"]["id"]
        assert result == {
            "studies": [{**e.public_study(conn, identity), "validation_errors": []}],
            "independent_review_required": True,
        }
    finally:
        conn.close()


def test_review_store_on_empty_store(store_path):
    with e.writer(store_path):
        pass
    conn = e.open_store(store_path)
    try:
        assert e.review_store(conn) == {"studies": [], "independent_review_required": True}
    finally:
        conn.close()


def test_review_store_sorts_studies_and_collects_validation_errors(monkeypatch):
    conn = SimpleNamespace(data={"studies": {"b-study": {}, "a-study": {}}})
    validated = []
    monkeypatch.setattr(e, "_get", lambda c, table, identity: {"id": identity})
    monkeypatch.setattr(e, "findings_for", lambda c, identity: [f"finding-{identity}"])
    monkeypatch.setattr(e, "public_study", lambda c, identity: {"study_identity": identity})

    def fake_validate(c, candidate):
        validated.append(candidate)
        if candidate["study"]["id"] == "b-study":
            raise ValueError("b is invalid")

    monkeypatch.setattr(e, "validate_batch", fake_validate)
    assert e.review_store(conn) == {
        "studies": [
            {"study_identity": "a-study", "validation_errors": []},
            {"study_identity": "b-study", "validation_errors": ["b is invalid"]},
        ],
        "independent_review_required": True,
    }
    assert validated == [
        {"schema": e.SCHEMA, "study": {"id": "a-study"}, "documents": [], "findings": ["finding-a-study"]},
        {"schema": e.SCHEMA, "study": {"id": "b-study"}, "documents": [], "findings": ["finding-b-study"]},
    ]


def test_main_init_creates_store(monkeypatch, store_path, capsys):
    assert run_main(monkeypatch, "init", "--store", str(store_path)) is None
    assert store_path.is_file()
    assert capsys.readouterr().out == ""


def test_main_commit_prints_batch_digest_and_stores_event(monkeypatch, store_path, batch_file, batch, capsys):
    assert run_main(monkeypatch, "commit", "--store", str(store_path), "--batch", str(batch_file)) is None
    assert capsys.readouterr().out == e.digest(batch) + "\n"
    conn = e.open_store(store_path)
    try:
        assert list(conn.data["events"]) == [e.digest(batch)]
        assert list(conn.data["studies"]) == [batch["study"]["id"]]
    finally:
        conn.close()


def test_main_commit_twice_is_idempotent(monkeypatch, store_path, batch_file, batch, capsys):
    for _ in range(2):
        run_main(monkeypatch, "commit", "--store", str(store_path), "--batch", str(batch_file))
    assert capsys.readouterr().out == (e.digest(batch) + "\n") * 2
    conn = e.open_store(store_path)
    try:
        assert len(conn.data["events"]) == 1
    finally:
        conn.close()


def test_main_validate_prints_nothing_for_a_valid_batch(monkeypatch, loaded_store, batch_file, capsys):
    assert run_main(monkeypatch, "validate", "--store", str(loaded_store), "--batch", str(batch_file)) is None
    assert capsys.readouterr().out == ""


def test_main_validate_raises_for_an_invalid_batch(monkeypatch, loaded_store, batch, tmp_path):
    batch["study"]["records"] = [{"source": "ctgov", "record_id": "NCT99999991", "bogus": 1}]
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(batch))
    with pytest.raises(ValueError):
        run_main(monkeypatch, "validate", "--store", str(loaded_store), "--batch", str(bad))


def test_main_validate_does_not_modify_the_store(monkeypatch, loaded_store, batch_file):
    before = loaded_store.read_bytes()
    run_main(monkeypatch, "validate", "--store", str(loaded_store), "--batch", str(batch_file))
    assert loaded_store.read_bytes() == before


def test_main_review_prints_canonical_review(monkeypatch, loaded_store, capsys):
    assert run_main(monkeypatch, "review", "--store", str(loaded_store)) is None
    conn = e.open_store(loaded_store)
    try:
        expected = e.canonical(e.review_store(conn))
    finally:
        conn.close()
    assert capsys.readouterr().out == expected + "\n"


def test_main_backup_prints_digest_of_new_copy(monkeypatch, loaded_store, tmp_path, capsys):
    target = tmp_path / "copy.ttl"
    assert run_main(monkeypatch, "backup", "--store", str(loaded_store), "--output", str(target)) is None
    assert capsys.readouterr().out == hashlib.sha256(target.read_bytes()).hexdigest() + "\n"
    original, copy = e.open_store(loaded_store), e.open_store(target)
    try:
        assert copy.data == original.data
    finally:
        original.close()
        copy.close()


def test_main_backup_refuses_existing_destination(monkeypatch, loaded_store, tmp_path):
    target = tmp_path / "copy.ttl"
    target.write_text("keep")
    with pytest.raises(ValueError, match="Backup destination must be new"):
        run_main(monkeypatch, "backup", "--store", str(loaded_store), "--output", str(target))
    assert target.read_text() == "keep"


def test_main_export_rdf_writes_turtle_equal_to_projection(monkeypatch, loaded_store, tmp_path):
    target = tmp_path / "out.ttl"
    assert run_main(monkeypatch, "export-rdf", "--store", str(loaded_store), "--output", str(target)) is None
    conn = e.open_store(loaded_store)
    try:
        expected = e.export_rdf(conn)
    finally:
        conn.close()
    written = Graph().parse(target, format="turtle")
    assert len(written) == len(expected)
    assert isomorphic(written, expected)


@pytest.mark.parametrize(
    "argv",
    [["init"], ["unknown", "--store", "x"], []],
)
def test_main_rejects_bad_command_line(monkeypatch, argv):
    with pytest.raises(SystemExit) as info:
        run_main(monkeypatch, *argv)
    assert info.value.code == 2
