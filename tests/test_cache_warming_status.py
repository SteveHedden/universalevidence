from __future__ import annotations

import asyncio
import sys

import pytest

import api.cache_warming as cache_warming


@pytest.fixture
def warm(monkeypatch):
    """Fresh warm-up state, a fake clock, and no Fuseki or registry calls."""
    clock = [1000.0]
    monkeypatch.setattr(cache_warming.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cache_warming, "_PROCESS_STARTED", clock[0])
    monkeypatch.setattr(cache_warming, "WARM_MAX_WAIT_SECONDS", 120.0)
    monkeypatch.setattr(cache_warming, "WARM_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(
        cache_warming,
        "_WARM_STATE",
        {"state": "pending", "changed_at": 0.0, "started_monotonic": None},
    )
    monkeypatch.setattr(cache_warming, "ui_default_axes", lambda: [{"state": "s"}])
    monkeypatch.setattr(cache_warming, "top_level_axes", lambda: [])
    monkeypatch.setattr(
        sys.modules["query_interventions"], "sparql_select", lambda _query: []
    )
    return clock


def test_warm_up_reports_pending_then_started_then_complete(warm, monkeypatch):
    seen: list[dict] = []

    async def query(_axes):
        seen.append(cache_warming.warm_up_status())

    monkeypatch.setattr(cache_warming, "_cached_query_axes", query)

    before = cache_warming.warm_up_status()
    asyncio.run(cache_warming.warm_common_queries())
    after = cache_warming.warm_up_status()

    assert (before["state"], before["settled"]) == ("pending", False)
    assert [(s["state"], s["settled"]) for s in seen] == [("started", False)]
    assert (after["state"], after["settled"], after["timed_out"]) == (
        "complete",
        True,
        False,
    )
    assert after["changed_at"] > 0


def test_single_query_failures_do_not_fail_the_warm_up(warm, monkeypatch):
    async def query(_axes):
        raise RuntimeError("registry down")

    monkeypatch.setattr(cache_warming, "_cached_query_axes", query)

    asyncio.run(cache_warming.warm_common_queries())

    assert cache_warming.warm_up_status()["state"] == "complete"


def test_warm_list_failure_settles_as_failed(warm, monkeypatch):
    def unavailable(_query):
        raise RuntimeError("Fuseki not ready")

    monkeypatch.setattr(
        sys.modules["query_interventions"], "sparql_select", unavailable
    )

    asyncio.run(cache_warming.warm_common_queries())

    status = cache_warming.warm_up_status()
    assert (status["state"], status["settled"]) == ("failed", True)


def test_cancelled_warm_up_settles_as_failed(warm, monkeypatch):
    async def query(_axes):
        raise asyncio.CancelledError

    monkeypatch.setattr(cache_warming, "_cached_query_axes", query)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(cache_warming.warm_common_queries())

    assert cache_warming.warm_up_status()["state"] == "failed"


def test_warm_up_that_never_starts_settles_after_the_bound(warm):
    warm[0] += 119.0
    assert cache_warming.warm_up_status()["settled"] is False

    warm[0] += 1.0
    status = cache_warming.warm_up_status()
    assert (status["state"], status["timed_out"], status["settled"]) == (
        "pending",
        True,
        True,
    )


def test_slow_warm_up_settles_after_the_bound_counted_from_its_start(
    warm, monkeypatch
):
    during: list[dict] = []

    async def query(_axes):
        warm[0] += 119.0
        during.append(cache_warming.warm_up_status())
        warm[0] += 1.0
        during.append(cache_warming.warm_up_status())

    monkeypatch.setattr(cache_warming, "_cached_query_axes", query)
    warm[0] += 60.0  # start-up time before the warm-up began does not count

    asyncio.run(cache_warming.warm_common_queries())

    assert [(s["state"], s["settled"]) for s in during] == [
        ("started", False),
        ("started", True),
    ]
    assert during[1]["timed_out"] is True
    final = cache_warming.warm_up_status()
    assert (final["state"], final["timed_out"]) == ("complete", False)
