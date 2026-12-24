"""Whole recorded searches must still give their recorded answers.

The recordings are not in the repository. Point `UE_MEANING_CORPUS` at a
directory with one sub-directory per case (see `meaning_replay.py` for what a
case holds) and, optionally, a `settings.json` beside them:

    {"env": {"FUSEKI_URL": "...", "...": "..."}}

whose values are the settings the API ran with when the cases were recorded.
The database address has to be the recorded one, because stored answers are
found by address. Without the variable every case test is skipped, so the
ordinary run is unaffected; the helper tests below always run.

The case tests also need the Git-ignored `vocabularies/crosswalks/` folder the
API reads, and skip without it.
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

meaning_replay = importlib.import_module("meaning_replay")

ROOT = Path(__file__).resolve().parents[1]
CORPUS = Path(os.environ["UE_MEANING_CORPUS"]) if os.environ.get("UE_MEANING_CORPUS") else None

# Replaying is much faster than the live sources, but a loaded machine can
# still push one source past its few seconds; these make time irrelevant.
WIDE_LIMITS = {
    "REGION_QUERY_TIME_BUDGET_SECONDS": "120",
    "CTGOV_QUERY_TIME_BUDGET_SECONDS": "120",
}


def _cases() -> list[str]:
    if CORPUS is None or not CORPUS.is_dir():
        return []
    return sorted(p.name for p in CORPUS.iterdir() if (p / "answers.json").is_file())


def _environment() -> dict[str, str]:
    env = dict(os.environ)
    settings = CORPUS / "settings.json"
    if settings.is_file():
        env.update(json.loads(settings.read_text(encoding="utf-8")).get("env", {}))
    env.update(WIDE_LIMITS)
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONHASHSEED"] = "0"
    return env


@pytest.mark.parametrize("case", _cases())
def test_recorded_search_gives_its_recorded_answers(case):
    if not (ROOT / "vocabularies" / "crosswalks").is_dir():
        pytest.skip("vocabularies/crosswalks/ is not present in this tree")
    done = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "meaning_replay.py"), str(CORPUS / case)],
        cwd=ROOT, env=_environment(), capture_output=True, text=True, timeout=600,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert report["missed"] == []
    assert report["different"] == []
    assert report["unused"] == []


def test_strip_removes_run_to_run_fields_at_any_depth():
    value = {"meta": {"elapsed_ms": 4, "total": 2}, "rows": [{"retrieved_at": "x", "id": 1}]}
    assert meaning_replay.strip(value) == {"meta": {"total": 2}, "rows": [{"id": 1}]}


def test_differing_names_each_place_two_answers_part():
    a = {"rows": [{"id": 1, "label": "a"}, {"id": 2}], "meta": {"total": 2}, "extra": 1}
    b = {"rows": [{"id": 1, "label": "b"}, {"id": 2}], "meta": {"total": "2"}}
    assert meaning_replay.differing(a, b) == [
        "/extra (only one side)", "/meta/total", "/rows[0]/label",
    ]
    assert meaning_replay.differing([1, 2], [1]) == [" (length 2 vs 1)"]
    assert meaning_replay.differing({"a": [1]}, {"a": [1]}) == []


def test_follow_up_finds_the_recorded_link_again_by_its_two_ends():
    graph = {"edges": [
        {"id": "e1", "source": "i:a", "target": "s:x", "detailToken": "t1"},
        {"id": "e2", "source": "i:b", "target": "s:x", "detailToken": "t2"},
    ]}
    params = {"state": "s:x", "edge_state": "s:x", "edge_intervention": "i:b"}
    path, sent = meaning_replay.follow_up("/graph/v2/edges/<id>/studies", params, graph)
    assert path == "/graph/v2/edges/e2/studies"
    assert sent == {**params, "edge_token": "t2"}
    assert "edge_token" not in params


def test_follow_up_leaves_an_ordinary_request_alone_and_refuses_a_lost_link():
    assert meaning_replay.follow_up("/query/v2", {"state": "s:x"}, None) == (
        "/query/v2", {"state": "s:x"},
    )
    with pytest.raises(LookupError):
        meaning_replay.follow_up(
            "/graph/v2/edges/<id>/studies",
            {"edge_state": "s:x", "edge_intervention": "i:z"},
            {"edges": [{"id": "e1", "source": "i:a", "target": "s:x", "detailToken": "t"}]},
        )
