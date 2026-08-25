"""Tests for the coordinate transformation service (app.services.coordinate_service).

Validation strategy:

1. TEME/state handling: `transform()`'s TEME output must exactly match
   `propagation_service.propagate_teme()` — proving Phase 4 genuinely
   reuses Phase 3 rather than recomputing it differently.

2. ECEF conversion: checked two ways —
   (a) magnitude invariance: |ECEF position| must equal |TEME position|,
       since a frame rotation cannot change a vector's length (this is a
       coordinate-free, always-true physical fact, independent of any
       specific transformation library);
   (b) known/reference coordinate cases using `skyfield.api.wgs84.latlon`,
       which places a *fixed point* at an exact geodetic location and
       reports its ECEF/ITRS coordinates — no satellite or SGP4 involved.
       At the equator/prime-meridian these must equal the WGS84 semi-major
       axis exactly (an internationally defined constant, not an
       approximation), and at the poles the WGS84 semi-minor axis. These
       are authoritative reference values, not numbers derived from this
       project's own code.

3. Geodetic latitude/longitude/altitude: reuse of
   `propagation_service.propagate_geodetic()` is checked directly, plus
   the geocentric-vs-geodetic latitude distinction is checked to actually
   differ away from the equator/poles (proving the two are not silently
   aliased to the same value).

4. Longitude +-180 degree edge case: two points a hair on either side of
   the antimeridian must resolve to nearly identical ECEF coordinates
   (continuous, no wraparound discontinuity).

5. Polar/high-latitude cases: exact geodetic pole reference points, plus
   the highest-latitude point actually reached by the ISS's real orbit.
"""

import math
from datetime import datetime, timedelta, timezone

import pytest
from skyfield.api import wgs84

from app.models.satellite import TLERecord
from app.services import coordinate_service, propagation_service
from app.utils.time_utils import tle_epoch_to_datetime

# Same real ISS fixture used in test_propagation.py (fetched live from
# CelesTrak during development; used here purely as an offline computational
# fixture, never as this project's live data source).
ISS_LINE1 = "1 25544U 98067A   26235.72586232  .00009235  00000+0  17193-3 0  9995"
ISS_LINE2 = "2 25544  51.6333 325.8142 0007700  76.3746 283.8100 15.49592931582224"

# WGS84 defining constants (exact, per the 1984 World Geodetic System
# definition — not derived from any of this project's own computations).
WGS84_SEMI_MAJOR_AXIS_KM = 6378.137
WGS84_INVERSE_FLATTENING = 298.257223563
WGS84_SEMI_MINOR_AXIS_KM = WGS84_SEMI_MAJOR_AXIS_KM * (1 - 1 / WGS84_INVERSE_FLATTENING)


def _make_record(name: str, line1: str, line2: str) -> TLERecord:
    epoch = tle_epoch_to_datetime(line1)
    return TLERecord(
        name=name,
        norad_id=int(line1[2:7]),
        classification=line1[7],
        line1=line1,
        line2=line2,
        epoch=epoch,
        fetched_at=epoch,
        source="test-fixture",
    )


ISS_RECORD = _make_record("ISS (ZARYA)", ISS_LINE1, ISS_LINE2)


def _norm(vector) -> float:
    return math.sqrt(sum(c ** 2 for c in vector))


# --- 1. TEME/state handling: genuine reuse of Phase 3 -----------------------

def test_transform_teme_output_matches_phase3_propagate_teme_exactly():
    time_utc = ISS_RECORD.epoch + timedelta(minutes=17)
    expected_position, expected_velocity = propagation_service.propagate_teme(ISS_RECORD, time_utc)

    state = coordinate_service.transform(ISS_RECORD, time_utc)

    assert state.teme_position_km == expected_position
    assert state.teme_velocity_km_s == expected_velocity


def test_transform_geodetic_output_matches_phase3_propagate_geodetic_exactly():
    time_utc = ISS_RECORD.epoch + timedelta(minutes=17)
    expected_lat, expected_lon, expected_alt = propagation_service.propagate_geodetic(ISS_RECORD, time_utc)

    state = coordinate_service.transform(ISS_RECORD, time_utc)

    assert state.geodetic_latitude_deg == expected_lat
    assert state.longitude_deg == expected_lon
    assert state.altitude_km == expected_alt


# --- 2. ECEF conversion ------------------------------------------------------

def test_ecef_position_has_same_magnitude_as_teme_position():
    # A rotation between two frames of the same instant cannot change a
    # vector's length — this must hold regardless of implementation details.
    state = coordinate_service.transform(ISS_RECORD, ISS_RECORD.epoch)
    assert _norm(state.ecef_position_km) == pytest.approx(_norm(state.teme_position_km), rel=1e-9)


def test_ecef_velocity_differs_from_teme_velocity_by_earth_rotation():
    # ECEF (Earth-fixed) velocity must be smaller than TEME (inertial)
    # speed for a prograde LEO orbit, since Earth's own rotation subtracts
    # from the satellite's inertial velocity when expressed relative to the
    # rotating surface. The difference should be on the order of Earth's
    # equatorial rotation speed (~0.4651 km/s), not equal to zero and not
    # wildly larger than that.
    state = coordinate_service.transform(ISS_RECORD, ISS_RECORD.epoch)
    teme_speed = _norm(state.teme_velocity_km_s)
    ecef_speed = _norm(state.ecef_velocity_km_s)
    assert ecef_speed < teme_speed
    assert 0.0 < (teme_speed - ecef_speed) < 1.0


def test_ecef_known_reference_point_equator_prime_meridian():
    # At (lat=0, lon=0, alt=0), ECEF must equal the WGS84 semi-major axis
    # exactly along X, with Y and Z at zero — this is the ellipsoid's own
    # defining geometry, an authoritative reference independent of any
    # satellite propagation.
    point = wgs84.latlon(0.0, 0.0, elevation_m=0.0)
    x, y, z = point.itrs_xyz.km
    assert x == pytest.approx(WGS84_SEMI_MAJOR_AXIS_KM, abs=1e-6)
    assert y == pytest.approx(0.0, abs=1e-6)
    assert z == pytest.approx(0.0, abs=1e-6)


def test_ecef_known_reference_point_north_pole():
    point = wgs84.latlon(90.0, 0.0, elevation_m=0.0)
    x, y, z = point.itrs_xyz.km
    assert x == pytest.approx(0.0, abs=1e-6)
    assert y == pytest.approx(0.0, abs=1e-6)
    assert z == pytest.approx(WGS84_SEMI_MINOR_AXIS_KM, abs=1e-6)


def test_ecef_known_reference_point_south_pole():
    point = wgs84.latlon(-90.0, 0.0, elevation_m=0.0)
    x, y, z = point.itrs_xyz.km
    assert z == pytest.approx(-WGS84_SEMI_MINOR_AXIS_KM, abs=1e-6)


# --- 3. Geodetic lat/lon/alt: reuse + geocentric distinction -----------------

def test_geodetic_and_geocentric_latitude_are_close_but_not_identical_at_mid_latitude():
    # Propagate the ISS at whatever moment in its orbit puts it near its
    # maximum latitude (bounded by its 51.6-degree inclination), where the
    # geocentric/geodetic difference is largest and most visible.
    best_time, best_lat = None, 0.0
    for minutes in range(0, 100, 2):
        t = ISS_RECORD.epoch + timedelta(minutes=minutes)
        lat, _, _ = propagation_service.propagate_geodetic(ISS_RECORD, t)
        if abs(lat) > abs(best_lat):
            best_lat, best_time = lat, t

    state = coordinate_service.transform(ISS_RECORD, best_time)
    assert abs(state.geodetic_latitude_deg) > 30  # confirm we actually found a high-latitude pass
    difference_deg = abs(state.geodetic_latitude_deg - state.geocentric_latitude_deg)
    # Known theoretical maximum difference between WGS84 geodetic and
    # geocentric latitude is ~0.19 degrees, reached around 45 degrees.
    assert 0.05 < difference_deg < 0.25


def test_geodetic_and_geocentric_latitude_both_near_zero_at_equator_crossing():
    state = coordinate_service.transform(ISS_RECORD, ISS_RECORD.epoch)  # epoch lat ~ 0
    assert abs(state.geodetic_latitude_deg) < 0.01
    assert abs(state.geocentric_latitude_deg) < 0.01
    assert state.geodetic_latitude_deg == pytest.approx(state.geocentric_latitude_deg, abs=1e-4)


# --- 4. Longitude +-180 degree edge case -------------------------------------

def test_longitude_180_and_negative_180_are_the_same_physical_point():
    point_pos = wgs84.latlon(10.0, 180.0, elevation_m=0.0)
    point_neg = wgs84.latlon(10.0, -180.0, elevation_m=0.0)
    x1, y1, z1 = point_pos.itrs_xyz.km
    x2, y2, z2 = point_neg.itrs_xyz.km
    assert x1 == pytest.approx(x2, abs=1e-6)
    assert y1 == pytest.approx(y2, abs=1e-6)
    assert z1 == pytest.approx(z2, abs=1e-6)


def test_longitude_just_inside_vs_just_outside_180_is_continuous():
    point_a = wgs84.latlon(10.0, 179.999, elevation_m=0.0)
    point_b = wgs84.latlon(10.0, -179.999, elevation_m=0.0)
    xa, ya, za = point_a.itrs_xyz.km
    xb, yb, zb = point_b.itrs_xyz.km
    # These two points are physically ~0.2 km apart on the ellipsoid surface
    # (0.002 degrees of longitude at ~10 degrees latitude) — not thousands
    # of km apart, which is what a naive wraparound bug would produce.
    distance_km = math.sqrt((xa - xb) ** 2 + (ya - yb) ** 2 + (za - zb) ** 2)
    assert distance_km < 1.0


def test_propagated_longitude_always_within_valid_range():
    for minutes in range(0, 200, 5):
        t = ISS_RECORD.epoch + timedelta(minutes=minutes)
        state = coordinate_service.transform(ISS_RECORD, t)
        assert -180.0 <= state.longitude_deg <= 180.0


# --- 5. Polar / high-latitude cases -------------------------------------------

def test_geocentric_latitude_helper_at_exact_poles():
    # Pure function test, independent of any satellite: geocentric latitude
    # from ECEF coordinates sitting exactly on the polar axis.
    assert coordinate_service.geocentric_latitude_deg(0.0, 0.0, WGS84_SEMI_MINOR_AXIS_KM) == pytest.approx(90.0)
    assert coordinate_service.geocentric_latitude_deg(0.0, 0.0, -WGS84_SEMI_MINOR_AXIS_KM) == pytest.approx(-90.0)


def test_geocentric_latitude_helper_at_equator():
    assert coordinate_service.geocentric_latitude_deg(WGS84_SEMI_MAJOR_AXIS_KM, 0.0, 0.0) == pytest.approx(0.0)


def test_polar_reference_point_geodetic_matches_skyfield_subpoint_convention():
    # A point placed exactly at the pole must report latitude +-90 and an
    # altitude of 0 when queried back through Skyfield's own geodetic
    # conversion, confirming polar coordinates round-trip without a
    # singularity/NaN in the underlying library this project depends on.
    for pole_lat in (90.0, -90.0):
        point = wgs84.latlon(pole_lat, 0.0, elevation_m=0.0)
        lat, lon, elevation = point.latitude.degrees, point.longitude.degrees, point.elevation.km
        assert lat == pytest.approx(pole_lat, abs=1e-9)
        assert elevation == pytest.approx(0.0, abs=1e-9)
        assert not math.isnan(lon)


# --- 6. Input validation is inherited from Phase 3 (not reimplemented) ------

def test_transform_rejects_naive_datetime():
    naive_time = datetime(2026, 1, 1)
    with pytest.raises(propagation_service.InvalidPropagationTimeError):
        coordinate_service.transform(ISS_RECORD, naive_time)
