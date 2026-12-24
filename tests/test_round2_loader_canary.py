"""Direct tests for the query-v2 canary script's request and report logic."""

from __future__ import annotations

import hashlib
import importlib
import json
import sys

import pytest
import requests

v2 = importlib.import_module("scripts.query_v2")
canary = importlib.import_module("query_v2_canary")

BASE = "https://example.invalid/api"
V1_BASE = "https://example.invalid/v1api"


class FakeResponse:
    def __init__(self, status=200, payload=None, content=None, url=None, text=None):
        self.status_code = status
        self._payload = payload
        if content is None:
            content = json.dumps(payload).encode() if payload is not None else b"oops"
        self.content = content
        self.url = url or ""
        self.text = text if text is not None else content.decode()

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeSession:
    """Records every GET and answers from a routing function."""

    def __init__(self, route=None):
        self.route = route or (lambda url, params: FakeResponse(200, []))
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        result = self.route(url, kwargs.get("params"))
        if isinstance(result, Exception):
            raise result
        if not result.url:
            result.url = url
        return result


@pytest.fixture
def clock(monkeypatch):
    ticks = iter([10.0, 10.25, 20.0, 20.5, 30.0, 30.125])
    monkeypatch.setattr(canary.time, "perf_counter", lambda: next(ticks))


def test_json_payload_returns_parsed_body():
    response = requests.Response()
    response._content = b'{"a": 1}'
    assert canary._json_payload(response) == {"a": 1}


def test_json_payload_returns_none_for_invalid_json():
    response = requests.Response()
    response._content = b"<html>"
    assert canary._json_payload(response) is None


def test_observe_v1_success_summarises_rows(clock):
    rows = [
        {"source": "ClinicalTrials.gov", "study_id": "NCT99999991"},
        {"source": "ctgov", "study_id": "NCT99999991"},
        {"source": "ISRCTN", "study_id": "ISRCTN99999991"},
    ]
    session = FakeSession(lambda url, params: FakeResponse(200, rows))
    result = canary.observe(
        session,
        base_url=BASE + "/",
        endpoint="v1",
        params={"q": ["a", "b"], "c": ["x"]},
        timeout_seconds=7.0,
    )
    raw = json.dumps(rows).encode()
    assert session.calls == [
        (
            "https://example.invalid/api/query",
            {
                "params": [("c", "x"), ("q", "a"), ("q", "b")],
                "timeout": 7.0,
                "headers": {"Accept": "application/json"},
            },
        )
    ]
    assert result == {
        "endpoint": "v1",
        "url": "https://example.invalid/api/query",
        "http_status": 200,
        "elapsed_ms": 250.0,
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
        "content_bytes": len(raw),
        "presentation_rows": 3,
        "unique_studies": 2,
        "duplicate_presentation_rows": 1,
        "source_counts": {"ctgov": 1, "isrctn": 1},
    }


def test_observe_v2_uses_v2_path_and_keeps_meta(clock):
    payload = {
        "results": [{"source": "isrctn", "study_id": "ISRCTN99999991"}],
        "meta": {"total": 1},
    }
    session = FakeSession(lambda url, params: FakeResponse(200, payload))
    result = canary.observe(
        session, base_url=BASE, endpoint="v2", params=None, timeout_seconds=3.0
    )
    assert session.calls[0][0] == "https://example.invalid/api/query/v2"
    assert session.calls[0][1]["params"] == []
    assert result["meta"] == {"total": 1}
    assert result["source_counts"] == {"isrctn": 1}


def test_observe_non_200_json_keeps_error_body(clock):
    session = FakeSession(lambda url, params: FakeResponse(503, {"detail": "down"}))
    result = canary.observe(
        session, base_url=BASE, endpoint="v1", params=None, timeout_seconds=3.0
    )
    assert result == {
        "endpoint": "v1",
        "url": "https://example.invalid/api/query",
        "http_status": 503,
        "elapsed_ms": 250.0,
        "payload_sha256": hashlib.sha256(b'{"detail": "down"}').hexdigest(),
        "content_bytes": len(b'{"detail": "down"}'),
        "error_body": {"detail": "down"},
    }


def test_observe_non_200_text_body_is_truncated_to_1000(clock):
    body = b"x" * 1500
    session = FakeSession(lambda url, params: FakeResponse(500, None, content=body))
    result = canary.observe(
        session, base_url=BASE, endpoint="v2", params=None, timeout_seconds=3.0
    )
    assert result["error_body"] == "x" * 1000
    assert result["content_bytes"] == 1500


def test_observe_reports_request_exception(clock):
    boom = requests.ConnectionError("refused")
    session = FakeSession(lambda url, params: boom)
    result = canary.observe(
        session, base_url=BASE, endpoint="v1", params=None, timeout_seconds=3.0
    )
    assert result == {
        "endpoint": "v1",
        "url": "https://example.invalid/api/query",
        "http_status": None,
        "elapsed_ms": 250.0,
        "error": "ConnectionError: refused",
    }


def test_observe_rejects_empty_param_list():
    session = FakeSession()
    with pytest.raises(ValueError, match="q must be a non-empty JSON array"):
        canary.observe(
            session,
            base_url=BASE,
            endpoint="v1",
            params={"q": []},
            timeout_seconds=1.0,
        )
    assert session.calls == []


def test_fetch_cache_stats_returns_dict_and_caps_timeout():
    session = FakeSession(lambda url, params: FakeResponse(200, {"hits": 4}))
    assert canary.fetch_cache_stats(session, BASE + "/", 90.0) == {"hits": 4}
    assert session.calls == [
        ("https://example.invalid/api/cache/stats", {"timeout": 10.0})
    ]


def test_fetch_cache_stats_keeps_small_timeout_and_custom_path():
    session = FakeSession(lambda url, params: FakeResponse(200, {"hits": 1}))
    result = canary.fetch_cache_stats(session, BASE, 2.5, "/query/v2/cache/stats")
    assert result == {"hits": 1}
    assert session.calls == [
        ("https://example.invalid/api/query/v2/cache/stats", {"timeout": 2.5})
    ]


@pytest.mark.parametrize(
    "response",
    [
        FakeResponse(404, {"hits": 1}),
        FakeResponse(200, [1, 2]),
        FakeResponse(200, None),
        requests.Timeout("slow"),
    ],
)
def test_fetch_cache_stats_returns_none_for_bad_answers(response):
    session = FakeSession(lambda url, params: response)
    assert canary.fetch_cache_stats(session, BASE, 5.0) is None


CASES = {
    "cases": [
        {
            "id": "alpha",
            "v1_params": {"q": ["a"]},
            "v2_params": {"q": ["a"]},
            "compare_with_v1": True,
            "gates": {"preserve_same_run_v1_sources": True, "forbid_parent_country_broadening": True},
        },
        {"id": "beta", "v2_params": {"q": ["b"]}},
    ]
}


def _write_cases(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(CASES))
    return path


def _router(calls):
    def route(url, params):
        calls.append((url, params))
        if url.endswith("cache/stats"):
            return FakeResponse(200, {"hits": len(calls), "misses": 0})
        rows = [{"source": "ctgov", "study_id": "NCT99999991"}]
        if url.endswith("/query/v2"):
            return FakeResponse(200, {"results": rows})
        return FakeResponse(200, rows)

    return route


@pytest.fixture
def fake_session(monkeypatch):
    calls = []
    sessions = []

    def factory():
        session = FakeSession(_router(calls))
        sessions.append(session)
        return session

    monkeypatch.setattr(canary.requests, "Session", factory)
    monkeypatch.setattr(canary.time, "perf_counter", lambda: 1.0)
    return calls


def test_run_canary_full_mode_report(tmp_path, fake_session):
    cases_path = _write_cases(tmp_path)
    report = canary.run_canary(
        base_url=BASE,
        v1_base_url=V1_BASE + "/",
        v1_baseline_path=None,
        cases_path=cases_path,
        baseline_only=False,
        passes=2,
        timeout_seconds=30.0,
    )
    assert [url for url, _ in fake_session] == [
        "https://example.invalid/api/query/v2/cache/stats",
        "https://example.invalid/v1api/query",
        "https://example.invalid/api/query/v2",
        "https://example.invalid/v1api/query",
        "https://example.invalid/api/query/v2",
        "https://example.invalid/api/query/v2",
        "https://example.invalid/api/query/v2",
        "https://example.invalid/api/query/v2/cache/stats",
    ]
    assert report["mode"] == "v1-v2-canary"
    assert report["base_url"] == BASE
    assert report["v1_base_url"] == V1_BASE
    assert report["cache_stats_endpoint"] == "query/v2/cache/stats"
    assert report["case_corpus_sha256"] == hashlib.sha256(cases_path.read_bytes()).hexdigest()
    assert report["v1_baseline"] is None
    assert report["v1_baseline_sha256"] is None
    assert report["evaluation_summary"] == {"pass": 2}
    assert report["cache_stats_before"] == {"hits": 1, "misses": 0}
    assert report["cache_stats_delta"] == {"hits": 7, "misses": 0}


def test_run_canary_case_details(tmp_path, fake_session):
    report = canary.run_canary(
        base_url=BASE,
        v1_base_url=None,
        v1_baseline_path=None,
        cases_path=_write_cases(tmp_path),
        baseline_only=False,
        passes=2,
        timeout_seconds=30.0,
    )
    alpha, beta = report["cases"]
    assert alpha["id"] == "alpha"
    assert alpha["gates"] == CASES["cases"][0]["gates"]
    assert [(o["endpoint"], o["observation"]) for o in alpha["observations"]] == [
        ("v1", "first"),
        ("v2", "first"),
        ("v1", "repeat_1"),
        ("v2", "repeat_1"),
    ]
    assert alpha["evaluation"] == {
        "status": "pass",
        "checks": {"preserve_same_run_v1_sources": True, "v1_available": True, "v2_available": True},
        "review_required": ["forbid_parent_country_broadening"],
    }
    assert beta["gates"] == {}
    assert [o["endpoint"] for o in beta["observations"]] == ["v2", "v2"]
    assert beta["evaluation"] == {"status": "pass", "checks": {"v2_available": True}}


def test_run_canary_baseline_only_skips_v2(tmp_path, fake_session):
    report = canary.run_canary(
        base_url=BASE,
        v1_base_url=None,
        v1_baseline_path=None,
        cases_path=_write_cases(tmp_path),
        baseline_only=True,
        passes=1,
        timeout_seconds=30.0,
    )
    assert [url for url, _ in fake_session] == [
        "https://example.invalid/api/cache/stats",
        "https://example.invalid/api/query",
        "https://example.invalid/api/cache/stats",
    ]
    assert report["mode"] == "v1-baseline"
    assert report["cache_stats_endpoint"] == "cache/stats"
    assert report["evaluation_summary"] == {"not_evaluated": 2}


def test_run_canary_selected_cases_filters(tmp_path, fake_session):
    report = canary.run_canary(
        base_url=BASE,
        v1_base_url=None,
        v1_baseline_path=None,
        cases_path=_write_cases(tmp_path),
        baseline_only=False,
        passes=1,
        timeout_seconds=30.0,
        selected_cases={"beta"},
    )
    assert [case["id"] for case in report["cases"]] == ["beta"]


def test_run_canary_unknown_case_id_raises_before_any_request(tmp_path, fake_session):
    with pytest.raises(ValueError, match="Unknown case IDs: ghost, zzz"):
        canary.run_canary(
            base_url=BASE,
            v1_base_url=None,
            v1_baseline_path=None,
            cases_path=_write_cases(tmp_path),
            baseline_only=False,
            passes=1,
            timeout_seconds=30.0,
            selected_cases={"alpha", "ghost", "zzz"},
        )
    assert fake_session == []


def _baseline_report(tmp_path, case_id="alpha"):
    path = tmp_path / "baseline.json"
    path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "id": case_id,
                        "observations": [
                            {"endpoint": "v1", "http_status": 200, "source_counts": {"ctgov": 1}, "marker": "recorded"}
                        ],
                    }
                ]
            }
        )
    )
    return path


def test_run_canary_reuses_recorded_v1_baseline(tmp_path, fake_session):
    baseline = _baseline_report(tmp_path)
    report = canary.run_canary(
        base_url=BASE,
        v1_base_url=None,
        v1_baseline_path=baseline,
        cases_path=_write_cases(tmp_path),
        baseline_only=False,
        passes=2,
        timeout_seconds=30.0,
        selected_cases={"alpha"},
    )
    assert all(not url.endswith("/query") for url, _ in fake_session)
    observations = report["cases"][0]["observations"]
    assert [(o["endpoint"], o["observation"], o.get("baseline_reused")) for o in observations] == [
        ("v1", "first", True),
        ("v2", "first", None),
        ("v1", "repeat_1", True),
        ("v2", "repeat_1", None),
    ]
    assert observations[0]["marker"] == "recorded"
    assert report["v1_baseline"] == str(baseline)
    assert report["v1_baseline_sha256"] == hashlib.sha256(baseline.read_bytes()).hexdigest()


def test_run_canary_baseline_missing_case_raises(tmp_path, fake_session):
    baseline = _baseline_report(tmp_path, case_id="other")
    with pytest.raises(ValueError, match="No successful v1 baseline for case: alpha"):
        canary.run_canary(
            base_url=BASE,
            v1_base_url=None,
            v1_baseline_path=baseline,
            cases_path=_write_cases(tmp_path),
            baseline_only=False,
            passes=1,
            timeout_seconds=30.0,
            selected_cases={"alpha"},
        )


def test_run_canary_failed_gate_is_counted(tmp_path, monkeypatch):
    def route(url, params):
        if url.endswith("cache/stats"):
            return FakeResponse(404, {})
        if url.endswith("/query/v2"):
            return FakeResponse(200, {"results": [{"source": "isrctn", "study_id": "ISRCTN99999991"}]})
        return FakeResponse(200, [{"source": "ctgov", "study_id": "NCT99999991"}])

    monkeypatch.setattr(canary.requests, "Session", lambda: FakeSession(route))
    report = canary.run_canary(
        base_url=BASE,
        v1_base_url=None,
        v1_baseline_path=None,
        cases_path=_write_cases(tmp_path),
        baseline_only=False,
        passes=1,
        timeout_seconds=30.0,
        selected_cases={"alpha"},
    )
    assert report["evaluation_summary"] == {"fail": 1}
    assert report["cache_stats_before"] is None
    assert report["cache_stats_delta"] is None


def test_parse_args_defaults(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["canary"])
    args = canary.parse_args()
    assert vars(args) == {
        "base_url": "http://127.0.0.1:8000",
        "v1_base_url": None,
        "v1_baseline": None,
        "cases": canary.DEFAULT_CASES,
        "selected_cases": None,
        "baseline_only": False,
        "passes": 2,
        "timeout": 90.0,
        "output": None,
    }


def test_parse_args_all_options(monkeypatch, tmp_path):
    argv = [
        "canary",
        "--base-url", BASE,
        "--v1-base-url", V1_BASE,
        "--v1-baseline", str(tmp_path / "b.json"),
        "--cases", str(tmp_path / "c.json"),
        "--case", "alpha",
        "--case", "beta",
        "--baseline-only",
        "--passes", "3",
        "--timeout", "1.5",
        "--output", str(tmp_path / "out.json"),
    ]
    monkeypatch.setattr(sys, "argv", argv)
    args = canary.parse_args()
    assert vars(args) == {
        "base_url": BASE,
        "v1_base_url": V1_BASE,
        "v1_baseline": tmp_path / "b.json",
        "cases": tmp_path / "c.json",
        "selected_cases": ["alpha", "beta"],
        "baseline_only": True,
        "passes": 3,
        "timeout": 1.5,
        "output": tmp_path / "out.json",
    }


def _capture_run(monkeypatch, report):
    seen = {}

    def fake_run(**kwargs):
        seen.update(kwargs)
        return report

    monkeypatch.setattr(canary, "run_canary", fake_run)
    return seen


def _ok_report():
    return {
        "cases": [
            {
                "observations": [{"http_status": 200}],
                "evaluation": {"status": "pass"},
            }
        ]
    }


def test_main_prints_report_and_returns_zero(monkeypatch, capsys):
    seen = _capture_run(monkeypatch, _ok_report())
    monkeypatch.setattr(sys, "argv", ["canary", "--base-url", BASE, "--case", "alpha", "--passes", "1"])
    assert canary.main() == 0
    assert capsys.readouterr().out == json.dumps(_ok_report(), indent=2, sort_keys=True) + "\n"
    assert seen == {
        "base_url": BASE,
        "v1_base_url": None,
        "v1_baseline_path": None,
        "cases_path": canary.DEFAULT_CASES,
        "baseline_only": False,
        "passes": 1,
        "timeout_seconds": 90.0,
        "selected_cases": {"alpha"},
    }


def test_main_writes_output_file_and_creates_parent(monkeypatch, tmp_path, capsys):
    _capture_run(monkeypatch, _ok_report())
    out = tmp_path / "nested" / "dir" / "report.json"
    monkeypatch.setattr(sys, "argv", ["canary", "--output", str(out)])
    assert canary.main() == 0
    assert out.read_text() == json.dumps(_ok_report(), indent=2, sort_keys=True) + "\n"
    assert capsys.readouterr().out == ""


def test_main_returns_one_on_http_failure(monkeypatch, capsys):
    report = {"cases": [{"observations": [{"http_status": None}], "evaluation": {"status": "pass"}}]}
    _capture_run(monkeypatch, report)
    monkeypatch.setattr(sys, "argv", ["canary"])
    assert canary.main() == 1


def test_main_returns_one_on_failed_gate(monkeypatch, capsys):
    report = {"cases": [{"observations": [{"http_status": 200}], "evaluation": {"status": "fail"}}]}
    _capture_run(monkeypatch, report)
    monkeypatch.setattr(sys, "argv", ["canary"])
    assert canary.main() == 1


def test_main_rejects_zero_passes_without_running(monkeypatch):
    seen = _capture_run(monkeypatch, _ok_report())
    monkeypatch.setattr(sys, "argv", ["canary", "--passes", "0"])
    with pytest.raises(SystemExit) as info:
        canary.main()
    assert info.value.code == "--passes must be at least 1"
    assert seen == {}
