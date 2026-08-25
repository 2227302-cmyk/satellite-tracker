"""TLE/GP orbital data service: fetch from CelesTrak, parse, validate, cache, and look up satellites.

This module has no dependency on FastAPI or any web concern — it can be
imported and used directly from a Python shell or a test, per the project's
requirement that the orbital-mechanics layer stay independent of the web
interface.

Data flow:  CelesTrak (network) --fetch--> raw TLE text --parse+validate-->
            list[TLERecord] --cache--> data/cache/gp_<group>.tle
"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Optional, Union

import requests

from app.config import (
    CACHE_DIR,
    CACHE_MAX_AGE_HOURS,
    CATEGORIES,
    CELESTRAK_GP_URL,
    DEFAULT_GROUP,
    EPOCH_STALE_WARNING_DAYS,
    FETCH_FAILURE_BACKOFF_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    SEARCH_DEFAULT_GROUP,
)
from app.models.satellite import TLERecord
from app.utils.time_utils import days_since, tle_epoch_to_datetime, utc_now

logger = logging.getLogger(__name__)


# --- Errors -----------------------------------------------------------------
# Distinct exception types so callers (and later, FastAPI error handlers) can
# tell "the network/CelesTrak failed" apart from "the data we got back was
# malformed" apart from "the satellite just isn't in this data set".

class TLEFetchError(RuntimeError):
    """Raised when orbital data cannot be obtained from CelesTrak and no usable cache exists."""


class TLEParseError(ValueError):
    """Raised when a TLE/GP record is syntactically invalid (bad checksum, wrong format, etc.)."""


class SatelliteNotFoundError(LookupError):
    """Raised when a requested satellite cannot be found in the loaded orbital data."""


class UnknownCategoryError(ValueError):
    """Raised when a requested satellite category isn't one of app.config.CATEGORIES' keys."""


# --- Parsing and validation ---------------------------------------------------

def _checksum_ok(line: str) -> bool:
    """Verify a TLE line's checksum (column 69): sum of digits mod 10, '-' counts as 1."""
    if len(line) < 69 or not line[68].isdigit():
        return False
    body, expected = line[:68], int(line[68])
    total = sum(int(ch) for ch in body if ch.isdigit()) + body.count("-")
    return total % 10 == expected


def _validate_tle_pair(name: str, line1: str, line2: str) -> None:
    if not name:
        raise TLEParseError("TLE record is missing a satellite name.")
    if not line1.startswith("1 "):
        raise TLEParseError(f"Line 1 for '{name}' does not start with '1 ': {line1!r}")
    if not line2.startswith("2 "):
        raise TLEParseError(f"Line 2 for '{name}' does not start with '2 ': {line2!r}")
    if len(line1) < 69 or len(line2) < 69:
        raise TLEParseError(f"TLE lines for '{name}' are shorter than the required 69 characters.")
    if line1[2:7] != line2[2:7]:
        raise TLEParseError(
            f"Satellite number mismatch for '{name}': line 1 has {line1[2:7]!r}, line 2 has {line2[2:7]!r}."
        )
    if not _checksum_ok(line1):
        raise TLEParseError(f"Checksum failed for line 1 of '{name}'.")
    if not _checksum_ok(line2):
        raise TLEParseError(f"Checksum failed for line 2 of '{name}'.")


def parse_tle_text(raw_text: str, source: str, fetched_at: datetime) -> list[TLERecord]:
    """Parse a block of 3-line TLE records (name, line1, line2) into TLERecord objects.

    Raises TLEParseError if the text isn't a clean multiple of 3 non-blank
    lines, or if any individual record fails validation.
    """
    lines = [line for line in raw_text.splitlines() if line.strip() != ""]
    if len(lines) % 3 != 0:
        raise TLEParseError(
            f"Malformed TLE data from '{source}': expected groups of 3 lines "
            f"(name, line 1, line 2), got {len(lines)} non-blank lines."
        )

    records: list[TLERecord] = []
    for i in range(0, len(lines), 3):
        name = lines[i].strip()
        line1 = lines[i + 1].rstrip()
        line2 = lines[i + 2].rstrip()
        _validate_tle_pair(name, line1, line2)

        norad_id = int(line1[2:7])
        classification = line1[7]
        epoch = tle_epoch_to_datetime(line1)

        age_days = days_since(epoch)
        if age_days > EPOCH_STALE_WARNING_DAYS:
            logger.warning(
                "TLE for '%s' (NORAD %d) has epoch %s (%.1f days old) — "
                "SGP4 accuracy may be degraded this far from epoch.",
                name, norad_id, epoch.isoformat(), age_days,
            )

        records.append(TLERecord(
            name=name,
            norad_id=norad_id,
            classification=classification,
            line1=line1,
            line2=line2,
            epoch=epoch,
            fetched_at=fetched_at,
            source=source,
        ))

    return records


# --- CelesTrak fetching -------------------------------------------------------

def fetch_group_raw(group: str) -> str:
    """Fetch raw TLE text for a CelesTrak satellite group (e.g. 'stations', 'active')."""
    try:
        response = requests.get(
            CELESTRAK_GP_URL,
            params={"GROUP": group, "FORMAT": "tle"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        raise TLEFetchError(f"Failed to fetch group '{group}' from CelesTrak: {exc}") from exc

    text = response.text.strip()
    if not text or "No GP data found" in text:
        raise TLEFetchError(f"CelesTrak returned no data for group '{group}'.")
    return text


def fetch_by_catnr_raw(norad_id: int) -> str:
    """Fetch raw TLE text for a single satellite by NORAD catalog number."""
    try:
        response = requests.get(
            CELESTRAK_GP_URL,
            params={"CATNR": norad_id, "FORMAT": "tle"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        raise TLEFetchError(f"Failed to fetch NORAD ID {norad_id} from CelesTrak: {exc}") from exc

    text = response.text.strip()
    if not text or "No GP data found" in text:
        raise TLEFetchError(f"CelesTrak returned no data for NORAD ID {norad_id}.")
    return text


# --- Local disk cache ----------------------------------------------------------
# Each group is cached as a raw .tle text file plus a .meta.json sidecar
# recording when it was fetched. Keeping the raw text (rather than only the
# parsed records) means re-parsing logic changes don't require re-fetching.

def _cache_paths(group: str) -> tuple[Path, Path]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_group = group.replace("/", "_")
    return CACHE_DIR / f"gp_{safe_group}.tle", CACHE_DIR / f"gp_{safe_group}.meta.json"


def _read_cache(group: str) -> Optional[tuple[str, datetime]]:
    data_path, meta_path = _cache_paths(group)
    if not data_path.exists() or not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        fetched_at = datetime.fromisoformat(meta["fetched_at"])
        raw_text = data_path.read_text(encoding="utf-8")
    except (json.JSONDecodeError, KeyError, ValueError, OSError):
        logger.warning("Cache for group '%s' is corrupted; ignoring it.", group)
        return None
    return raw_text, fetched_at


def _write_cache(group: str, raw_text: str, fetched_at: datetime) -> None:
    data_path, meta_path = _cache_paths(group)
    data_path.write_text(raw_text, encoding="utf-8")
    meta_path.write_text(
        json.dumps({"group": group, "fetched_at": fetched_at.isoformat()}),
        encoding="utf-8",
    )


# --- Fetch-failure backoff -----------------------------------------------------
# In-memory only (per process, resets on restart) — deliberately not
# persisted like the TLE cache itself, since it's tracking "is the network
# currently down", not orbital data. See FETCH_FAILURE_BACKOFF_SECONDS in
# config.py for why this exists.
_recent_fetch_failures: dict[str, datetime] = {}


def _recently_failed(group: str) -> bool:
    last_failure = _recent_fetch_failures.get(group)
    if last_failure is None:
        return False
    return (utc_now() - last_failure).total_seconds() < FETCH_FAILURE_BACKOFF_SECONDS


def _record_fetch_failure(group: str) -> None:
    _recent_fetch_failures[group] = utc_now()


def _record_fetch_success(group: str) -> None:
    _recent_fetch_failures.pop(group, None)


# --- Per-group locking -----------------------------------------------------------
# FastAPI runs sync endpoint functions in a thread pool, so concurrent
# requests for the same group (e.g. a single satellite selection's
# parallel detail/position/parameters calls) are a real scenario, not a
# hypothetical — confirmed during Phase 10 development: without this lock,
# several concurrent callers can each pass the "not recently failed" check
# (see _recently_failed above) before any of them has finished recording a
# failure, so they all independently re-pay the full network timeout
# instead of one paying it and the rest reusing that result.
_group_locks: dict[str, threading.Lock] = {}
_group_locks_guard = threading.Lock()


def _lock_for_group(group: str) -> threading.Lock:
    with _group_locks_guard:
        if group not in _group_locks:
            _group_locks[group] = threading.Lock()
        return _group_locks[group]


# --- Public interface ----------------------------------------------------------

def get_group(
    group: str = DEFAULT_GROUP,
    max_age_hours: float = CACHE_MAX_AGE_HOURS,
    force_refresh: bool = False,
) -> list[TLERecord]:
    """Get all satellites in a CelesTrak group, using a fresh cache if available.

    Behavior:
    - If a cache exists and is younger than `max_age_hours`, use it (no network call).
    - Otherwise, try to fetch fresh data from CelesTrak and cache it.
    - If the fetch fails and a cache exists (even if stale), fall back to it
      with a warning rather than failing outright — a stale-but-usable
      satellite list is better than none for an educational tool.
    - If the fetch fails and there is no cache at all, raise TLEFetchError.
    - If a fetch for this group failed within the last
      FETCH_FAILURE_BACKOFF_SECONDS, skip the network attempt entirely
      this time and go straight to the stale-cache fallback (or raise
      immediately if there's no cache) — a stale cache's fetched_at
      timestamp is never refreshed by the fallback path, so without this,
      every call made during an outage would otherwise re-pay the full
      network timeout, and a single satellite selection in the frontend
      triggers several such calls.
    - Concurrent calls for the *same* group (e.g. that same selection's
      parallel detail/position/parameters requests) are serialized via a
      per-group lock, so only one of them actually attempts the network or
      records a failure — the rest wait for it and reuse that outcome,
      rather than each independently re-attempting and re-timing-out.
    """
    cached = None if force_refresh else _read_cache(group)

    if cached is not None:
        raw_text, fetched_at = cached
        age_hours = (utc_now() - fetched_at).total_seconds() / 3600
        if age_hours <= max_age_hours:
            logger.info("Using cached GP data for group '%s' (%.1f h old).", group, age_hours)
            return parse_tle_text(raw_text, source=f"celestrak:{group}", fetched_at=fetched_at)
        logger.info("Cache for group '%s' is %.1f h old (> %.1f h limit); refreshing.", group, age_hours, max_age_hours)

    with _lock_for_group(group):
        # Re-check: while we were waiting for this lock, another thread may
        # have already refreshed the cache or recorded a failure for us.
        cached = None if force_refresh else _read_cache(group)
        if cached is not None:
            raw_text, fetched_at = cached
            age_hours = (utc_now() - fetched_at).total_seconds() / 3600
            if age_hours <= max_age_hours:
                logger.info(
                    "Using GP data for group '%s' refreshed by a concurrent request moments ago.", group
                )
                return parse_tle_text(raw_text, source=f"celestrak:{group}", fetched_at=fetched_at)

        if not force_refresh and _recently_failed(group):
            if cached is not None:
                raw_text, fetched_at = cached
                logger.info(
                    "Skipping network for group '%s' (failed recently, backing off); using stale cache.", group
                )
                return parse_tle_text(raw_text, source=f"celestrak:{group} (stale cache)", fetched_at=fetched_at)
            raise TLEFetchError(
                f"Group '{group}' failed to fetch recently and no cache is available; "
                f"backing off from retrying CelesTrak for {FETCH_FAILURE_BACKOFF_SECONDS:.0f}s."
            )

        try:
            raw_text = fetch_group_raw(group)
            fetched_at = utc_now()
            _write_cache(group, raw_text, fetched_at)
            _record_fetch_success(group)
            return parse_tle_text(raw_text, source=f"celestrak:{group}", fetched_at=fetched_at)
        except TLEFetchError:
            _record_fetch_failure(group)
            if cached is not None:
                raw_text, fetched_at = cached
                logger.warning(
                    "CelesTrak unreachable; falling back to cached data for group '%s' fetched %.1f h ago.",
                    group, (utc_now() - fetched_at).total_seconds() / 3600,
                )
                return parse_tle_text(raw_text, source=f"celestrak:{group} (stale cache)", fetched_at=fetched_at)
            raise


def get_satellite(
    identifier: Union[str, int],
    group: str = DEFAULT_GROUP,
    max_age_hours: float = CACHE_MAX_AGE_HOURS,
    force_refresh: bool = False,
) -> TLERecord:
    """Look up a single satellite by NORAD ID or by (exact, then partial) name match.

    Example:
        get_satellite(25544)            # by NORAD ID
        get_satellite("ISS (ZARYA)")    # exact name
        get_satellite("zarya")          # case-insensitive partial name match
    """
    records = get_group(group=group, max_age_hours=max_age_hours, force_refresh=force_refresh)

    is_numeric_id = isinstance(identifier, int) or (isinstance(identifier, str) and identifier.strip().isdigit())
    if is_numeric_id:
        norad_id = int(identifier)
        for record in records:
            if record.norad_id == norad_id:
                return record
        raise SatelliteNotFoundError(f"No satellite with NORAD ID {norad_id} found in group '{group}'.")

    needle = str(identifier).strip().upper()
    for record in records:
        if record.name.strip().upper() == needle:
            return record
    for record in records:
        if needle in record.name.strip().upper():
            return record

    raise SatelliteNotFoundError(f"No satellite matching '{identifier}' found in group '{group}'.")


def get_category(
    category: str,
    max_age_hours: float = CACHE_MAX_AGE_HOURS,
    force_refresh: bool = False,
) -> list[TLERecord]:
    """Get all satellites in an app-level category (see app.config.CATEGORIES).

    A category may span multiple underlying CelesTrak groups (e.g.
    "communications"); this fetches each one via get_group() — so each
    individually benefits from the same caching/stale-data-fallback
    behavior — and merges the results, de-duplicating by NORAD ID (keeping
    the first occurrence) in case a satellite happens to appear in more
    than one of a category's underlying groups.

    If one underlying group fails to fetch (no cache and CelesTrak
    unreachable) while others succeed, this logs a warning and returns the
    satellites from the groups that DID succeed, rather than discarding
    everything — the same "partial data beats none" philosophy get_group()
    already applies to a single group's stale-cache fallback. Only if
    every underlying group fails does this raise TLEFetchError, naming
    which groups failed.

    Groups are fetched concurrently (not one at a time): a category like
    "communications" spans 5 groups, and if every one of them needs a
    fresh network attempt (e.g. a cold cache during an outage), fetching
    them sequentially would mean paying the full network timeout up to 5
    times in a row — confirmed during Phase 10 development to take 40+
    seconds that way. get_group() already serializes concurrent requests
    for the *same* group via its own per-group lock, so fetching different
    groups of one category in parallel here doesn't fight that — it
    composes with it, bounding this function's worst case at roughly one
    network timeout total instead of one per group.

    Raises UnknownCategoryError for a category not in app.config.CATEGORIES.
    """
    if category not in CATEGORIES:
        raise UnknownCategoryError(
            f"Unknown category '{category}'. Valid categories: {sorted(CATEGORIES)}."
        )

    groups = CATEGORIES[category]["groups"]
    seen_norad_ids: set[int] = set()
    merged: list[TLERecord] = []
    failed_groups: list[str] = []

    with ThreadPoolExecutor(max_workers=len(groups)) as executor:
        future_to_group = {
            executor.submit(get_group, group=group, max_age_hours=max_age_hours, force_refresh=force_refresh): group
            for group in groups
        }
        for future in future_to_group:
            group = future_to_group[future]
            try:
                records = future.result()
            except TLEFetchError as exc:
                logger.warning(
                    "Category '%s': could not fetch underlying group '%s' (%s); "
                    "continuing with its other group(s).",
                    category, group, exc,
                )
                failed_groups.append(group)
                continue

            for record in records:
                if record.norad_id not in seen_norad_ids:
                    seen_norad_ids.add(record.norad_id)
                    merged.append(record)

    if not merged and failed_groups:
        raise TLEFetchError(
            f"Could not fetch category '{category}': every underlying group failed "
            f"({', '.join(failed_groups)})."
        )

    merged.sort(key=lambda record: record.name)
    return merged


def search_satellites(
    query: str,
    category: Optional[str] = None,
    group: Optional[str] = None,
    limit: int = 50,
    max_age_hours: float = CACHE_MAX_AGE_HOURS,
) -> list[TLERecord]:
    """Case-insensitive search by name substring or NORAD ID, within a scope.

    Scope is exactly one of:
    - `category`: search within an app-level category (get_category()).
    - `group`: search within one raw CelesTrak group (get_group()).
    - neither: search within SEARCH_DEFAULT_GROUP ("active" — CelesTrak's
      broad catalog of all currently tracked active satellites), the
      sensible default for "search everything".

    An empty query returns the first `limit` records in the scope
    unfiltered (useful for "browse this category" without a search term).
    """
    if category is not None and group is not None:
        raise ValueError("Specify either 'category' or 'group', not both.")

    if category is not None:
        candidates = get_category(category, max_age_hours=max_age_hours)
    else:
        candidates = get_group(group=group or SEARCH_DEFAULT_GROUP, max_age_hours=max_age_hours)

    needle = query.strip().upper()
    if not needle:
        return candidates[:limit]

    if needle.isdigit():
        matches = [record for record in candidates if str(record.norad_id) == needle]
    else:
        matches = [record for record in candidates if needle in record.name.upper()]

    return matches[:limit]
