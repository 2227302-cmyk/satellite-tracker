# Data Directory

This directory is a **cache location**, not a data source.

Orbital data (TLE/GP element sets) for this project is fetched live from
[CelesTrak](https://celestrak.org/) at request time by `backend/app/services/tle_service.py`
(implemented in Phase 2). Nothing under this directory is committed to version
control except this file — see `.gitignore`.

## Why no data is checked into Git

TLE (Two-Line Element) data describes a satellite's orbit at a specific
**epoch** (reference time). The accuracy of SGP4 propagation degrades as the
requested time moves away from that epoch — typically becoming unreliable
after a few days to a couple of weeks, depending on the satellite's orbit and
atmospheric drag. Committing a fixed TLE file to the repository would silently
go stale and produce misleading results. Instead, the TLE service will:

1. Fetch current data from CelesTrak on request.
2. Cache it here temporarily with a recorded fetch timestamp.
3. Re-fetch when the cache is older than a configurable threshold.
4. Fail loudly (not silently) if fresh data cannot be obtained and no
   reasonably recent cache exists.

This directory exists so the cache has a predictable place to live once that
service is implemented.
