"""GET /ready: thin transport over api.readiness.

Liveness stays on /health.  This route answers a different question: would a
request served by this process right now be answered from complete inputs?
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from api import readiness

logger = logging.getLogger(__name__)
router = APIRouter()
REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve(path: str) -> Path:
    # Registry paths are read relative to the repository by their consumers.
    # A path that came from a setting is used as given, as the consumers do.
    return REPO_ROOT / path if path in readiness.REPO_RELATIVE_PATHS else Path(path)


def _file_size(path: str) -> int | None:
    try:
        resolved = _resolve(path)
        return resolved.stat().st_size if resolved.is_file() else None
    except OSError:
        return None


def _read_text(path: str) -> str:
    return _resolve(path).read_text(encoding="utf-8")


def _run_query(query: str, timeout: float) -> dict:
    import requests

    from query_interventions import get_sparql_endpoint

    try:
        response = requests.post(
            get_sparql_endpoint(),
            # Same form as the repo's other callers, which pass milliseconds.
            # The client timeout below is the bound this check relies on.
            data={"query": query, "timeout": str(max(1, int(timeout * 1000)))},
            headers={"Accept": "application/sparql-results+json"},
            timeout=timeout + 0.5,
        )
        response.raise_for_status()
        return response.json()
    except requests.Timeout:
        raise TimeoutError from None


def _graphs() -> dict[str, str]:
    """The named graphs the query code reads, taken from where it names them."""
    import query_interventions as v1

    try:
        aea = v1._source_graph_uri("aea", v1.AEA_GRAPH_URI)
    except Exception:
        # sources.ttl is reported by the file checks; do not hide those.
        aea = v1.AEA_GRAPH_URI
    return {
        "taxonomy": v1.TAXONOMY_GRAPH_URI,
        "aea": aea,
        "who-ictrp": v1.WHO_ICTRP_GRAPH_URI,
    }


def _warm_up_check() -> readiness.Check:
    """Hold readiness until the background warm-up has settled.

    Early requests compete with the warm-up and can come back short, so traffic
    should not arrive before it ends. A failed or timed-out warm-up counts as
    settled: it is an optimisation and must not hold readiness forever.
    """
    from api.cache_warming import warm_up_status

    status = warm_up_status()
    reason = "timed_out" if status["timed_out"] else str(status["state"])
    return readiness.Check(
        "warm_up", readiness.PASS if status["settled"] else readiness.FAIL, reason
    )


def _evaluate() -> readiness.Report:
    report = readiness.evaluate(
        env=dict(os.environ),
        graphs=_graphs(),
        file_size=_file_size,
        read_text=_read_text,
        run_query=_run_query,
    )
    report = readiness.Report(report.checks + (_warm_up_check(),))
    if not report.ready:
        logger.warning(
            "Readiness failed: %s",
            ", ".join(f"{check.name}={check.reason}" for check in report.failures()),
        )
    return report


gate = readiness.ReadinessGate(_evaluate)


@router.get("/ready", include_in_schema=False)
async def ready() -> JSONResponse:
    """200 only when every readiness check passes; 503 otherwise."""
    report, cached = await gate.report()
    return JSONResponse(
        report.body(cached=cached),
        status_code=200 if report.ready else 503,
        headers={"Cache-Control": "no-store"},
    )
