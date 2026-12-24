"""Direct tests for analyze_cache_measurements.read_measurements and main."""

from __future__ import annotations

import importlib
import json
import sys

import pytest

v2 = importlib.import_module("scripts.query_v2")
acm = importlib.import_module("analyze_cache_measurements")


def record(**fields):
    return "cache_store_measurement " + json.dumps(fields)


def test_read_measurements_takes_json_after_marker_anywhere_in_line(tmp_path):
    log = tmp_path / "a.log"
    log.write_text(
        "unrelated line\n"
        + record(rows=3)
        + "\n"
        + "2026-01-01 INFO app " + record(rows=4, over_ceiling=True)
        + "\n"
        + "cache_store_measurement-without-space {}\n"
        + "\n",
        encoding="utf-8",
    )
    assert acm.read_measurements([log]) == [{"rows": 3}, {"rows": 4, "over_ceiling": True}]


def test_read_measurements_concatenates_files_in_order(tmp_path):
    first, second = tmp_path / "1.log", tmp_path / "2.log"
    first.write_text(record(rows=1) + "\n", encoding="utf-8")
    second.write_text(record(rows=2) + "\n" + record(rows=3) + "\n", encoding="utf-8")
    assert acm.read_measurements([second, first]) == [{"rows": 2}, {"rows": 3}, {"rows": 1}]


def test_read_measurements_empty_input(tmp_path):
    empty = tmp_path / "empty.log"
    empty.write_text("", encoding="utf-8")
    assert acm.read_measurements([empty]) == []
    assert acm.read_measurements([]) == []


def test_read_measurements_malformed_json_raises(tmp_path):
    log = tmp_path / "bad.log"
    log.write_text("cache_store_measurement {not json}\n", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        acm.read_measurements([log])


def test_read_measurements_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        acm.read_measurements([tmp_path / "absent.log"])


def write_log(tmp_path):
    log = tmp_path / "m.log"
    log.write_text(
        record(rows=2, raw_json_bytes=100, stored_bytes=40, storage_representation="zlib") + "\n"
        + record(rows=0, raw_json_bytes=300, over_ceiling=True) + "\n",
        encoding="utf-8",
    )
    return log


def expected_summary():
    def dist(values):
        return acm.distribution(values)

    return {
        "store_candidates": 2,
        "over_ceiling": 1,
        "rows": 2,
        "ctgov_duplicate_rows": 0,
        "representations": ["unknown", "zlib"],
        "distributions": {
            "raw_json_bytes": dist([100.0, 300.0]),
            "stored_bytes": dist([40.0]),
            "estimated_python_bytes": dist([]),
        },
        "bytes_per_row": {
            "raw_json_bytes": dist([50.0]),
            "stored_bytes": dist([20.0]),
            "estimated_python_bytes": dist([]),
        },
    }


def test_main_prints_sorted_summary_and_returns_zero(tmp_path, monkeypatch, capsys):
    log = write_log(tmp_path)
    monkeypatch.setattr(sys, "argv", ["analyze", str(log)])
    assert acm.main() == 0
    out = capsys.readouterr().out
    assert out == json.dumps(expected_summary(), indent=2, sort_keys=True) + "\n"
    assert json.loads(out)["distributions"]["raw_json_bytes"] == {
        "count": 2,
        "min": 100.0,
        "max": 300.0,
        "total": 400.0,
        "mean": 200.0,
        "p50": 200.0,
        "p75": 250.0,
        "p90": 280.0,
        "p95": 290.0,
        "p99": 298.0,
    }


def test_main_writes_output_file_instead_of_printing(tmp_path, monkeypatch, capsys):
    log = write_log(tmp_path)
    out = tmp_path / "summary.json"
    monkeypatch.setattr(sys, "argv", ["analyze", str(log), "--output", str(out)])
    assert acm.main() == 0
    assert capsys.readouterr().out == ""
    assert out.read_text(encoding="utf-8") == json.dumps(expected_summary(), indent=2, sort_keys=True) + "\n"


def test_main_combines_several_logs(tmp_path, monkeypatch, capsys):
    first, second = tmp_path / "1.log", tmp_path / "2.log"
    first.write_text(record(rows=1) + "\n", encoding="utf-8")
    second.write_text(record(rows=4, ctgov_duplicate_rows=2) + "\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["analyze", str(first), str(second)])
    assert acm.main() == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["store_candidates"], summary["rows"], summary["ctgov_duplicate_rows"]) == (2, 5, 2)


def test_main_requires_a_log_argument(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["analyze"])
    with pytest.raises(SystemExit) as info:
        acm.main()
    assert info.value.code == 2
