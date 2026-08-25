"""Data models for SGP4/coordinate-transformation validation results (Phase 13)."""

from typing import List, Tuple

from pydantic import BaseModel, Field


class ValidationPoint(BaseModel):
    """One instant's comparison between our propagated TEME state and an independent reference."""

    minutes_since_epoch: float
    reference_position_km: Tuple[float, float, float]
    computed_position_km: Tuple[float, float, float]
    position_error_km: float = Field(description="Euclidean distance between reference and computed position, km")
    reference_velocity_km_s: Tuple[float, float, float]
    computed_velocity_km_s: Tuple[float, float, float]
    velocity_error_km_s: float = Field(description="Euclidean distance between reference and computed velocity, km/s")


class ValidationReport(BaseModel):
    """Validation of this project's SGP4 propagation (propagation_service.propagate_teme)
    against an independently published reference — see validation_service.py for exactly
    which reference and why, and docs/validation.md for the full methodology and discussion."""

    reference_source: str = Field(description="Exactly what independent source these numbers were compared against")
    satellite_name: str
    norad_id: int
    point_count: int
    points: List[ValidationPoint]

    mean_position_error_km: float
    max_position_error_km: float
    rmse_position_error_km: float

    mean_velocity_error_km_s: float
    max_velocity_error_km_s: float
    rmse_velocity_error_km_s: float


class GeometryCheckPoint(BaseModel):
    """One WGS84 ellipsoid geometry check: a point at a known geodetic location, compared
    against the ellipsoid's own internationally-defined ECEF coordinates at that location."""

    description: str
    expected_ecef_km: Tuple[float, float, float]
    computed_ecef_km: Tuple[float, float, float]
    error_km: float


class GeometryValidationReport(BaseModel):
    """Validation of this project's WGS84 geodetic<->ECEF conversion (coordinate_service.py)
    against the ellipsoid's own defining geometric constants. This validates the coordinate
    TRANSFORMATION's correctness — it does not validate a specific satellite's ground
    position against an external tracking source; see docs/validation.md for that distinction."""

    reference_source: str
    points: List[GeometryCheckPoint]
    mean_error_km: float
    max_error_km: float
