from pathlib import Path

import pytest

from api.query_cache import query_result_cache


@pytest.fixture(autouse=True)
def reset_query_result_cache():
    query_result_cache.clear()
    yield
    query_result_cache.clear()


_ROOT = Path(__file__).resolve().parents[1]


def pytest_collection_modifyitems(config, items):
    """Apply tests/data_skips.py (missing data) and tests/known_failures.py (strict xfail ratchet)."""
    from data_skips import DATA_SKIPS
    from known_failures import KNOWN_FAILURES

    for item in items:
        asset = DATA_SKIPS.get(item.nodeid)
        if asset and not (_ROOT / asset).exists():
            item.add_marker(pytest.mark.skip(
                reason=f"requires {asset}, which is gitignored and absent from this checkout"))
        known = KNOWN_FAILURES.get(item.nodeid)
        if known:
            category, reason = known
            item.add_marker(pytest.mark.xfail(strict=True, reason=f"[{category}] {reason}"))
