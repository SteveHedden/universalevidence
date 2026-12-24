"""Direct tests for migrate_legacy_enrichment: migrate and main, using a made-up SQLite source."""
import importlib
import json
import sqlite3
import sys

import pytest

importlib.import_module("scripts.query_v2")  # puts scripts/ on the import path
migrate = importlib.import_module("migrate_legacy_enrichment")
enrichment = importlib.import_module("scripts.evidence_enrichment")
STUDY_ID = "https://example.invalid/studies/xm-1"
LINK = "https://example.invalid/registry/NCT99999991"
STUDY = {"id": STUDY_ID, "records": [{
    "source": "ctgov", "record_id": "NCT99999991", "url": LINK,
    "verification": {"basis": "explicit-registry-id", "source_url": LINK, "locator": "identifier",
                     "checked_by": "fixture", "checked_at": "2026-01-01T00:00:00Z"}}]}
META = {"schema": enrichment.SCHEMA, "version": "v-legacy", "generation": "7"}
TABLES = """
create table enrichment_meta (key text primary key, value text);
create table studies (id text primary key, payload text);
create table documents (id text primary key, payload text);
create table findings (id text primary key, payload text);
create table enrichment_events (revision integer primary key, batch_hash text, payload text, created_at text);
"""
OUTCOMES = """
create table outcome_manifests (id text primary key, payload text);
create table outcome_work (manifest text, study text, payload text, state text, owner text, token text,
    expires real, attempt integer);
create table outcome_receipts (token text primary key, manifest text, study text, owner text, disposition text,
    payload text, created_at text);
"""


def legacy(tmp_path, studies=(STUDY,), outcomes=False, claimed=False):
    path = tmp_path / "legacy.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(TABLES + (OUTCOMES if outcomes else ""))
    db.executemany("insert into enrichment_meta values (?,?)", META.items())
    db.executemany("insert into studies values (?,?)", [(s["id"], json.dumps(s)) for s in studies])
    db.executemany("insert into enrichment_events values (?,?,?,?)",
                   [(2, "hash-b", json.dumps({"n": 2}), "2026-01-02T00:00:00+00:00"),
                    (1, "hash-a", json.dumps({"n": 1}), "2026-01-01T00:00:00+00:00")])
    if outcomes:
        db.execute("insert into outcome_manifests values (?,?)", ("m1", json.dumps({"id": "m1"})))
        db.execute("insert into outcome_work values (?,?,?,?,?,?,?,?)",
                   ("m1", STUDY_ID, json.dumps({"k": "v"}), "claimed" if claimed else "done", "owner-1", "tok", 5.5, 2))
        db.execute("insert into outcome_receipts values (?,?,?,?,?,?,?)",
                   ("tok", "m1", STUDY_ID, "owner-1", "results-found", json.dumps({"r": 1}), "2026-01-03"))
    db.commit()
    db.close()
    return path


def stored(path):
    with enrichment.reader(path, budget=None) as conn:
        sidecar = path.with_name("." + path.stem + ".workflow.json")
        return conn.data, conn.meta, json.loads(sidecar.read_text())["workflow"]


def test_migrate_copies_records_events_and_meta_and_returns_counts(tmp_path):
    destination = tmp_path / "enrichment.ttl"
    assert migrate.migrate(legacy(tmp_path), destination) == {"studies": 1, "documents": 0, "findings": 0, "events": 2}
    data, meta, _ = stored(destination)
    assert data["studies"] == {STUDY_ID: STUDY}
    assert meta == META
    assert data["events"] == {
        "hash-a": {"id": "hash-a", "sequence": 1, "batch": {"n": 1}, "created_at": "2026-01-01T00:00:00+00:00"},
        "hash-b": {"id": "hash-b", "sequence": 2, "batch": {"n": 2}, "created_at": "2026-01-02T00:00:00+00:00"}}


def test_migrate_leaves_the_source_database_unchanged(tmp_path):
    source = legacy(tmp_path)
    before = source.read_bytes()
    migrate.migrate(source, tmp_path / "enrichment.ttl")
    assert source.read_bytes() == before


def test_migrate_without_outcome_tables_leaves_the_workflow_empty(tmp_path):
    destination = tmp_path / "enrichment.ttl"
    migrate.migrate(legacy(tmp_path), destination)
    assert stored(destination)[2] == {}


def test_migrate_carries_outcome_manifests_work_and_receipts(tmp_path):
    destination = tmp_path / "enrichment.ttl"
    migrate.migrate(legacy(tmp_path, outcomes=True), destination)
    workflow = stored(destination)[2]
    key = enrichment.canonical(["m1", STUDY_ID])
    assert workflow["outcome_manifests"] == {"m1": {"id": "m1"}}
    assert workflow["outcome_work"] == {key: {
        "manifest": "m1", "study": STUDY_ID, "payload": {"k": "v"}, "state": "done", "owner": "owner-1",
        "token": "tok", "expires": 5.5, "attempt": 2}}
    assert workflow["outcome_receipts"] == {"tok": {
        "token": "tok", "manifest": "m1", "study": STUDY_ID, "owner": "owner-1", "disposition": "results-found",
        "payload": {"r": 1}, "created_at": "2026-01-03"}}


def test_migrate_refuses_outstanding_claims_and_publishes_nothing(tmp_path):
    destination = tmp_path / "enrichment.ttl"
    with pytest.raises(ValueError, match="^Stop/finish outstanding claims before migration$"):
        migrate.migrate(legacy(tmp_path, outcomes=True, claimed=True), destination)
    assert not destination.exists()


def test_migrate_refuses_an_existing_destination_without_touching_it(tmp_path):
    destination = tmp_path / "enrichment.ttl"
    destination.write_text("keep me")
    with pytest.raises(ValueError, match="^Migration destination must be new$"):
        migrate.migrate(legacy(tmp_path), destination)
    assert destination.read_text() == "keep me"


def test_migrate_rejects_studies_that_fail_validation_after_the_round_trip(tmp_path):
    bad = {"id": "not-a-url", "records": []}
    with pytest.raises(ValueError, match="^Migrated source validation failed$"):
        migrate.migrate(legacy(tmp_path, studies=(bad,)), tmp_path / "enrichment.ttl")


def test_migrate_reports_a_corrupt_source_and_closes_it(tmp_path):
    source = tmp_path / "corrupt.sqlite3"
    source.write_bytes(b"this is not a database" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        migrate.migrate(source, tmp_path / "enrichment.ttl")
    assert not (tmp_path / "enrichment.ttl").exists()


def test_migrate_does_not_create_a_missing_source(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        migrate.migrate(tmp_path / "absent.sqlite3", tmp_path / "enrichment.ttl")
    assert not (tmp_path / "absent.sqlite3").exists()


def test_migrate_requires_the_legacy_tables(tmp_path):
    source = tmp_path / "empty.sqlite3"
    sqlite3.connect(source).close()
    with pytest.raises(sqlite3.OperationalError, match="no such table: enrichment_meta"):
        migrate.migrate(source, tmp_path / "enrichment.ttl")


def test_main_prints_the_counts_as_indented_json(tmp_path, monkeypatch, capsys):
    destination = tmp_path / "enrichment.ttl"
    monkeypatch.setattr(sys, "argv", ["migrate", "--source", str(legacy(tmp_path)), "--destination", str(destination)])
    assert migrate.main() is None
    assert capsys.readouterr().out == json.dumps({"studies": 1, "documents": 0, "findings": 0, "events": 2}, indent=2) + "\n"
    assert destination.exists()


def test_main_requires_both_paths(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["migrate", "--source", "x"])
    with pytest.raises(SystemExit) as stop:
        migrate.main()
    assert stop.value.code == 2
    assert "--destination" in capsys.readouterr().err
