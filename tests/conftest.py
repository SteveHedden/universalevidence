import os

import pytest

from api.query_cache import query_result_cache


@pytest.fixture(autouse=True)
def reset_query_result_cache():
    query_result_cache.clear()
    yield
    query_result_cache.clear()


def pytest_collection_modifyitems(config, items):
    """Apply tests/data_skips.py (data not in the repository) and tests/known_failures.py (strict xfail ratchet).

    Data-dependent tests are opt-in (UE_TEST_DATA=1, or `make check-data`) rather than keyed on
    whether a file happens to exist, so the default run gives the same result on every machine.
    """
    from data_skips import DATA_SKIPS
    from known_failures import KNOWN_FAILURES

    with_data = os.environ.get("UE_TEST_DATA") == "1"
    for item in items:
        asset = DATA_SKIPS.get(item.nodeid)
        if asset and not with_data:
            item.add_marker(pytest.mark.skip(
                reason=f"needs data kept outside the repository ({asset}); opt in with UE_TEST_DATA=1"))
        known = KNOWN_FAILURES.get(item.nodeid)
        if known:
            category, reason = known
            item.add_marker(pytest.mark.xfail(strict=True, reason=f"[{category}] {reason}"))
