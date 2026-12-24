"""Direct tests for load_fuseki helpers; every HTTP call and R2 client is faked."""

from __future__ import annotations

import importlib
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

v2 = importlib.import_module("scripts.query_v2")
lf = importlib.import_module("load_fuseki")

QUERY_URL = "http://database.invalid/ds/sparql"
UPDATE_URL = "http://database.invalid/ds/update"
GRAPH = "https://example.invalid/graph/test"
PRED = "https://example.invalid/pred/p"
R2_ENV = {
    "R2_ENDPOINT_URL": "https://example.invalid/r2",
    "R2_ACCESS_KEY_ID": "made-up-key-id",
    "R2_SECRET_ACCESS_KEY": "made-up-secret",
}


@pytest.fixture(autouse=True)
def no_live_removals_check(monkeypatch):
    """Where main() also asks the database what a load would remove, skip that step."""
    monkeypatch.setattr(lf, "check_taxonomy_removals", lambda *a, **kw: None, raising=False)


class Resp:
    def __init__(self, payload=None, error=None):
        self._payload = payload
        self._error = error

    def raise_for_status(self):
        if self._error:
            raise self._error

    def json(self):
        return self._payload


class Recorder:
    def __init__(self, responder=None):
        self.calls = []
        self.responder = responder or (lambda n: Resp({}))

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responder(len(self.calls))


def study_bindings(pairs):
    return {
        "results": {
            "bindings": [
                {"study": {"value": s}, "ancestor": {"value": a}} for s, a in pairs
            ]
        }
    }


def test_select_pairs_requests_and_parses_bindings(monkeypatch):
    pairs = [("https://example.invalid/s/1", "https://example.invalid/a/1"), ("https://example.invalid/s/2", "https://example.invalid/a/2")]
    rec = Recorder(lambda n: Resp(study_bindings(pairs)))
    monkeypatch.setattr(lf.requests, "get", rec)
    assert lf._select_pairs(QUERY_URL, "SELECT 1") == pairs
    assert rec.calls == [
        (
            QUERY_URL,
            {
                "params": {"query": "SELECT 1"},
                "headers": {"Accept": "application/sparql-results+json"},
                "timeout": (30, None),
            },
        )
    ]


def test_select_pairs_empty_bindings(monkeypatch):
    monkeypatch.setattr(lf.requests, "get", Recorder(lambda n: Resp(study_bindings([]))))
    assert lf._select_pairs(QUERY_URL, "q") == []


def test_select_pairs_propagates_http_error(monkeypatch):
    monkeypatch.setattr(lf.requests, "get", Recorder(lambda n: Resp(error=requests.HTTPError("500"))))
    with pytest.raises(requests.HTTPError):
        lf._select_pairs(QUERY_URL, "q")


def test_insert_data_batched_splits_into_batches(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(lf.requests, "post", rec)
    pairs = [(f"https://example.invalid/s/{i}", f"https://example.invalid/o/{i}") for i in range(5)]
    assert lf._insert_data_batched(UPDATE_URL, GRAPH, PRED, pairs, batch_size=2) == 5
    updates = [kw["data"]["update"] for _, kw in rec.calls]
    assert updates == [
        f"INSERT DATA {{ GRAPH <{GRAPH}> {{ <https://example.invalid/s/0> <{PRED}> <https://example.invalid/o/0> . <https://example.invalid/s/1> <{PRED}> <https://example.invalid/o/1> . }} }}",
        f"INSERT DATA {{ GRAPH <{GRAPH}> {{ <https://example.invalid/s/2> <{PRED}> <https://example.invalid/o/2> . <https://example.invalid/s/3> <{PRED}> <https://example.invalid/o/3> . }} }}",
        f"INSERT DATA {{ GRAPH <{GRAPH}> {{ <https://example.invalid/s/4> <{PRED}> <https://example.invalid/o/4> . }} }}",
    ]
    assert {url for url, _ in rec.calls} == {UPDATE_URL}
    assert rec.calls[0][1]["headers"] == {"Content-Type": "application/x-www-form-urlencoded"}
    assert rec.calls[0][1]["timeout"] == (30, None)


def test_insert_data_batched_default_batch_size_is_2000(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(lf.requests, "post", rec)
    pairs = [(f"https://example.invalid/s/{i}", "https://example.invalid/o") for i in range(2001)]
    assert lf._insert_data_batched(UPDATE_URL, GRAPH, PRED, pairs) == 2001
    assert len(rec.calls) == 2


def test_insert_data_batched_empty_makes_no_request(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(lf.requests, "post", rec)
    assert lf._insert_data_batched(UPDATE_URL, GRAPH, PRED, []) == 0
    assert rec.calls == []


def test_insert_data_batched_stops_at_first_http_error(monkeypatch):
    rec = Recorder(lambda n: Resp(error=requests.HTTPError("400")) if n == 2 else Resp())
    monkeypatch.setattr(lf.requests, "post", rec)
    pairs = [(f"https://example.invalid/s/{i}", "https://example.invalid/o") for i in range(6)]
    with pytest.raises(requests.HTTPError):
        lf._insert_data_batched(UPDATE_URL, GRAPH, PRED, pairs, batch_size=2)
    assert len(rec.calls) == 2


def test_clear_stamp_predicate_sends_delete_where(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(lf.requests, "post", rec)
    assert lf._clear_stamp_predicate(UPDATE_URL, GRAPH, PRED) is None
    assert rec.calls == [
        (
            UPDATE_URL,
            {
                "data": {"update": f"DELETE WHERE {{ GRAPH <{GRAPH}> {{ ?s <{PRED}> ?o }} }}"},
                "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                "timeout": (30, None),
            },
        )
    ]


def test_clear_stamp_predicate_propagates_error(monkeypatch):
    monkeypatch.setattr(lf.requests, "post", Recorder(lambda n: Resp(error=requests.HTTPError("500"))))
    with pytest.raises(requests.HTTPError):
        lf._clear_stamp_predicate(UPDATE_URL, GRAPH, PRED)


@pytest.mark.parametrize("payload", [{"boolean": True}, {"boolean": False}, {}])
def test_graph_has_triples_reads_boolean(monkeypatch, payload):
    rec = Recorder(lambda n: Resp(payload))
    monkeypatch.setattr(lf.requests, "get", rec)
    assert lf.graph_has_triples(GRAPH, "http://database.invalid/ds/data") is payload.get("boolean", False)
    assert rec.calls == [
        (
            "http://database.invalid/ds/sparql",
            {
                "params": {"query": f"ASK {{ GRAPH <{GRAPH}> {{ ?s ?p ?o }} }}"},
                "headers": {"Accept": "application/sparql-results+json"},
                "timeout": 30,
            },
        )
    ]


def test_graph_has_triples_propagates_error(monkeypatch):
    monkeypatch.setattr(lf.requests, "get", Recorder(lambda n: Resp(error=requests.HTTPError("503"))))
    with pytest.raises(requests.HTTPError):
        lf.graph_has_triples(GRAPH, "http://database.invalid/ds/data")


class FakeS3:
    def __init__(self, pages, downloads_write=True):
        self.pages = pages
        self.downloads = []
        self.paginated = []
        self.write = downloads_write

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return SimpleNamespace(paginate=self._paginate)

    def _paginate(self, **kwargs):
        self.paginated.append(kwargs)
        return self.pages.get(kwargs["Prefix"], [])

    def download_file(self, bucket, key, dest):
        self.downloads.append((bucket, key, dest))


@pytest.fixture
def r2_env(monkeypatch, tmp_path):
    for name, value in R2_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("R2_BUCKET", raising=False)
    dirs = {p: tmp_path / p.strip("/") for p in ("raw/", "crosswalks/", "mirrors/")}
    monkeypatch.setattr(lf, "R2_PREFIXES", [(p, d) for p, d in dirs.items()])
    return dirs


def install_boto(monkeypatch, s3):
    created = []

    def client(*args, **kwargs):
        created.append((args, kwargs))
        return s3

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=client))
    return created


@pytest.mark.parametrize("missing", list(R2_ENV))
def test_sync_from_r2_skips_when_credential_missing(monkeypatch, r2_env, missing, caplog):
    monkeypatch.delenv(missing)
    created = install_boto(monkeypatch, FakeS3({}))
    with caplog.at_level(logging.INFO, logger=lf.logger.name):
        assert lf.sync_from_r2() is None
    assert created == []
    assert "R2 credentials not set" in caplog.text
    assert not any(d.exists() for d in r2_env.values())


def test_sync_from_r2_skips_when_boto3_missing(monkeypatch, r2_env, caplog):
    monkeypatch.setitem(sys.modules, "boto3", None)
    with caplog.at_level(logging.WARNING, logger=lf.logger.name):
        assert lf.sync_from_r2() is None
    assert "boto3 not installed" in caplog.text
    assert not any(d.exists() for d in r2_env.values())


def test_sync_from_r2_downloads_every_prefix(monkeypatch, r2_env):
    s3 = FakeS3(
        {
            "raw/": [{"Contents": [{"Key": "raw/a.ttl"}]}, {"Contents": [{"Key": "raw/sub/b.ttl"}]}],
            "crosswalks/": [{"Contents": [{"Key": "crosswalks/c.ttl"}]}],
            "mirrors/": [{}],
        }
    )
    created = install_boto(monkeypatch, s3)
    lf.sync_from_r2()
    assert created == [
        (
            ("s3",),
            {
                "endpoint_url": "https://example.invalid/r2",
                "aws_access_key_id": "made-up-key-id",
                "aws_secret_access_key": "made-up-secret",
                "region_name": "auto",
            },
        )
    ]
    assert s3.paginated == [
        {"Bucket": "universalevidence-data", "Prefix": "raw/"},
        {"Bucket": "universalevidence-data", "Prefix": "crosswalks/"},
        {"Bucket": "universalevidence-data", "Prefix": "mirrors/"},
    ]
    assert s3.downloads == [
        ("universalevidence-data", "raw/a.ttl", str(r2_env["raw/"] / "a.ttl")),
        ("universalevidence-data", "raw/sub/b.ttl", str(r2_env["raw/"] / "b.ttl")),
        ("universalevidence-data", "crosswalks/c.ttl", str(r2_env["crosswalks/"] / "c.ttl")),
    ]
    assert all(d.is_dir() for d in r2_env.values())


def test_sync_from_r2_taxonomy_only_skips_raw_and_honours_bucket(monkeypatch, r2_env):
    monkeypatch.setenv("R2_BUCKET", "made-up-bucket")
    s3 = FakeS3({"raw/": [{"Contents": [{"Key": "raw/a.ttl"}]}], "mirrors/": [{"Contents": [{"Key": "mirrors/m.ttl"}]}]})
    install_boto(monkeypatch, s3)
    lf.sync_from_r2(taxonomy_only=True)
    assert s3.paginated == [
        {"Bucket": "made-up-bucket", "Prefix": "crosswalks/"},
        {"Bucket": "made-up-bucket", "Prefix": "mirrors/"},
    ]
    assert s3.downloads == [("made-up-bucket", "mirrors/m.ttl", str(r2_env["mirrors/"] / "m.ttl"))]
    assert not r2_env["raw/"].exists()


def test_main_runs_sync_then_load_with_parsed_arguments(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(lf, "sync_from_r2", lambda **kw: order.append(("sync", kw)))
    monkeypatch.setattr(lf, "load_default_graphs", lambda *a, **kw: order.append(("load", a, kw)))
    manifest = tmp_path / "versions.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["load_fuseki", "--graph-store-url", "http://database.invalid/ds/data", "--taxonomy-only",
         "--skip-existing-raw", "--version-manifest", str(manifest)],
    )
    assert lf.main() == 0
    assert order == [
        ("sync", {"taxonomy_only": True}),
        (
            "load",
            ("http://database.invalid/ds/data",),
            {"taxonomy_only": True, "skip_existing_raw": True, "version_manifest_path": manifest},
        ),
    ]


def test_main_defaults(monkeypatch):
    seen = []
    monkeypatch.delenv("UE_GRAPH_VERSION_MANIFEST", raising=False)
    monkeypatch.setattr(lf, "sync_from_r2", lambda **kw: seen.append(kw))
    monkeypatch.setattr(lf, "load_default_graphs", lambda *a, **kw: seen.append((a, kw)))
    monkeypatch.setattr(sys, "argv", ["load_fuseki"])
    assert lf.main() == 0
    assert seen == [
        {"taxonomy_only": False},
        (
            (lf.DEFAULT_GRAPH_STORE_URL,),
            {"taxonomy_only": False, "skip_existing_raw": False, "version_manifest_path": lf.DEFAULT_VERSION_MANIFEST},
        ),
    ]


def test_main_manifest_default_comes_from_environment(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setenv("UE_GRAPH_VERSION_MANIFEST", str(tmp_path / "env.json"))
    monkeypatch.setattr(lf, "sync_from_r2", lambda **kw: None)
    monkeypatch.setattr(lf, "load_default_graphs", lambda *a, **kw: seen.append(kw["version_manifest_path"]))
    monkeypatch.setattr(sys, "argv", ["load_fuseki"])
    assert lf.main() == 0
    assert seen == [Path(tmp_path / "env.json")]


@pytest.mark.parametrize(
    "error",
    [FileNotFoundError("missing input"), requests.ConnectionError("refused"), lf.ConceptStampingError("stamp")],
)
def test_main_returns_one_and_logs_known_failures(monkeypatch, caplog, error):
    monkeypatch.setattr(lf, "sync_from_r2", lambda **kw: None)

    def fail(*a, **kw):
        raise error

    monkeypatch.setattr(lf, "load_default_graphs", fail)
    monkeypatch.setattr(sys, "argv", ["load_fuseki"])
    with caplog.at_level(logging.ERROR, logger=lf.logger.name):
        assert lf.main() == 1
    assert str(error) in caplog.text


def test_main_does_not_swallow_unexpected_errors(monkeypatch):
    def fail(**kw):
        raise KeyError("unexpected")

    monkeypatch.setattr(lf, "sync_from_r2", fail)
    monkeypatch.setattr(sys, "argv", ["load_fuseki"])
    with pytest.raises(KeyError):
        lf.main()
