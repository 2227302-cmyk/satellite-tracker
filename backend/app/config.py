"""Central configuration for the satellite-tracker backend.

Values here are deliberately plain module-level constants rather than a
settings framework — the project has no secrets to manage. The handful of
values that genuinely differ between local development and a deployed
environment (CORS origins) are read from environment variables, with
defaults that work out of the box locally; nothing here requires a secret
or API key.
"""

import os
from pathlib import Path

# backend/app/config.py -> parents[0]=app, [1]=backend, [2]=satellite-tracker root
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
FRONTEND_DIR = BASE_DIR / "frontend"

# In production, the frontend is served by this same FastAPI app (see
# app/main.py's StaticFiles mount) at the same origin as the API, so no
# cross-origin request is ever made and CORS is irrelevant. This variable
# only matters for the *alternative* local-dev workflow of serving the
# frontend from a separate static server on a different port (see
# frontend/js/api.js) or for a custom deployment that splits the two.
# Comma-separated list of allowed origins, or "*" for any (the default —
# fine for this project since it has no auth/cookies to protect; tighten
# via the CORS_ALLOWED_ORIGINS env var if you deploy the frontend
# separately from the API and want to restrict it).
_cors_env = os.environ.get("CORS_ALLOWED_ORIGINS", "*").strip()
CORS_ALLOWED_ORIGINS = ["*"] if _cors_env == "*" else [origin.strip() for origin in _cors_env.split(",") if origin.strip()]

# CelesTrak's GP (General Perturbations) data endpoint. FORMAT=tle returns
# classic 3-line (name, line 1, line 2) records, which both `sgp4` and
# `skyfield` accept directly.
CELESTRAK_GP_URL = "https://celestrak.org/NORAD/elements/gp.php"

# CelesTrak satellite "GROUP" to use when none is specified. "stations"
# includes the ISS and other crewed/space-station objects.
DEFAULT_GROUP = "stations"

# How long a cached group fetch is considered fresh before we try to
# re-fetch from CelesTrak. This is independent of TLE epoch age (see
# EPOCH_STALE_WARNING_DAYS below) — it just controls how often we hit
# the network.
CACHE_MAX_AGE_HOURS = 2.0

# If a TLE's epoch is older than this many days when it's loaded, log a
# warning that SGP4 accuracy may be degraded. This does not block usage —
# it's informational, matching the project's requirement to explain (not
# hide) orbital-data limitations.
EPOCH_STALE_WARNING_DAYS = 14.0

REQUEST_TIMEOUT_SECONDS = 10

# If a fetch for a group fails (CelesTrak unreachable), skip re-attempting
# the network for that same group for this many seconds — instead going
# straight to the stale-cache fallback (or raising immediately if there's
# no cache at all). Without this, a stale cache's timestamp never gets
# refreshed by the fallback path, so every single call for that group
# during an outage would otherwise re-pay the full REQUEST_TIMEOUT_SECONDS
# connection timeout — and one satellite selection in the frontend makes
# several separate calls (detail, position, parameters, orbit, ground
# track), so those penalties compound badly. Found via a real CelesTrak
# outage during Phase 10 development, not a hypothetical.
FETCH_FAILURE_BACKOFF_SECONDS = 60.0

# --- Phase 7: API defaults ---
# Applied by the /orbit and /ground-track endpoints when the caller doesn't
# specify a duration/step explicitly. 90 minutes is roughly one ISS orbit.
DEFAULT_ORBIT_DURATION_MINUTES = 90.0
DEFAULT_ORBIT_STEP_SECONDS = 60.0

# --- Phase 10: satellite category classification ---
#
# CelesTrak organizes satellites into many fine-grained GP groups (see
# https://celestrak.org/NORAD/elements/ — confirmed against the live site,
# not guessed) rather than this project's seven user-facing categories
# directly, so this maps each app-level category to one or more underlying
# CelesTrak groups. This is the single place that mapping lives: the API
# and frontend both derive the category list from this dict (via
# GET /api/categories) rather than hard-coding category names or CelesTrak
# group strings anywhere else — see app.services.tle_service.get_category()
# and app.api.satellites for how it's used.
#
# Where a CelesTrak group already exactly matches a category ("stations",
# "weather", "cubesat", and "gnss" for navigation, which CelesTrak itself
# already defines as the combined GPS/GLONASS/Galileo/BeiDou/SBAS group),
# it's used directly. Where CelesTrak splits a category across many
# operator- or constellation-specific groups (there is no single
# "communications" group), a representative subset of the largest/most
# relevant groups is listed instead — documented here as NOT exhaustive of
# every satellite that could reasonably belong to that category.
CATEGORIES = {
    "space_stations": {
        "label": "Space Stations",
        "groups": ["stations"],
    },
    "weather": {
        "label": "Weather",
        "groups": ["weather"],
    },
    "communications": {
        "label": "Communications",
        # Representative subset (GEO comsats, a mid-size LEO constellation,
        # amateur radio satellites) — CelesTrak has no single combined
        # communications group to draw from instead. Deliberately excludes
        # the largest mega-constellations (starlink: ~7000+ satellites,
        # oneweb: ~600+): fetching and listing them made this category take
        # tens of seconds to load and produced a satellite dropdown
        # dominated by thousands of near-identical "STARLINK-NNNN" entries,
        # confirmed by manual testing during development — a real
        # usability/performance limit, not an oversight. Searching by name
        # (e.g. "starlink") still works via GET /api/satellites/search
        # scoped to the "active" default group, which does include them.
        "groups": ["geo", "iridium-NEXT", "orbcomm", "globalstar", "amateur"],
    },
    "navigation": {
        "label": "Navigation",
        "groups": ["gnss"],
    },
    "earth_observation": {
        "label": "Earth Observation",
        "groups": ["resource", "sarsat", "dmc"],
    },
    "scientific": {
        "label": "Scientific",
        "groups": ["science", "geodetic", "engineering", "education"],
    },
    "cubesat": {
        "label": "CubeSat",
        "groups": ["cubesat"],
    },
}

# Group searched by default when a satellite search isn't scoped to a
# specific category or group — CelesTrak's broadest practical catalog of
# currently tracked, active objects.
SEARCH_DEFAULT_GROUP = "active"
