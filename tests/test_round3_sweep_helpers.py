import importlib

importlib.import_module("scripts.query_v2")

import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

live = importlib.import_module("live_api_concurrency_sweep")
local = importlib.import_module("local_query_concurrency_sweep")


# ---- live_api_concurrency_sweep: percentile ----


def test_percentile_empty_returns_none():
    assert live.percentile([], 0.5) is None


def test_percentile_picks_ordered_index_and_rounds():
    values = [4.0, 1.0, 3.0, 2.0]
    assert live.percentile(values, 0.5) == 2.0
    assert live.percentile(values, 0.99) == 3.0
    assert live.percentile([1.23456], 0.95) == 1.2346


def test_percentile_single_value_clamps_index_to_zero():
    assert live.percentile([7.5], 0.01) == 7.5
    assert live.percentile([7.5], 0.99) == 7.5


# ---- RawCollector ----


def test_raw_collector_tracks_active_and_records():
    collector = live.RawCollector()
    assert collector.active_count() == 0
    collector.begin()
    collector.begin()
    assert collector.active_count() == 2
    collector.finish(call_id=3, status=200, elapsed=0.25, error=None)
    assert collector.active_count() == 1
    assert collector.records == [live.RawRecord(3, 200, 0.25, None)]


def test_raw_collector_instances_do_not_share_state():
    first = live.RawCollector()
    second = live.RawCollector()
    first.begin()
    first.finish(call_id=None, status=None, elapsed=0.1, error="ReadTimeout")
    assert second.records == []
    assert second.active_count() == 0
    assert first.records[0].error == "ReadTimeout"


# ---- summarize_raw ----


def test_summarize_raw_counts_statuses_errors_and_throttling():
    records = [
        live.RawRecord(1, 200, 0.1, None),
        live.RawRecord(2, 429, 0.2, None),
        live.RawRecord(3, None, 0.3, "ConnectError"),
        live.RawRecord(4, 500, 0.4, None),
    ]
    summary = live.summarize_raw(records, 2.0)
    assert summary["attempted"] == 4
    assert summary["completed"] == 1
    assert summary["errors"] == 3
    assert summary["throttled_429"] == 1
    assert summary["status_counts"] == {
        "200": 1,
        "429": 1,
        "transport_error": 1,
        "500": 1,
    }
    assert summary["throughput_http_per_second"] == 2.0
    assert summary["max_seconds"] == 0.4
    assert summary["p50_seconds"] == 0.2


def test_summarize_raw_empty_records_have_no_latencies():
    summary = live.summarize_raw([], 1.0)
    assert summary["attempted"] == 0
    assert summary["status_counts"] == {}
    assert summary["p50_seconds"] is None
    assert summary["p99_seconds"] is None
    assert summary["max_seconds"] is None


def test_summarize_raw_error_label_with_ok_status_counts_as_error():
    records = [live.RawRecord(1, 200, 0.5, "ReadError")]
    summary = live.summarize_raw(records, 1.0)
    assert summary["errors"] == 1
    assert summary["completed"] == 0
    assert summary["throttled_429"] == 0


# ---- build_parser ----


def test_build_parser_defaults():
    args = live.build_parser().parse_args([])
    assert args.duration == live.DEFAULT_DURATION_SECONDS
    assert tuple(args.sources) == ("ctgov", "isrctn")
    assert args.prepare_only is False
    assert args.output == Path("live-api-concurrency-results.json")


def test_build_parser_reads_explicit_values(tmp_path):
    target = tmp_path / "out.json"
    args = live.build_parser().parse_args(
        [
            "--duration",
            "2.5",
            "--sources",
            "isrctn",
            "--prepare-only",
            "--output",
            str(target),
        ]
    )
    assert args.duration == 2.5
    assert args.sources == ["isrctn"]
    assert args.prepare_only is True
    assert args.output == target


def test_build_parser_rejects_unknown_source():
    with pytest.raises(SystemExit):
        live.build_parser().parse_args(["--sources", "other"])


def test_build_parser_returns_argument_parser():
    assert isinstance(live.build_parser(), argparse.ArgumentParser)


# ---- wait_for_raw_drain ----


class _SequenceCollector:
    def __init__(self, counts):
        self.counts = list(counts)
        self.calls = 0

    def active_count(self):
        self.calls += 1
        return self.counts.pop(0) if self.counts else 0


def test_wait_for_raw_drain_returns_at_once_when_idle():
    collector = live.RawCollector()
    asyncio.run(live.wait_for_raw_drain(collector))
    assert collector.active_count() == 0


def test_wait_for_raw_drain_polls_until_count_reaches_zero(monkeypatch):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(live.asyncio, "sleep", fake_sleep)
    collector = _SequenceCollector([2, 1, 0])
    asyncio.run(live.wait_for_raw_drain(collector))
    assert sleeps == [0.1, 0.1]
    assert collector.calls == 3


def test_wait_for_raw_drain_gives_up_after_deadline(monkeypatch):
    monkeypatch.setattr(live, "LOGICAL_TIMEOUT_SECONDS", -100.0)
    collector = live.RawCollector()
    collector.begin()
    asyncio.run(live.wait_for_raw_drain(collector))
    assert collector.active_count() == 1


# ---- install_resolver_snapshot ----


def test_install_resolver_snapshot_serves_values_from_snapshot(monkeypatch):
    qi = live.qi
    for name in (
        "extract_mesh_exact_matches",
        "get_concept_search_terms",
        "get_concept_label",
    ):
        monkeypatch.setattr(qi, name, getattr(qi, name))
    uri = "https://example.invalid/concept/c1"
    snapshot = {
        "condition_meshes": {uri: ["D999991"]},
        "intervention_terms": {uri: ["term one", "term two"]},
        "labels": {uri: "Label One"},
    }
    live.install_resolver_snapshot(snapshot)
    assert qi.extract_mesh_exact_matches(uri) == ["D999991"]
    assert qi.get_concept_search_terms(uri) == ["term one", "term two"]
    assert qi.get_concept_label(uri) == "Label One"


def test_install_resolver_snapshot_unknown_uri_and_copies(monkeypatch):
    qi = live.qi
    for name in (
        "extract_mesh_exact_matches",
        "get_concept_search_terms",
        "get_concept_label",
    ):
        monkeypatch.setattr(qi, name, getattr(qi, name))
    uri = "https://example.invalid/concept/c2"
    snapshot = {
        "condition_meshes": {uri: ["D999992"]},
        "intervention_terms": {},
        "labels": {},
    }
    live.install_resolver_snapshot(snapshot)
    other = "https://example.invalid/concept/missing"
    assert qi.extract_mesh_exact_matches(other) == []
    assert qi.get_concept_search_terms(other) == []
    assert qi.get_concept_label(other) is None
    returned = qi.extract_mesh_exact_matches(uri)
    returned.append("changed")
    assert snapshot["condition_meshes"][uri] == ["D999992"]


# ---- InstrumentedAsyncClient with a mock transport ----


def _run_get(handler, url="https://host.invalid/path"):
    collector = live.RawCollector()
    throttle = asyncio.Event()

    async def scenario():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            wrapped = live.InstrumentedAsyncClient(client, collector, throttle)
            token = live.CURRENT_CALL_ID.set(11)
            try:
                try:
                    response = await wrapped.get(url)
                except httpx.HTTPError as exc:
                    return exc, throttle.is_set()
                return response, throttle.is_set()
            finally:
                live.CURRENT_CALL_ID.reset(token)

    outcome, throttled = asyncio.run(scenario())
    return collector, outcome, throttled


def test_instrumented_client_records_success():
    collector, response, throttled = _run_get(
        lambda request: httpx.Response(200, json={"ok": True})
    )
    assert response.status_code == 200
    assert throttled is False
    assert collector.active_count() == 0
    record = collector.records[0]
    assert (record.call_id, record.status, record.error) == (11, 200, None)


def test_instrumented_client_flags_throttle_on_429():
    collector, response, throttled = _run_get(lambda request: httpx.Response(429))
    assert response.status_code == 429
    assert throttled is True
    assert collector.records[0].status == 429


def test_instrumented_client_records_transport_error():
    def handler(request):
        raise httpx.ConnectError("unreachable", request=request)

    collector, outcome, throttled = _run_get(handler)
    assert isinstance(outcome, httpx.ConnectError)
    assert throttled is False
    assert collector.active_count() == 0
    record = collector.records[0]
    assert (record.status, record.error) == (None, "ConnectError")


# ---- local_query_concurrency_sweep: p99 ----


def test_p99_empty_is_none():
    assert local.p99([]) is None


def test_p99_selects_high_rank_value():
    values = [float(n) for n in range(1, 201)]
    assert local.p99(list(reversed(values))) == 198.0
    assert local.p99([5.0]) == 5.0
    assert local.p99([2.0, 1.0]) == 1.0


# ---- docker and health helpers with fakes ----


def _fake_run(stdout="", stderr=""):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(stdout=stdout, stderr=stderr)

    return run, calls


def test_docker_snapshot_parses_json_output(monkeypatch):
    run, calls = _fake_run(stdout='{"MemPerc": "12.5%"}\n')
    monkeypatch.setattr(local.subprocess, "run", run)
    assert local.docker_snapshot() == {"MemPerc": "12.5%"}
    assert calls[0][:2] == ["docker", "stats"]


def test_docker_snapshot_reports_raw_output_when_not_json(monkeypatch):
    run, _ = _fake_run(stdout=" not json \n", stderr=" failure text \n")
    monkeypatch.setattr(local.subprocess, "run", run)
    assert local.docker_snapshot() == {"raw": "not json", "error": "failure text"}


def test_docker_snapshot_without_docker_cli(monkeypatch):
    def run(command, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(local.subprocess, "run", run)
    assert "unavailable" in local.docker_snapshot()


def test_restarts_parses_integer(monkeypatch):
    run, calls = _fake_run(stdout="3\n")
    monkeypatch.setattr(local.subprocess, "run", run)
    assert local.restarts() == 3
    assert calls[0][:2] == ["docker", "inspect"]


def test_restarts_returns_none_for_bad_output(monkeypatch):
    run, _ = _fake_run(stdout="Error: no such object\n")
    monkeypatch.setattr(local.subprocess, "run", run)
    assert local.restarts() is None


def test_restarts_returns_none_without_docker_cli(monkeypatch):
    def run(command, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(local.subprocess, "run", run)
    assert local.restarts() is None


class _FakeResponse:
    def __init__(self, ok, payload=None, raises=None):
        self.ok = ok
        self.payload = payload
        self.raises = raises

    def json(self):
        if self.raises is not None:
            raise self.raises
        return self.payload


def _patch_get(monkeypatch, outcome):
    seen = {}

    def fake_get(url, **kwargs):
        seen["url"] = url
        seen["params"] = kwargs.get("params")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(local.requests, "get", fake_get)
    return seen


def test_healthy_true_when_ask_returns_true(monkeypatch):
    seen = _patch_get(monkeypatch, _FakeResponse(True, {"boolean": True}))
    assert local.healthy() is True
    assert seen["params"] == {"query": "ASK{}"}
    assert seen["url"] == local.HEALTH_URL


def test_healthy_false_for_failed_status_or_false_answer(monkeypatch):
    _patch_get(monkeypatch, _FakeResponse(False, {"boolean": True}))
    assert local.healthy() is False
    _patch_get(monkeypatch, _FakeResponse(True, {"boolean": False}))
    assert local.healthy() is False


def test_healthy_false_on_request_error_or_bad_json(monkeypatch):
    _patch_get(monkeypatch, local.requests.ConnectionError("down.invalid"))
    assert local.healthy() is False
    _patch_get(monkeypatch, _FakeResponse(True, raises=ValueError("bad body")))
    assert local.healthy() is False


def test_percentile_at_or_above_the_whole_list_is_the_largest_value():
    assert live.percentile([3.0, 1.0, 2.0], 1.0) == 3.0
    assert live.percentile([3.0, 1.0, 2.0], 2.0) == 3.0


def test_docker_calls_read_text_output_and_never_raise_on_a_failed_exit(monkeypatch):
    seen = []

    def run(command, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(stdout="0\n", stderr="")

    monkeypatch.setattr(local.subprocess, "run", run)
    local.docker_snapshot()
    local.restarts()
    assert seen == [{"check": False, "capture_output": True, "text": True}] * 2
