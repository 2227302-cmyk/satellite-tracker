"""Orbital trajectory and ground-track endpoints.

Thin HTTP wrappers over `app.services.orbit_service` (Phase 5). Both
endpoints share the same time-range resolution logic (`_resolve_trajectory`)
and differ only in response shape: `/orbit` returns the full `Trajectory`
(TEME + ECEF + geodetic, suitable for a 3-D path); `/ground-track` returns
the lighter, pre-segmented `GroundTrackResponse` (geodetic lat/lon/alt
only, split at the ±180° antimeridian) — see `orbit_service`'s module
docstring for why these are treated as distinct products.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.api.schemas import GroundTrackPoint, GroundTrackResponse
from app.config import DEFAULT_GROUP, DEFAULT_ORBIT_DURATION_MINUTES, DEFAULT_ORBIT_STEP_SECONDS
from app.models.orbit import Trajectory
from app.services import orbit_service, tle_service

router = APIRouter(prefix="/api/satellites", tags=["orbit"])

_GROUP_QUERY = Query(DEFAULT_GROUP, description="CelesTrak group to search within")
_START_QUERY = Query(None, description="UTC start time, ISO 8601. Defaults to now.")
_END_QUERY = Query(None, description="UTC end time, ISO 8601. Mutually exclusive with duration_minutes.")
_DURATION_QUERY = Query(
    None,
    gt=0,
    description=f"Trajectory duration in minutes. Defaults to {DEFAULT_ORBIT_DURATION_MINUTES} "
    "(about one ISS orbit) if neither this nor 'end' is given. Mutually exclusive with 'end'.",
)
_STEP_QUERY = Query(DEFAULT_ORBIT_STEP_SECONDS, gt=0, description="Time step between points, seconds")


def _resolve_trajectory(
    norad_id: int,
    group: str,
    start: Optional[datetime],
    end: Optional[datetime],
    duration_minutes: Optional[float],
    step_seconds: float,
) -> Trajectory:
    if end is not None and duration_minutes is not None:
        raise HTTPException(status_code=400, detail="Specify either 'end' or 'duration_minutes', not both.")

    record = tle_service.get_satellite(norad_id, group=group)
    start_time = start if start is not None else datetime.now(timezone.utc)

    if end is not None:
        return orbit_service.generate_trajectory(record, start_time, end, step_seconds)

    duration = timedelta(minutes=duration_minutes if duration_minutes is not None else DEFAULT_ORBIT_DURATION_MINUTES)
    return orbit_service.generate_trajectory_for_duration(record, start_time, duration, step_seconds)


@router.get("/{norad_id}/orbit", response_model=Trajectory, summary="Generate a 3-D orbital trajectory")
def get_orbit(
    norad_id: int,
    group: str = _GROUP_QUERY,
    start: Optional[datetime] = _START_QUERY,
    end: Optional[datetime] = _END_QUERY,
    duration_minutes: Optional[float] = _DURATION_QUERY,
    step_seconds: float = _STEP_QUERY,
) -> Trajectory:
    return _resolve_trajectory(norad_id, group, start, end, duration_minutes, step_seconds)


@router.get(
    "/{norad_id}/ground-track",
    response_model=GroundTrackResponse,
    summary="Generate a 2-D ground track, pre-segmented at the antimeridian",
)
def get_ground_track(
    norad_id: int,
    group: str = _GROUP_QUERY,
    start: Optional[datetime] = _START_QUERY,
    end: Optional[datetime] = _END_QUERY,
    duration_minutes: Optional[float] = _DURATION_QUERY,
    step_seconds: float = _STEP_QUERY,
) -> GroundTrackResponse:
    trajectory = _resolve_trajectory(norad_id, group, start, end, duration_minutes, step_seconds)
    segments = orbit_service.ground_track_segments(trajectory)
    return GroundTrackResponse(
        norad_id=trajectory.norad_id,
        name=trajectory.name,
        segment_count=len(segments),
        segments=[
            [
                GroundTrackPoint(
                    time_utc=point.time_utc,
                    latitude_deg=point.latitude_deg,
                    longitude_deg=point.longitude_deg,
                    altitude_km=point.altitude_km,
                )
                for point in segment
            ]
            for segment in segments
        ],
    )
