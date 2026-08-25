"""Trajectory generation service.

Produces a time-ordered sequence of satellite states across a UTC time
range at a fixed step — the "orbit generation" layer that sits on top of
Phase 3 (propagation) and Phase 4 (coordinate transformation) without
duplicating either. Every trajectory point comes from exactly one call to
`coordinate_service.transform()`; this module adds only:

  - time-grid construction and input validation (start/end/step)
  - trajectory-level metadata (point count, min/max altitude)
  - ground-track segmentation across the ±180° longitude seam, so a 2-D
    map renderer doesn't draw a spurious line across the whole map when
    the satellite crosses the antimeridian

See `app.models.orbit` for the distinction this module draws between the
3-D orbital trajectory and the 2-D ground track.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import List, Tuple

from app.models.orbit import Trajectory, TrajectoryPoint
from app.models.satellite import TLERecord
from app.services import coordinate_service, propagation_service

# Safety cap on generated points, so a mistaken request (e.g. step_seconds=0.01
# over a multi-day window) can't silently try to allocate an unbounded amount
# of memory/CPU. Generous relative to realistic use: a full ISS orbit
# (~93 min) at a 10 s step is ~560 points; a 24-hour ground track at a 60 s
# step is ~1440 points.
DEFAULT_MAX_POINTS = 20_000


class InvalidTrajectoryRequestError(ValueError):
    """Raised for an invalid start/end time, time step, or duration."""


def _speed_km_s(velocity_km_s: Tuple[float, float, float]) -> float:
    return math.sqrt(sum(component ** 2 for component in velocity_km_s))


def _validate_request(
    start_time_utc: datetime, end_time_utc: datetime, step_seconds: float, max_points: int
) -> Tuple[datetime, datetime, int]:
    # Reuses Phase 3's own naive-datetime/type validation rather than
    # re-implementing it — see propagation_service.ensure_utc.
    start = propagation_service.ensure_utc(start_time_utc)
    end = propagation_service.ensure_utc(end_time_utc)

    if end <= start:
        raise InvalidTrajectoryRequestError(
            f"end_time_utc ({end.isoformat()}) must be after start_time_utc ({start.isoformat()})."
        )
    if isinstance(step_seconds, bool) or not isinstance(step_seconds, (int, float)) or step_seconds <= 0:
        raise InvalidTrajectoryRequestError(f"step_seconds must be a positive number, got {step_seconds!r}.")

    duration_seconds = (end - start).total_seconds()
    point_count = int(duration_seconds // step_seconds) + 1

    if point_count > max_points:
        raise InvalidTrajectoryRequestError(
            f"Requested trajectory would produce {point_count} points, exceeding the safety "
            f"limit of {max_points}. Increase step_seconds or shorten the time range."
        )

    return start, end, point_count


def generate_trajectory(
    record: TLERecord,
    start_time_utc: datetime,
    end_time_utc: datetime,
    step_seconds: float,
    max_points: int = DEFAULT_MAX_POINTS,
) -> Trajectory:
    """Propagate `record` across [start_time_utc, end_time_utc] at a fixed step.

    Every point is produced by `coordinate_service.transform()` (Phase 4),
    which itself reuses Phase 3's propagation verbatim — this function adds
    only the time grid, validation, and trajectory-level metadata.

    The last point's time may be slightly before `end_time_utc` if the
    duration isn't an exact multiple of `step_seconds` — points are placed
    at start_time_utc + i * step_seconds and never overshoot the end.

    If propagation fails partway through the requested window (e.g. the
    orbit decays before end_time_utc), the trajectory is truncated at the
    last successful point and a warning is recorded rather than raising —
    a partial, clearly-labeled trajectory is more useful than none for a
    visualization tool. If propagation fails on the very first point, the
    underlying PropagationError is raised, since there is nothing usable
    to return.
    """
    start, end, requested_point_count = _validate_request(start_time_utc, end_time_utc, step_seconds, max_points)

    points: List[TrajectoryPoint] = []
    warnings: List[str] = []

    for i in range(requested_point_count):
        t = start + timedelta(seconds=i * step_seconds)
        try:
            state = coordinate_service.transform(record, t)
        except propagation_service.PropagationError as exc:
            if not points:
                raise
            warnings.append(
                f"Trajectory truncated at {t.isoformat()} ({i} of {requested_point_count} requested "
                f"points generated): {exc}"
            )
            break

        points.append(TrajectoryPoint(
            time_utc=state.time_utc,
            teme_position_km=state.teme_position_km,
            teme_velocity_km_s=state.teme_velocity_km_s,
            ecef_position_km=state.ecef_position_km,
            ecef_velocity_km_s=state.ecef_velocity_km_s,
            latitude_deg=state.geodetic_latitude_deg,
            longitude_deg=state.longitude_deg,
            altitude_km=state.altitude_km,
            speed_km_s=_speed_km_s(state.teme_velocity_km_s),
        ))

    altitudes = [point.altitude_km for point in points]

    return Trajectory(
        norad_id=record.norad_id,
        name=record.name,
        start_time_utc=start,
        end_time_utc=end,
        step_seconds=step_seconds,
        points=points,
        point_count=len(points),
        min_altitude_km=min(altitudes),
        max_altitude_km=max(altitudes),
        warnings=warnings,
    )


def generate_trajectory_for_duration(
    record: TLERecord,
    start_time_utc: datetime,
    duration: timedelta,
    step_seconds: float,
    max_points: int = DEFAULT_MAX_POINTS,
) -> Trajectory:
    """Convenience wrapper: generate a trajectory of a given duration starting at start_time_utc.

    Supports the "configurable future trajectory duration" requirement
    without duplicating `generate_trajectory`'s logic — it just computes
    `end_time_utc` and delegates.
    """
    if not isinstance(duration, timedelta) or duration.total_seconds() <= 0:
        raise InvalidTrajectoryRequestError(f"duration must be a positive timedelta, got {duration!r}.")
    start = propagation_service.ensure_utc(start_time_utc)
    end = start + duration
    return generate_trajectory(record, start, end, step_seconds, max_points=max_points)


def ground_track_segments(trajectory: Trajectory) -> List[List[TrajectoryPoint]]:
    """Split trajectory points into contiguous segments for 2-D ground-track rendering.

    Breaks the sequence wherever consecutive points' longitude jumps by
    more than 180 degrees — this always means the satellite crossed the
    ±180° antimeridian seam, never genuine motion (no satellite moves more
    than 180 degrees of longitude between consecutive samples at any
    realistic time step). Rendering each returned segment as its own
    polyline avoids a spurious line being drawn all the way across a 2-D
    map at the seam.
    """
    if not trajectory.points:
        return []

    segments: List[List[TrajectoryPoint]] = [[trajectory.points[0]]]
    for previous, current in zip(trajectory.points, trajectory.points[1:]):
        if abs(current.longitude_deg - previous.longitude_deg) > 180.0:
            segments.append([])
        segments[-1].append(current)
    return segments
