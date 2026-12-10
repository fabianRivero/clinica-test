"""Pytest configuration for the backend test suite.

The default Django cache is shared state between tests: the login
throttle and the backup rate limits keep their counters there, and
Django does not clear the cache between tests. Without this, a test
would inherit the counters of the previous one and the outcome would
depend on the execution order (that is why the backup rate-limit tests
had to clear the cache by hand).

Clearing it between tests also makes the pre-existing rate-limit tests
order independent.
"""

import pytest
from django.core.cache import cache


@pytest.fixture(autouse=True)
def _clear_cache_between_tests():
    cache.clear()
    yield
    cache.clear()
