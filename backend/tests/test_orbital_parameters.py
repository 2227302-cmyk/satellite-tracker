"""Tests for the orbital parameters service (app.services.orbital_parameters_service).

Validation strategy:

1. Category-1 fields (directly-from-TLE) are cross-checked against a plain
   manual decode of the TLE's fixed-column fields — independent of the
   `sgp4` library's own internal parsing, so this actually verifies the
   library is being read correctly rather than just echoing it back.

2. The semi-major-axis "un-Kozai" distinction the service's docstring
   claims is checked numerically: a naive two-body a = (mu/n^2)^(1/3)
   computed directly from the raw TLE mean motion must differ measurably
   from `semi_major_axis_km` — proving the module isn't quietly doing the
   naive (incorrect) thing while claiming otherwise.

3. `orbital_period_minutes` is cross-checked against Phase 5's actually
   propagated trajectory: the real time for the ISS to return to
   approximately the same TEME direction, empirically verified during
   development to agree with the formula to within ~0.1 minutes at a 15s
   sampling step.

4. Realistic-LEO sanity bounds for the ISS (period, inclination,
   eccentricity, perigee/apogee altitude).
"""

import math
from datetime import timedelta

import numpy as np
import pytest

from app.models.satellite import TLERecord
from app.services import orbit_service, orbital_parameters_service, propagation_service, tle_service
from app.utils.time_utils import tle_epoch_to_datetime

ISS_LINE1 = "1 25544U 98067A   26235.72586232  .00009235  00000+0  17193-3 0  9995"
ISS_LINE2 = "2 25544  51.6333 325.8142 0007700  76.3746 283.8100 15.49592931582224"

# Vallado SGP4 verification test satellite (NORAD 00005) — moderate
# eccentricity, used as a second, independently characterized reference case.
VALLADO_LINE1 = "1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753"
VALLADO_LINE2 = "2 00005  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413667"

EARTH_MU_KM3_S2 = 398600.8  # WGS72, matches sgp4's default Satrec.mu (verified in test_gravitational_parameter_matches_satrec)
EARTH_RADIUS_KM = 6378.135  # WGS72, matches Satrec.radiusearthkm


def _make_record(name: str, line1: str, line2: str) -> TLERecord:
    epoch = tle_epoch_to_datetime(line1)
    return TLERecord(
        name=name, norad_id=int(line1[2:7]), classification=line1[7],
        line1=line1, line2=line2, epoch=epoch, fetched_at=epoch, source="test-fixture",
    )


ISS_RECORD = _make_record("ISS (ZARYA)", ISS_LINE1, ISS_LINE2)
VALLADO_RECORD = _make_record("TEST", VALLADO_LINE1, VALLADO_LINE2)


# --- Category 1: directly-from-TLE fields, cross-checked against manual decode --

def test_category1_fields_match_manual_tle_column_decode():
    # Manual decode of TLE line 2's fixed-width fields, per the standard
    # TLE format — independent of sgp4's own parser.
    inclination_deg = float(ISS_LINE2[8:16])
    raan_deg = float(ISS_LINE2[17:25])
    eccentricity = float("0." + ISS_LINE2[26:33])
    argp_deg = float(ISS_LINE2[34:42])
    mean_anomaly_deg = float(ISS_LINE2[43:51])
    mean_motion_rev_day = float(ISS_LINE2[52:63])

    params = orbital_parameters_service.compute_orbital_parameters(ISS_RECORD)

    assert params.inclination_deg == pytest.approx(inclination_deg, abs=1e-4)
    assert params.raan_deg == pytest.approx(raan_deg, abs=1e-4)
    assert params.eccentricity == pytest.approx(eccentricity, abs=1e-7)
    assert params.argument_of_perigee_deg == pytest.approx(argp_deg, abs=1e-4)
    assert params.mean_anomaly_deg == pytest.approx(mean_anomaly_deg, abs=1e-4)
    assert params.mean_motion_rev_per_day == pytest.approx(mean_motion_rev_day, abs=1e-6)


def test_category1_angle_ranges_are_valid():
    params = orbital_parameters_service.compute_orbital_parameters(ISS_RECORD)
    assert 0.0 <= params.inclination_deg <= 180.0
    assert 0.0 <= params.raan_deg < 360.0
    assert 0.0 <= params.eccentricity < 1.0
    assert 0.0 <= params.argument_of_perigee_deg < 360.0
    assert 0.0 <= params.mean_anomaly_deg < 360.0
    assert params.mean_motion_rev_per_day > 0


# --- Category 2: the Kozai-vs-corrected semi-major-axis distinction ------------

def test_naive_semi_major_axis_differs_measurably_from_corrected_value():
    params = orbital_parameters_service.compute_orbital_parameters(ISS_RECORD)

    n_rad_per_s = params.mean_motion_rev_per_day * 2 * math.pi / 86400.0
    naive_semi_major_axis_km = (EARTH_MU_KM3_S2 / n_rad_per_s ** 2) ** (1 / 3)

    difference_km = params.semi_major_axis_km - naive_semi_major_axis_km
    # Verified empirically during development to be ~0.5 km for this TLE;
    # bounded loosely here so the test isn't brittle to that exact figure,
    # while still failing if the "un-Kozai" correction silently stops
    # being applied (difference collapsing to ~0) or blows up unreasonably.
    assert 0.1 < difference_km < 2.0


def test_semi_major_axis_perigee_apogee_are_mutually_consistent():
    # a should equal the mean of the perigee and apogee radii, by
    # construction of a*(1-e) and a*(1+e) from the same a and e.
    params = orbital_parameters_service.compute_orbital_parameters(ISS_RECORD)
    perigee_radius_km = params.perigee_altitude_km + EARTH_RADIUS_KM
    apogee_radius_km = params.apogee_altitude_km + EARTH_RADIUS_KM
    assert params.semi_major_axis_km == pytest.approx((perigee_radius_km + apogee_radius_km) / 2, abs=1e-6)
    assert params.apogee_altitude_km >= params.perigee_altitude_km


def test_gravitational_parameter_matches_satrec():
    # Confirms the constant this test module uses for its own independent
    # calculation actually matches what sgp4 uses internally — otherwise
    # test_naive_semi_major_axis_differs... would be comparing apples to oranges.
    from sgp4.api import Satrec
    satrec = Satrec.twoline2rv(ISS_LINE1, ISS_LINE2)
    assert satrec.mu == EARTH_MU_KM3_S2
    assert satrec.radiusearthkm == EARTH_RADIUS_KM


# --- Orbital period cross-checked against Phase 5's propagated trajectory ------

def test_orbital_period_matches_propagated_return_time():
    params = orbital_parameters_service.compute_orbital_parameters(ISS_RECORD)

    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD,
        ISS_RECORD.epoch,
        ISS_RECORD.epoch + timedelta(minutes=params.orbital_period_minutes * 1.15),
        step_seconds=15,
    )

    p0 = np.array(trajectory.points[0].teme_position_km)
    p0_unit = p0 / np.linalg.norm(p0)

    best_minutes, best_alignment = None, -2.0
    for point in trajectory.points[1:]:
        minutes = (point.time_utc - ISS_RECORD.epoch).total_seconds() / 60.0
        if minutes < params.orbital_period_minutes * 0.7:
            continue  # skip the early part of the orbit; only look for the actual return
        v = np.array(point.teme_position_km)
        alignment = np.dot(p0_unit, v / np.linalg.norm(v))
        if alignment > best_alignment:
            best_alignment, best_minutes = alignment, minutes

    assert best_alignment > 0.999  # genuinely found a close return, not a coincidental near-miss
    assert best_minutes == pytest.approx(params.orbital_period_minutes, abs=1.5)


# --- Realistic-LEO sanity checks (ISS) ------------------------------------------

def test_iss_sanity_bounds():
    params = orbital_parameters_service.compute_orbital_parameters(ISS_RECORD)

    assert 90.0 <= params.orbital_period_minutes <= 95.0
    assert 51.0 <= params.inclination_deg <= 52.0
    assert params.eccentricity < 0.01  # ISS orbit is very nearly circular
    assert 350.0 <= params.perigee_altitude_km <= 450.0
    assert 350.0 <= params.apogee_altitude_km <= 450.0
    assert 6700.0 <= params.semi_major_axis_km <= 6900.0


def test_iss_metadata_fields():
    params = orbital_parameters_service.compute_orbital_parameters(ISS_RECORD)
    assert params.norad_id == 25544
    assert params.name == "ISS (ZARYA)"
    assert params.epoch == ISS_RECORD.epoch


# --- Second reference satellite (Vallado test case) -----------------------------

def test_vallado_test_satellite_matches_manual_decode():
    params = orbital_parameters_service.compute_orbital_parameters(VALLADO_RECORD)
    assert params.inclination_deg == pytest.approx(34.2682, abs=1e-4)
    assert params.eccentricity == pytest.approx(0.1859667, abs=1e-7)
    assert params.apogee_altitude_km > params.perigee_altitude_km  # meaningfully eccentric, unlike ISS


# --- Error handling --------------------------------------------------------------

def test_malformed_tle_raises_propagation_error():
    bad_record = TLERecord(
        name="BAD", norad_id=1, classification="U",
        line1="not a valid TLE line", line2="also not valid",
        epoch=ISS_RECORD.epoch, fetched_at=ISS_RECORD.epoch, source="test-fixture",
    )
    with pytest.raises(propagation_service.PropagationError):
        orbital_parameters_service.compute_orbital_parameters(bad_record)


# --- Live sanity check against the real, currently-cached ISS TLE ---------------

def test_live_iss_orbital_parameters_are_realistic():
    try:
        record = tle_service.get_satellite("ISS (ZARYA)", group="stations")
    except tle_service.TLEFetchError as exc:
        pytest.skip(f"CelesTrak unreachable in this environment: {exc}")

    params = orbital_parameters_service.compute_orbital_parameters(record)
    assert 88.0 <= params.orbital_period_minutes <= 96.0
    assert 51.0 <= params.inclination_deg <= 52.0
    assert 300.0 <= params.perigee_altitude_km <= 500.0
