"""Replay one recorded search with no network and say how its answers differ.

    PYTHONPATH=. PYTHONHASHSEED=0 python tests/meaning_replay.py <case directory>

A case directory holds `answers.json` (the requests that were made to the API
and the answers it gave) and `http/` (every answer the API itself received from
the database and the registries while producing them, in the form
`replay_layer` stores). This script makes the same requests to the API in this
source tree, with `replay_layer` answering everything the API sends out, and
prints one line of JSON:

    {"statuses": [...], "missed": [...], "unused": [...], "different": [...]}

`missed` lists outbound requests that had no stored answer, `unused` stored
answers nothing asked for, and `different` the places where an answer is not
the recorded one, with fields that change on every run set aside. All three
empty means the tree gives the recorded answers.

It runs as its own process on purpose: the API keeps caches and reads its
settings when it is imported, so each case needs a fresh interpreter. The
ordering seed is pinned by the caller because some of the API's database
questions are worded in set order.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import pytest
import replay_layer

# Fields that differ between two runs of the same search.
VOLATILE = frozenset({
    "interpretation_seconds", "retrieved_at", "detailToken", "source_timings_ms",
    "cache_status", "elapsed_ms", "duration_ms", "generated_at", "timings",
})


def strip(value):
    """The value without the fields that change on every run."""
    if isinstance(value, dict):
        return {k: strip(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [strip(v) for v in value]
    return value


def differing(a, b, path: str = "") -> list[str]:
    """Paths at which two JSON values differ."""
    if type(a) is not type(b):
        return [path or "/"]
    if isinstance(a, dict):
        out: list[str] = []
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                out.append(f"{path}/{key} (only one side)")
            else:
                out += differing(a[key], b[key], f"{path}/{key}")
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path} (length {len(a)} vs {len(b)})"]
        out = []
        for index, (x, y) in enumerate(zip(a, b)):
            out += differing(x, y, f"{path}[{index}]")
        return out
    return [] if a == b else [path]


def follow_up(path: str, params: dict, previous_body) -> tuple[str, dict]:
    """Fill in a recorded follow-up request from the answer before it.

    A request for the studies behind one graph link needs that link's id and a
    signed token. Neither is stored, because the token is a credential made
    for one run, so the recorded path says `<id>` and the link is found again
    by its two ends.
    """
    if "<id>" not in path:
        return path, params
    for edge in (previous_body or {}).get("edges", []):
        if (edge.get("target") == params.get("edge_state")
                and edge.get("source") == params.get("edge_intervention")
                and edge.get("detailToken")):
            return path.replace("<id>", edge["id"]), {**params, "edge_token": edge["detailToken"]}
    raise LookupError("the recorded link is not in the replayed graph answer")


async def _drive(app, recorded: list[dict]) -> list[dict]:
    answers: list[dict] = []
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for entry in recorded:
            previous = answers[-1]["body"] if answers else None
            path, params = follow_up(entry["path"], entry["params"], previous)
            response = await client.get(path, params=params, timeout=180)
            answers.append({"path": entry["path"], "params": entry["params"],
                            "status": response.status_code, "body": response.json()})
        await asyncio.sleep(1)  # let work the API started after answering finish
    return answers


def replay(case: Path) -> dict:
    recorded = json.loads((case / "answers.json").read_text(encoding="utf-8"))
    monkeypatch = pytest.MonkeyPatch()
    layer = replay_layer.install(monkeypatch, case / "http")
    try:
        from api.main import app  # imported late: it reads its settings on import

        answers = asyncio.run(_drive(app, recorded))
    finally:
        monkeypatch.undo()
    return {
        "statuses": [answer["status"] for answer in answers],
        "missed": sorted({f"{key['method']} {key['url']}" for key in layer.missed}),
        "unused": layer.unused(),
        "different": differing(strip(recorded), strip(answers)),
    }


if __name__ == "__main__":
    # A made-up value: link tokens only have to be consistent within one run.
    os.environ.setdefault("GRAPH_EDGE_TOKEN_SECRET", "made-up-value-for-replay-only")
    print(json.dumps(replay(Path(sys.argv[1])), sort_keys=True))
