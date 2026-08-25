"""Shared pytest fixtures for the whole test suite."""

import pytest

from app.services import tle_service


@pytest.fixture(autouse=True)
def _reset_fetch_failure_backoff():
    """Reset tle_service's in-memory fetch-failure backoff state before each test.

    `_recent_fetch_failures` (see tle_service.py) is deliberately
    module-level, process-lifetime state — it tracks "did CelesTrak just
    fail for this group", not orbital data, so it isn't part of the
    per-test cache isolation (`isolated_cache`/`tmp_path`). Without this
    reset, one test simulating a fetch failure could make a later,
    unrelated test see a spurious backoff and skip its own network
    attempt/cache check.
    """
    tle_service._recent_fetch_failures.clear()
    yield
    tle_service._recent_fetch_failures.clear()
