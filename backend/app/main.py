"""FastAPI application entry point.

Wires the already-tested orbital-mechanics services (Phases 2-6) into an
HTTP API, and serves the static frontend (Phase 8+) from this same app so
the whole thing is one deployable service on one origin. This layer
performs no orbital mechanics itself — every endpoint in app/api/ is a
thin translation between HTTP request/response and an existing,
independently-tested service function; see backend/app/services/ for the
actual computation and backend/tests/ for its verification.

Not implemented: POST /api/passes (satellite pass prediction) and any
observer-location endpoint. Those depend on services that were
deliberately not built (satellite pass prediction, sensors, and coverage
analysis are explicitly out of scope for this project) — adding a route
for either now would mean either faking a response or leaving a route
that always errors, and this project's rule against fabricated/
half-finished functionality applies to the API layer as much as anywhere
else.

Run locally: uvicorn app.main:app --reload  (from backend/, venv active),
then open http://127.0.0.1:8000/ — that one URL serves both the frontend
and the API, in local dev exactly as in production. See README.md.
"""

import logging
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import orbit, propagation, satellites
from app.api.schemas import CategoryInfo, CategoryListResponse, HealthResponse
from app.config import CATEGORIES, CORS_ALLOWED_ORIGINS, FRONTEND_DIR
from app.services import orbit_service, propagation_service, tle_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Satellite Tracking and Orbital Visualization System",
    description=(
        "Educational satellite orbit *prediction* API, built on publicly available TLE/GP data "
        "(CelesTrak) and SGP4 propagation. Every position, trajectory, and orbital parameter here "
        "is computed from a satellite's last-known orbital elements — this is NOT live satellite "
        "telemetry. See each response field's description below (and docs/orbital-mechanics.md in "
        "the repository) for coordinate frames, units, and accuracy caveats."
    ),
    version="1.0.0",
)

# CORS matters only if the frontend is ever served from a different origin
# than this API (e.g. a split local-dev setup, or a custom deployment) —
# the normal deployment below serves both from one origin, where no
# cross-origin request is made at all. See CORS_ALLOWED_ORIGINS in
# config.py for how to restrict this via an environment variable.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(satellites.router)
app.include_router(propagation.router)
app.include_router(orbit.router)


@app.get("/api/health", response_model=HealthResponse, tags=["health"], summary="Health check")
def health() -> HealthResponse:
    return HealthResponse(status="ok", time_utc=datetime.now(timezone.utc))


@app.get(
    "/api/categories",
    response_model=CategoryListResponse,
    tags=["satellites"],
    summary="List app-level satellite categories (Phase 10)",
)
def list_categories() -> CategoryListResponse:
    """The single source of truth for category names is app.config.CATEGORIES —
    the frontend fetches this list rather than hard-coding category names,
    per the project's requirement to avoid UI-only classification labels."""
    return CategoryListResponse(
        categories=[
            CategoryInfo(key=key, label=info["label"], groups=info["groups"])
            for key, info in CATEGORIES.items()
        ]
    )


# --- Exception handlers -------------------------------------------------------
# Every service-layer exception type (Phases 2, 3, 5) is mapped explicitly
# to an HTTP status code and a consistent {"error": ..., "detail": ...}
# body (ErrorResponse in app.api.schemas), so callers get a specific,
# actionable status rather than a generic 500 for conditions this project
# already anticipates and documents (satellite not found, CelesTrak
# unreachable, invalid time, non-physical orbit, etc.).

def _error_response(status_code: int, exc: Exception) -> JSONResponse:
    logger.info("Request failed: %s: %s", type(exc).__name__, exc)
    return JSONResponse(status_code=status_code, content={"error": type(exc).__name__, "detail": str(exc)})


@app.exception_handler(tle_service.SatelliteNotFoundError)
async def handle_satellite_not_found(request: Request, exc: tle_service.SatelliteNotFoundError) -> JSONResponse:
    return _error_response(404, exc)


@app.exception_handler(tle_service.TLEFetchError)
async def handle_tle_fetch_error(request: Request, exc: tle_service.TLEFetchError) -> JSONResponse:
    # Upstream (CelesTrak) is unreachable or returned nothing usable, and no
    # cache could cover for it — this is a dependency failure, not the
    # caller's fault, hence 503 rather than 4xx.
    return _error_response(503, exc)


@app.exception_handler(tle_service.TLEParseError)
async def handle_tle_parse_error(request: Request, exc: tle_service.TLEParseError) -> JSONResponse:
    # Upstream returned data that doesn't parse as valid TLE/GP — also not
    # the caller's fault, but distinct from an unreachable upstream, hence
    # 502 (Bad Gateway: got a response, but it was bad) rather than 503.
    return _error_response(502, exc)


@app.exception_handler(tle_service.UnknownCategoryError)
async def handle_unknown_category(request: Request, exc: tle_service.UnknownCategoryError) -> JSONResponse:
    return _error_response(400, exc)


@app.exception_handler(propagation_service.InvalidPropagationTimeError)
async def handle_invalid_time(request: Request, exc: propagation_service.InvalidPropagationTimeError) -> JSONResponse:
    return _error_response(400, exc)


@app.exception_handler(propagation_service.PropagationError)
async def handle_propagation_error(request: Request, exc: propagation_service.PropagationError) -> JSONResponse:
    # The request was well-formed, but SGP4 couldn't produce a valid state
    # (e.g. requested time is past the point the orbit decays) — a 422
    # (Unprocessable Entity) rather than 400, since the input was
    # syntactically fine but semantically/physically invalid.
    return _error_response(422, exc)


@app.exception_handler(orbit_service.InvalidTrajectoryRequestError)
async def handle_invalid_trajectory_request(
    request: Request, exc: orbit_service.InvalidTrajectoryRequestError
) -> JSONResponse:
    return _error_response(400, exc)


# --- Static frontend ------------------------------------------------------------
# Mounted LAST and deliberately at "/": FastAPI/Starlette check explicitly
# registered routes (all the /api/... paths above) before falling through
# to a mount, so this only ever serves paths that didn't match an API
# route — e.g. "/", "/index.html", "/css/style.css", "/js/app.js".
# `html=True` makes "/" resolve to frontend/index.html. If the frontend
# directory isn't present (e.g. someone runs the backend standalone), skip
# the mount instead of failing to start — the API alone is still useful.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
else:
    logger.warning("Frontend directory not found at %s; serving API only (no static files mounted).", FRONTEND_DIR)
