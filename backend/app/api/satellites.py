"""Satellite listing/search/detail/parameters endpoints.

Thin HTTP wrappers over `app.services.tle_service` (Phases 2 and 10) and
`app.services.orbital_parameters_service` (Phase 6) — no orbital-mechanics
or classification logic lives here. Errors from those services (satellite
not found, unknown category, TLE fetch/parse failures) are translated to
HTTP status codes by the exception handlers registered in `app.main`, not
handled per-endpoint here.

The `/search` route is registered before `/{norad_id}` so it's matched
first regardless of Starlette's own int-path-converter behavior — kept
explicit rather than relying on that behavior alone.
"""

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.api.schemas import (
    SatelliteDetailResponse,
    SatelliteListResponse,
    SatelliteSearchResponse,
    SatelliteSummary,
)
from app.config import DEFAULT_GROUP
from app.models.orbit import OrbitalParameters
from app.models.satellite import TLERecord
from app.services import orbital_parameters_service, tle_service

router = APIRouter(prefix="/api/satellites", tags=["satellites"])

_GROUP_QUERY = Query(DEFAULT_GROUP, description="CelesTrak satellite group, e.g. 'stations', 'active', 'weather'")


_STALE_CACHE_SUFFIX = " (stale cache)"


def _source_group(source: str) -> str:
    """Extract the raw CelesTrak group name from a TLERecord.source string.

    Normally 'celestrak:<group>', but tle_service.get_group() tags a
    stale-cache fallback (CelesTrak unreachable, serving old cached data —
    see tle_service.py) as 'celestrak:<group> (stale cache)'. Without
    stripping that suffix too, the value returned here would itself be an
    invalid CelesTrak group name (e.g. "stations (stale cache)"), which
    breaks every subsequent per-satellite endpoint call a caller makes
    with it — confirmed while testing this during a real CelesTrak outage,
    not a hypothetical.
    """
    group = source.split(":", 1)[1] if source.startswith("celestrak:") else source
    if group.endswith(_STALE_CACHE_SUFFIX):
        group = group[: -len(_STALE_CACHE_SUFFIX)]
    return group


def _to_summary(record: TLERecord) -> SatelliteSummary:
    return SatelliteSummary(
        norad_id=record.norad_id,
        name=record.name,
        classification=record.classification,
        group=_source_group(record.source),
        epoch=record.epoch,
        epoch_age_days=record.epoch_age_days,
    )


@router.get(
    "",
    response_model=SatelliteListResponse,
    summary="List satellites by CelesTrak group or app-level category",
)
def list_satellites(
    group: Optional[str] = Query(None, description="Raw CelesTrak group. Mutually exclusive with 'category'."),
    category: Optional[str] = Query(
        None, description="App-level category key from GET /api/categories. Mutually exclusive with 'group'."
    ),
) -> SatelliteListResponse:
    if group is not None and category is not None:
        raise HTTPException(status_code=400, detail="Specify either 'group' or 'category', not both.")

    if category is not None:
        records = tle_service.get_category(category)
        return SatelliteListResponse(category=category, count=len(records), satellites=[_to_summary(r) for r in records])

    resolved_group = group or DEFAULT_GROUP
    records = tle_service.get_group(group=resolved_group)
    return SatelliteListResponse(group=resolved_group, count=len(records), satellites=[_to_summary(r) for r in records])


@router.get(
    "/search",
    response_model=SatelliteSearchResponse,
    summary="Search satellites by name substring or NORAD ID",
)
def search_satellites(
    q: str = Query("", description="Name substring (case-insensitive) or exact NORAD ID"),
    category: Optional[str] = Query(None, description="Restrict the search to this app-level category"),
    group: Optional[str] = Query(None, description="Restrict the search to this raw CelesTrak group"),
    limit: int = Query(50, gt=0, le=500, description="Maximum number of results"),
) -> SatelliteSearchResponse:
    if group is not None and category is not None:
        raise HTTPException(status_code=400, detail="Specify either 'group' or 'category', not both.")

    records = tle_service.search_satellites(q, category=category, group=group, limit=limit)
    return SatelliteSearchResponse(
        query=q, category=category, group=group, count=len(records), satellites=[_to_summary(r) for r in records]
    )


@router.get("/{norad_id}", response_model=SatelliteDetailResponse, summary="Get one satellite's full TLE record")
def get_satellite(norad_id: int, group: str = _GROUP_QUERY) -> SatelliteDetailResponse:
    record = tle_service.get_satellite(norad_id, group=group)
    return SatelliteDetailResponse(
        norad_id=record.norad_id,
        name=record.name,
        classification=record.classification,
        line1=record.line1,
        line2=record.line2,
        epoch=record.epoch,
        epoch_age_days=record.epoch_age_days,
        fetched_at=record.fetched_at,
        source=record.source,
    )


@router.get(
    "/{norad_id}/parameters",
    response_model=OrbitalParameters,
    summary="Get classical orbital elements and derived parameters (Phase 6)",
)
def get_orbital_parameters(norad_id: int, group: str = _GROUP_QUERY) -> OrbitalParameters:
    record = tle_service.get_satellite(norad_id, group=group)
    return orbital_parameters_service.compute_orbital_parameters(record)
