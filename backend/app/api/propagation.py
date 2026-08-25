"""Satellite position endpoint.

Thin HTTP wrapper over `app.services.propagation_service` (Phase 3) — see
that module for coordinate frame definitions and units of every field in
the response. This performs orbit *prediction*, not live telemetry.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Query

from app.config import DEFAULT_GROUP
from app.models.satellite import PropagationResult
from app.services import propagation_service, tle_service

router = APIRouter(prefix="/api/satellites", tags=["propagation"])


@router.get(
    "/{norad_id}/position",
    response_model=PropagationResult,
    summary="Propagate a satellite to a UTC instant (default: now)",
)
def get_position(
    norad_id: int,
    group: str = Query(DEFAULT_GROUP, description="CelesTrak group to search within"),
    time: Optional[datetime] = Query(
        None,
        description="UTC instant to propagate to, ISO 8601 (e.g. 2026-01-01T00:00:00Z). Defaults to now. "
        "Must include a timezone/offset — a bare local time is rejected as ambiguous.",
    ),
) -> PropagationResult:
    record = tle_service.get_satellite(norad_id, group=group)
    time_utc = time if time is not None else datetime.now(timezone.utc)
    return propagation_service.propagate_satellite(record, time_utc)
