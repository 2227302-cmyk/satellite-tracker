"""Tests for the validation service (app.services.validation_service).

Two things are tested:

1. That the validation module's own arithmetic (mean/max/RMSE, vector
   distance) is correct — checked against hand-computed values on
   synthetic data, independent of any real propagation.
2. That running the real validations produces the expected near-zero
   error — i.e. that this project's SGP4 propagation and coordinate
   transformation actually agree with their respective independent
   references to a tight, explicit tolerance. This doubles as the
   project's formal Phase 13 validation check.
"""

import math

import pytest

from app.services import validation_service


# --- Validation math itself (synthetic, hand-computed) --------------------------

def test_vector_distance_matches_hand_computed_value():
    # 3-4-5 right triangle extended to 3 dimensions: sqrt(3^2+4^2+0^2) = 5
    assert validation_service._vector_distance((0, 0, 0), (3, 4, 0)) == pytest.approx(5.0)


def test_mean_matches_hand_computed_value():
    assert validation_service._mean([1.0, 2.0, 3.0, 4.0]) == pytest.approx(2.5)


def test_rmse_matches_hand_computed_value():
    # RMSE of [3, 4] = sqrt((9 + 16) / 2) = sqrt(12.5)
    assert validation_service._rmse([3.0, 4.0]) == pytest.approx(math.sqrt(12.5))


def test_rmse_is_at_least_the_mean_of_absolute_values():
    # A basic mathematical property (RMS >= arithmetic mean for non-negative
    # values) that would catch a swapped mean/RMSE implementation.
    values = [1.0, 5.0, 2.0, 9.0, 0.5]
    assert validation_service._rmse(values) >= validation_service._mean(values)


# --- TEME validation against the Vallado reference ------------------------------

def test_validate_teme_against_vallado_reference_has_all_points():
    report = validation_service.validate_teme_against_vallado_reference()
    assert report.point_count == 13
    assert len(report.points) == 13
    assert report.norad_id == 5
    assert [p.minutes_since_epoch for p in report.points] == [i * 360.0 for i in range(13)]


def test_validate_teme_against_vallado_reference_error_is_near_machine_precision():
    report = validation_service.validate_teme_against_vallado_reference()
    # This project's SGP4 wrapper is expected to agree with the official
    # reference implementation to floating-point precision, not just
    # "closely" — anything above micrometer-scale would indicate a real
    # discrepancy worth investigating, not measurement noise.
    assert report.mean_position_error_km < 1e-6
    assert report.max_position_error_km < 1e-6
    assert report.rmse_position_error_km < 1e-6
    assert report.mean_velocity_error_km_s < 1e-6
    assert report.max_velocity_error_km_s < 1e-6


def test_validate_teme_reference_source_is_documented():
    report = validation_service.validate_teme_against_vallado_reference()
    assert "Vallado" in report.reference_source
    assert "tcppver.out" in report.reference_source
    assert len(report.reference_source) > 20


def test_validate_teme_detects_a_genuine_injected_discrepancy(monkeypatch):
    """Proves the error metrics would actually flag a real mismatch, not
    just pass trivially — injects one artificially wrong reference point
    and confirms it dominates the max error while a correct point elsewhere
    keeps the mean below the injected error.
    """
    corrupted_points = list(validation_service.VALLADO_REFERENCE_POINTS)
    minutes, rx, ry, rz, vx, vy, vz = corrupted_points[0]
    corrupted_points[0] = (minutes, rx + 100.0, ry, rz, vx, vy, vz)  # inject a 100 km position error
    monkeypatch.setattr(validation_service, "VALLADO_REFERENCE_POINTS", corrupted_points)

    report = validation_service.validate_teme_against_vallado_reference()
    assert report.points[0].position_error_km == pytest.approx(100.0, abs=1e-3)
    assert report.max_position_error_km == pytest.approx(100.0, abs=1e-3)
    assert report.mean_position_error_km < report.max_position_error_km  # other 12 points still near-zero


# --- WGS84 ellipsoid geometry validation ----------------------------------------

def test_validate_wgs84_geometry_has_expected_points():
    report = validation_service.validate_wgs84_ellipsoid_geometry()
    descriptions = [p.description for p in report.points]
    assert any("Equator" in d and "prime meridian" in d for d in descriptions)
    assert any("North pole" in d for d in descriptions)
    assert any("South pole" in d for d in descriptions)


def test_validate_wgs84_geometry_error_is_near_machine_precision():
    report = validation_service.validate_wgs84_ellipsoid_geometry()
    assert report.mean_error_km < 1e-6
    assert report.max_error_km < 1e-6


def test_validate_wgs84_geometry_antimeridian_signs_agree():
    report = validation_service.validate_wgs84_ellipsoid_geometry()
    plus_180 = next(p for p in report.points if "-180" not in p.description and "180" in p.description)
    minus_180 = next(p for p in report.points if "-180" in p.description)
    # +180 and -180 degrees longitude are the same physical meridian.
    assert plus_180.computed_ecef_km == pytest.approx(minus_180.computed_ecef_km, abs=1e-6)
