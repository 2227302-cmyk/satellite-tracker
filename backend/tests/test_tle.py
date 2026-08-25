"""Tests for the TLE/GP data service (app.services.tle_service).

Parsing/validation/caching/lookup tests run fully offline against a fixed
fixture TLE (the standard Vallado SGP4 test case). This is a test fixture
only — never the application's live data source, which always comes from
CelesTrak at request time (see app/services/tle_service.py).

One additional test hits the real CelesTrak network endpoint to confirm the
fetch path actually works; it is skipped (not failed) if the network is
unavailable, since that's an environment condition rather than a code bug.
"""

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
import requests

from app.services import tle_service

# Standard Vallado SGP4 test satellite. Checksums verified independently
# before use (see development notes) — not a live/current TLE.
VALID_NAME = "TEST"
VALID_LINE1 = "1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753"
VALID_LINE2 = "2 00005  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413667"
VALID_RAW = f"{VALID_NAME}\n{VALID_LINE1}\n{VALID_LINE2}\n"

ISS_NAME = "ISS (ZARYA)"
ISS_LINE1 = "1 25544U 98067A   24025.51782528  .00016717  00000-0  30244-3 0  9999"
ISS_LINE2 = "2 25544  51.6416 339.8283 0006317  55.1236 105.7130 15.49560528435554"
TWO_SAT_RAW = f"{VALID_NAME}\n{VALID_LINE1}\n{VALID_LINE2}\n{ISS_NAME}\n{ISS_LINE1}\n{ISS_LINE2}\n"


# --- Parsing ------------------------------------------------------------------

def test_parse_valid_tle_returns_one_record():
    records = tle_service.parse_tle_text(VALID_RAW, source="test-fixture", fetched_at=datetime.now(timezone.utc))
    assert len(records) == 1
    record = records[0]
    assert record.name == VALID_NAME
    assert record.norad_id == 5
    assert record.classification == "U"
    assert record.line1 == VALID_LINE1
    assert record.line2 == VALID_LINE2


def test_parse_multiple_records():
    records = tle_service.parse_tle_text(TWO_SAT_RAW, source="test-fixture", fetched_at=datetime.now(timezone.utc))
    assert [r.norad_id for r in records] == [5, 25544]
    assert records[1].name == ISS_NAME


def test_epoch_conversion_matches_known_value():
    # Epoch field "00179.78495062" => year 2000, day-of-year 179.78495062
    # => June 27 2000 (day 179 of a leap year), 18:50:19.9... UTC
    records = tle_service.parse_tle_text(VALID_RAW, source="test-fixture", fetched_at=datetime.now(timezone.utc))
    epoch = records[0].epoch
    assert epoch.year == 2000
    assert epoch.month == 6
    assert epoch.day == 27
    assert epoch.hour == 18
    assert epoch.minute == 50


def test_parse_rejects_wrong_line_count():
    with pytest.raises(tle_service.TLEParseError, match="groups of 3 lines"):
        tle_service.parse_tle_text(f"{VALID_NAME}\n{VALID_LINE1}\n", source="bad", fetched_at=datetime.now(timezone.utc))


def test_parse_rejects_bad_checksum():
    corrupted_line1 = VALID_LINE1[:-1] + ("9" if VALID_LINE1[-1] != "9" else "8")
    raw = f"{VALID_NAME}\n{corrupted_line1}\n{VALID_LINE2}\n"
    with pytest.raises(tle_service.TLEParseError, match="Checksum failed"):
        tle_service.parse_tle_text(raw, source="bad", fetched_at=datetime.now(timezone.utc))


def test_parse_rejects_satellite_number_mismatch():
    mismatched_line2 = "2 00006  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413661"
    raw = f"{VALID_NAME}\n{VALID_LINE1}\n{mismatched_line2}\n"
    with pytest.raises(tle_service.TLEParseError, match="Satellite number mismatch"):
        tle_service.parse_tle_text(raw, source="bad", fetched_at=datetime.now(timezone.utc))


def test_parse_rejects_malformed_line_prefix():
    raw = f"{VALID_NAME}\nX {VALID_LINE1[2:]}\n{VALID_LINE2}\n"
    with pytest.raises(tle_service.TLEParseError, match="does not start with '1 '"):
        tle_service.parse_tle_text(raw, source="bad", fetched_at=datetime.now(timezone.utc))


def test_epoch_age_warns_on_stale_data(caplog):
    old_line1 = "1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753"
    raw = f"{VALID_NAME}\n{old_line1}\n{VALID_LINE2}\n"
    with caplog.at_level("WARNING"):
        tle_service.parse_tle_text(raw, source="test-fixture", fetched_at=datetime.now(timezone.utc))
    assert "accuracy may be degraded" in caplog.text


# --- Caching --------------------------------------------------------------------

@pytest.fixture()
def isolated_cache(tmp_path, monkeypatch):
    """Redirect the cache directory to a throwaway tmp_path for each test."""
    monkeypatch.setattr(tle_service, "CACHE_DIR", tmp_path)
    yield tmp_path


def test_cache_write_then_read_roundtrip(isolated_cache):
    fetched_at = datetime.now(timezone.utc)
    tle_service._write_cache("stations", VALID_RAW, fetched_at)

    cached = tle_service._read_cache("stations")
    assert cached is not None
    raw_text, cached_fetched_at = cached
    assert raw_text == VALID_RAW
    assert cached_fetched_at == fetched_at


def test_read_cache_returns_none_when_absent(isolated_cache):
    assert tle_service._read_cache("nonexistent-group") is None


def test_get_group_uses_fresh_cache_without_network_call(isolated_cache, monkeypatch):
    fetched_at = datetime.now(timezone.utc)
    tle_service._write_cache("stations", VALID_RAW, fetched_at)

    def fail_if_called(group):
        raise AssertionError("fetch_group_raw should not be called when cache is fresh")

    monkeypatch.setattr(tle_service, "fetch_group_raw", fail_if_called)

    records = tle_service.get_group(group="stations", max_age_hours=2.0)
    assert len(records) == 1
    assert records[0].norad_id == 5


def test_get_group_falls_back_to_stale_cache_on_fetch_failure(isolated_cache, monkeypatch):
    stale_fetched_at = datetime.now(timezone.utc) - timedelta(hours=100)
    tle_service._write_cache("stations", VALID_RAW, stale_fetched_at)

    def raise_fetch_error(group):
        raise tle_service.TLEFetchError("simulated network failure")

    monkeypatch.setattr(tle_service, "fetch_group_raw", raise_fetch_error)

    records = tle_service.get_group(group="stations", max_age_hours=2.0)
    assert len(records) == 1
    assert "stale cache" in records[0].source


def test_get_group_raises_when_fetch_fails_and_no_cache(isolated_cache, monkeypatch):
    def raise_fetch_error(group):
        raise tle_service.TLEFetchError("simulated network failure")

    monkeypatch.setattr(tle_service, "fetch_group_raw", raise_fetch_error)

    with pytest.raises(tle_service.TLEFetchError):
        tle_service.get_group(group="stations", max_age_hours=2.0)


# --- Fetch-failure backoff (avoids re-paying the network timeout on every call) -

def test_get_group_skips_network_on_repeat_call_after_recent_failure(isolated_cache, monkeypatch):
    stale_fetched_at = datetime.now(timezone.utc) - timedelta(hours=100)
    tle_service._write_cache("stations", VALID_RAW, stale_fetched_at)

    call_count = 0

    def raise_fetch_error(group):
        nonlocal call_count
        call_count += 1
        raise tle_service.TLEFetchError("simulated network failure")

    monkeypatch.setattr(tle_service, "fetch_group_raw", raise_fetch_error)

    first = tle_service.get_group(group="stations", max_age_hours=2.0)
    assert call_count == 1
    assert "stale cache" in first[0].source

    second = tle_service.get_group(group="stations", max_age_hours=2.0)
    assert call_count == 1  # no second network attempt — backoff kicked in
    assert "stale cache" in second[0].source


def test_get_group_raises_immediately_when_recently_failed_and_no_cache(isolated_cache, monkeypatch):
    call_count = 0

    def raise_fetch_error(group):
        nonlocal call_count
        call_count += 1
        raise tle_service.TLEFetchError("simulated network failure")

    monkeypatch.setattr(tle_service, "fetch_group_raw", raise_fetch_error)

    with pytest.raises(tle_service.TLEFetchError):
        tle_service.get_group(group="stations", max_age_hours=2.0)
    assert call_count == 1

    with pytest.raises(tle_service.TLEFetchError, match="backing off"):
        tle_service.get_group(group="stations", max_age_hours=2.0)
    assert call_count == 1  # still no second network attempt


def test_get_group_retries_network_after_backoff_window_elapses(isolated_cache, monkeypatch):
    tle_service._recent_fetch_failures["stations"] = datetime.now(timezone.utc) - timedelta(
        seconds=tle_service.FETCH_FAILURE_BACKOFF_SECONDS + 10
    )
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: VALID_RAW)

    records = tle_service.get_group(group="stations", max_age_hours=2.0)
    assert records[0].source == "celestrak:stations"  # fresh, not "(stale cache)" — network was actually tried


def test_get_group_force_refresh_bypasses_backoff(isolated_cache, monkeypatch):
    tle_service._recent_fetch_failures["stations"] = datetime.now(timezone.utc)  # "just failed"

    call_count = 0

    def working_fetch(group):
        nonlocal call_count
        call_count += 1
        return VALID_RAW

    monkeypatch.setattr(tle_service, "fetch_group_raw", working_fetch)

    records = tle_service.get_group(group="stations", max_age_hours=2.0, force_refresh=True)
    assert call_count == 1  # force_refresh still attempts the network despite the recent failure
    assert records[0].source == "celestrak:stations"


def test_get_group_concurrent_calls_only_fetch_network_once(isolated_cache, monkeypatch):
    """Regression test: found via real concurrent requests during Phase 10
    development (a satellite selection's parallel detail/position/parameters
    calls). Without a per-group lock, multiple threads can each pass the
    "not recently failed" check before any of them records a failure, so
    every one of them independently re-pays the full network timeout.
    """
    stale_fetched_at = datetime.now(timezone.utc) - timedelta(hours=100)
    tle_service._write_cache("stations", VALID_RAW, stale_fetched_at)

    call_count = 0
    count_lock = threading.Lock()

    def slow_failing_fetch(group):
        nonlocal call_count
        with count_lock:
            call_count += 1
        time.sleep(0.2)  # simulate a slow network call so the threads below actually overlap
        raise tle_service.TLEFetchError("simulated network failure")

    monkeypatch.setattr(tle_service, "fetch_group_raw", slow_failing_fetch)

    results = []
    results_lock = threading.Lock()

    def call_get_group():
        records = tle_service.get_group(group="stations", max_age_hours=2.0)
        with results_lock:
            results.append(records)

    threads = [threading.Thread(target=call_get_group) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert call_count == 1  # only ONE of the 5 concurrent callers actually hit the network
    assert len(results) == 5  # but all 5 still got a valid (stale-cache) result
    for records in results:
        assert "stale cache" in records[0].source


# --- Lookup ------------------------------------------------------------------

def test_get_satellite_by_norad_id(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: TWO_SAT_RAW)
    record = tle_service.get_satellite(25544, group="stations")
    assert record.name == ISS_NAME


def test_get_satellite_by_exact_name(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: TWO_SAT_RAW)
    record = tle_service.get_satellite("ISS (ZARYA)", group="stations")
    assert record.norad_id == 25544


def test_get_satellite_by_partial_name_case_insensitive(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: TWO_SAT_RAW)
    record = tle_service.get_satellite("zarya", group="stations")
    assert record.norad_id == 25544


def test_get_satellite_not_found_raises(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: VALID_RAW)
    with pytest.raises(tle_service.SatelliteNotFoundError):
        tle_service.get_satellite("Nonexistent Satellite Name", group="stations")


def test_get_satellite_unknown_norad_id_raises(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: VALID_RAW)
    with pytest.raises(tle_service.SatelliteNotFoundError):
        tle_service.get_satellite(99999, group="stations")


# --- Live network (skipped, not failed, if CelesTrak is unreachable) -----------

def test_live_fetch_from_celestrak_stations_group():
    try:
        raw = tle_service.fetch_group_raw("stations")
    except tle_service.TLEFetchError as exc:
        pytest.skip(f"CelesTrak unreachable in this environment: {exc}")

    records = tle_service.parse_tle_text(raw, source="celestrak:stations", fetched_at=datetime.now(timezone.utc))
    assert len(records) > 0
    norad_ids = {r.norad_id for r in records}
    assert 25544 in norad_ids  # ISS should always be in the "stations" group


# --- Phase 10: category classification and search -----------------------------

FAKE_CATEGORIES = {
    "test_category": {"label": "Test Category", "groups": ["group_a", "group_b"]},
}


@pytest.fixture()
def category_client(isolated_cache, monkeypatch):
    """Isolated cache + a fake two-group category, with group_a containing
    both TEST and ISS, and group_b containing only TEST again — set up
    specifically to exercise get_category()'s cross-group de-duplication.
    """
    monkeypatch.setattr(tle_service, "CATEGORIES", FAKE_CATEGORIES)

    def fake_fetch(group):
        if group == "group_a":
            return TWO_SAT_RAW  # TEST (NORAD 5) + ISS (NORAD 25544)
        if group == "group_b":
            return VALID_RAW  # TEST (NORAD 5) again — should be de-duplicated
        raise tle_service.TLEFetchError(f"no fixture data for group '{group}'")

    monkeypatch.setattr(tle_service, "fetch_group_raw", fake_fetch)


def test_get_category_merges_and_deduplicates_across_groups(category_client):
    records = tle_service.get_category("test_category")
    assert [r.norad_id for r in records] == [25544, 5]  # sorted by name: "ISS (ZARYA)" < "TEST"
    assert len(records) == 2  # NORAD 5 counted once despite appearing in both groups


def test_get_category_unknown_category_raises(category_client):
    with pytest.raises(tle_service.UnknownCategoryError, match="Unknown category"):
        tle_service.get_category("not_a_real_category")


def test_search_satellites_by_name_substring_within_category(category_client):
    results = tle_service.search_satellites("zarya", category="test_category")
    assert len(results) == 1
    assert results[0].norad_id == 25544


def test_search_satellites_by_norad_id(category_client):
    results = tle_service.search_satellites("5", category="test_category")
    assert len(results) == 1
    assert results[0].norad_id == 5


def test_search_satellites_empty_query_returns_all_up_to_limit(category_client):
    results = tle_service.search_satellites("", category="test_category", limit=1)
    assert len(results) == 1


def test_search_satellites_no_match_returns_empty_list(category_client):
    results = tle_service.search_satellites("nonexistent-satellite-xyz", category="test_category")
    assert results == []


def test_search_satellites_rejects_both_category_and_group(category_client):
    with pytest.raises(ValueError, match="either 'category' or 'group'"):
        tle_service.search_satellites("iss", category="test_category", group="group_a")


def test_search_satellites_defaults_to_search_default_group(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "SEARCH_DEFAULT_GROUP", "active")

    def fake_fetch(group):
        assert group == "active"
        return TWO_SAT_RAW

    monkeypatch.setattr(tle_service, "fetch_group_raw", fake_fetch)
    results = tle_service.search_satellites("zarya")
    assert len(results) == 1
    assert results[0].norad_id == 25544


# --- get_category resilience to a partially-failing underlying group -----------

def test_get_category_returns_partial_results_when_one_group_fails(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "CATEGORIES", FAKE_CATEGORIES)

    def flaky_fetch(group):
        if group == "group_a":
            return TWO_SAT_RAW  # succeeds: TEST + ISS
        raise tle_service.TLEFetchError(f"simulated network failure for '{group}'")

    monkeypatch.setattr(tle_service, "fetch_group_raw", flaky_fetch)

    records = tle_service.get_category("test_category")  # group_b will fail
    assert {r.norad_id for r in records} == {5, 25544}  # group_a's results still returned


def test_get_category_raises_only_when_every_group_fails(isolated_cache, monkeypatch):
    monkeypatch.setattr(tle_service, "CATEGORIES", FAKE_CATEGORIES)

    def always_fails(group):
        raise tle_service.TLEFetchError(f"simulated network failure for '{group}'")

    monkeypatch.setattr(tle_service, "fetch_group_raw", always_fails)

    with pytest.raises(tle_service.TLEFetchError, match="every underlying group failed"):
        tle_service.get_category("test_category")


def test_get_category_fetches_groups_concurrently_not_sequentially(isolated_cache, monkeypatch):
    """Regression test: found via a real ~42s wait for a 5-group category
    during Phase 10 development, when every group needed a fresh (slow)
    fetch. Three groups here, each simulated as taking 0.3s; sequential
    fetching would take >=0.9s total, concurrent fetching should take
    well under that (bounded by the single slowest group, not the sum).
    """
    three_group_categories = {
        "test_category": {"label": "Test Category", "groups": ["group_a", "group_b", "group_c"]},
    }
    monkeypatch.setattr(tle_service, "CATEGORIES", three_group_categories)

    def slow_fetch(group):
        time.sleep(0.3)
        return VALID_RAW

    monkeypatch.setattr(tle_service, "fetch_group_raw", slow_fetch)

    start = time.time()
    tle_service.get_category("test_category")
    elapsed = time.time() - start

    assert elapsed < 0.65  # well under 3 x 0.3s = 0.9s if this were sequential
