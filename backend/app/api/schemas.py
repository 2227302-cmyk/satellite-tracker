"""API-layer response/error models — presentation DTOs, not domain models.

Domain models from `app.models` (Phases 2-6) are reused directly as
`response_model` wherever their existing shape is already the right HTTP
response (`PropagationResult`, `Trajectory`, `OrbitalParameters`). The
schemas here exist only where the API needs a genuinely different shape:
a lighter list view that omits raw TLE lines, an explicit error shape, or
the ground-track view, which is deliberately lighter than a full
`Trajectory` (see `GroundTrackResponse`).
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    time_utc: datetime = Field(description="Current UTC server time")


class ErrorResponse(BaseModel):
    """Shape of every error response from this API — see app.main's exception handlers."""

    error: str = Field(description="Exception type name, e.g. 'SatelliteNotFoundError'")
    detail: str = Field(description="Human-readable explanation of what went wrong")


class SatelliteSummary(BaseModel):
    """Lightweight per-satellite entry for list/search views — omits raw TLE lines."""

    norad_id: int
    name: str
    classification: str
    group: str = Field(
        description="The specific CelesTrak group this record was retrieved from — pass this as "
        "the 'group' query parameter to the other /satellites/{norad_id}/... endpoints for this "
        "satellite (a category can span multiple underlying groups, but those endpoints take one)."
    )
    epoch: datetime = Field(description="UTC time the orbital elements are valid for")
    epoch_age_days: float = Field(
        description="Days between the TLE epoch and now — larger means less accurate propagation"
    )


class SatelliteListResponse(BaseModel):
    group: Optional[str] = Field(None, description="Set when listing by a raw CelesTrak group")
    category: Optional[str] = Field(
        None, description="Set when listing by an app-level category (see GET /api/categories); "
        "may span multiple underlying CelesTrak groups"
    )
    count: int
    satellites: List[SatelliteSummary]


class SatelliteSearchResponse(BaseModel):
    query: str
    category: Optional[str] = None
    group: Optional[str] = None
    count: int
    satellites: List[SatelliteSummary]


class CategoryInfo(BaseModel):
    """One app-level satellite category — see app.config.CATEGORIES, the single source of truth
    both the API and the frontend read this from (the frontend never hard-codes category names)."""

    key: str = Field(description="Pass this as the 'category' query parameter")
    label: str = Field(description="Human-readable display name")
    groups: List[str] = Field(description="The underlying CelesTrak group(s) this category draws from")


class CategoryListResponse(BaseModel):
    categories: List[CategoryInfo]


class SatelliteDetailResponse(BaseModel):
    """Full TLE record for one satellite, including raw lines."""

    norad_id: int
    name: str
    classification: str
    line1: str
    line2: str
    epoch: datetime
    epoch_age_days: float
    fetched_at: datetime = Field(description="UTC time this record was retrieved (from CelesTrak or cache)")
    source: str


class GroundTrackPoint(BaseModel):
    """A single sub-satellite-point sample — geodetic lat/lon/alt only, no TEME/ECEF."""

    time_utc: datetime
    latitude_deg: float
    longitude_deg: float
    altitude_km: float


class GroundTrackResponse(BaseModel):
    """The 2-D sub-satellite ground track, pre-segmented at +-180 deg longitude crossings.

    Deliberately a lighter shape than the /orbit endpoint's Trajectory (no
    TEME/ECEF position or velocity) — see `app.services.orbit_service` for
    why ground track and orbital trajectory are treated as distinct
    products from the same underlying data. `segments` is a list of
    polylines: render each inner list separately so a 2-D map doesn't draw
    a spurious line across the antimeridian.
    """

    norad_id: int
    name: str
    segment_count: int
    segments: List[List[GroundTrackPoint]]
