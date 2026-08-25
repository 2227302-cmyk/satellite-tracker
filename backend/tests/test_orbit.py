"""Tests for the trajectory generation service (app.services.orbit_service).

Every trajectory point is produced by `coordinate_service.transform()`
(Phase 4), which itself reuses Phase 3's propagation verbatim — these tests
focus on what orbit_service actually adds: time-grid generation, input
validation, trajectory-level metadata, and ground-track segmentation. They
deliberately don't re-verify SGP4/coordinate correctness itself (that's
covered in test_propagation.py / test_coordinates.py).
"""

from datetime import datetime, timedelta, timezone

import pytest
from sgp4.api import Satrec

from app.models.satellite import TLERecord
from app.services import orbit_service, propagation_service
from app.utils.time_utils import tle_epoch_to_datetime

# Real ISS elements, same fixture used in test_propagation.py / test_coordinates.py.
ISS_LINE1 = "1 25544U 98067A   26235.72586232  .00009235  00000+0  17193-3 0  9995"
ISS_LINE2 = "2 25544  51.6333 325.8142 0007700  76.3746 283.8100 15.49592931582224"

# Genuine SGP4 decay case from Vallado's own verification suite (same
# fixture used in test_propagation.py) — decays at ~52 minutes after epoch.
DECAYING_LINE1 = "1 28872U 05037B   05333.02012661  .25992681  00000-0  24476-3 0  1534"
DECAYING_LINE2 = "2 28872  96.4736 157.9986 0303955 244.0492 110.6523 16.46015938 10708"


def _make_record(name: str, line1: str, line2: str) -> TLERecord:
    epoch = tle_epoch_to_datetime(line1)
    return TLERecord(
        name=name, norad_id=int(line1[2:7]), classification=line1[7],
        line1=line1, line2=line2, epoch=epoch, fetched_at=epoch, source="test-fixture",
    )


ISS_RECORD = _make_record("ISS (ZARYA)", ISS_LINE1, ISS_LINE2)
DECAYING_RECORD = _make_record("DECAY-TEST", DECAYING_LINE1, DECAYING_LINE2)


# --- Point count / time grid -------------------------------------------------

def test_point_count_matches_requested_for_exact_multiple():
    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=10), step_seconds=60
    )
    # 10 minutes / 60s step = 10 intervals -> 11 points (start inclusive, end inclusive)
    assert trajectory.point_count == 11
    assert len(trajectory.points) == 11


def test_generate_trajectory_for_duration_matches_explicit_end_time():
    duration = timedelta(minutes=20)
    via_duration = orbit_service.generate_trajectory_for_duration(
        ISS_RECORD, ISS_RECORD.epoch, duration, step_seconds=30
    )
    via_explicit = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + duration, step_seconds=30
    )
    assert via_duration.point_count == via_explicit.point_count
    assert [p.time_utc for p in via_duration.points] == [p.time_utc for p in via_explicit.points]


# --- Time ordering ------------------------------------------------------------

def test_points_are_strictly_time_ordered():
    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=30), step_seconds=45
    )
    times = [p.time_utc for p in trajectory.points]
    assert times == sorted(times)
    assert len(set(times)) == len(times)  # no duplicate timestamps


def test_points_never_exceed_end_time():
    end = ISS_RECORD.epoch + timedelta(minutes=10)
    trajectory = orbit_service.generate_trajectory(ISS_RECORD, ISS_RECORD.epoch, end, step_seconds=70)
    assert all(p.time_utc <= end for p in trajectory.points)


# --- Position actually changes over time --------------------------------------

def test_satellite_position_changes_between_points():
    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=10), step_seconds=60
    )
    positions = [p.teme_position_km for p in trajectory.points]
    assert len(set(positions)) == len(positions)  # every point distinct
    assert positions[0] != positions[-1]


# --- Latitude/longitude/altitude bounds ----------------------------------------

def test_all_points_within_valid_lat_lon_bounds():
    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=120), step_seconds=60
    )
    for point in trajectory.points:
        assert -90.0 <= point.latitude_deg <= 90.0
        assert -180.0 <= point.longitude_deg <= 180.0
        # ISS inclination (51.6333 deg) bounds the *geocentric* declination
        # of the position vector, not geodetic latitude directly — geodetic
        # latitude can exceed it by up to the geocentric/geodetic offset
        # (~0.19 deg at mid-latitudes, see test_coordinates.py), so the
        # bound here is inclination + a margin for that, not inclination itself.
        assert abs(point.latitude_deg) <= 51.6333 + 0.25


def test_altitude_within_independent_kepler_bounds():
    # Same independent-formula validation style as Phase 3/4: perigee/apogee
    # radius from the TLE's own mean elements (Satrec.altp/alta), not from
    # the propagator's own output.
    satrec = Satrec.twoline2rv(ISS_LINE1, ISS_LINE2)
    min_expected = satrec.radiusearthkm * (1 + satrec.altp) - satrec.radiusearthkm - 20
    max_expected = satrec.radiusearthkm * (1 + satrec.alta) - satrec.radiusearthkm + 20

    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=120), step_seconds=60
    )
    for point in trajectory.points:
        assert min_expected <= point.altitude_km <= max_expected


def test_min_max_altitude_metadata_matches_points():
    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=120), step_seconds=60
    )
    altitudes = [p.altitude_km for p in trajectory.points]
    assert trajectory.min_altitude_km == min(altitudes)
    assert trajectory.max_altitude_km == max(altitudes)


# --- Longitude discontinuity at the antimeridian -------------------------------

def test_ground_track_segments_split_at_dateline_crossing():
    # A ~93-minute ISS orbit will cross the +-180 antimeridian roughly once.
    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=90), step_seconds=60
    )
    segments = orbit_service.ground_track_segments(trajectory)

    assert len(segments) >= 2  # at least one crossing occurred
    total_points_in_segments = sum(len(segment) for segment in segments)
    assert total_points_in_segments == trajectory.point_count

    # Within each segment, consecutive longitude jumps must be small (no
    # wraparound hidden inside a segment).
    for segment in segments:
        for previous, current in zip(segment, segment[1:]):
            assert abs(current.longitude_deg - previous.longitude_deg) <= 180.0

    # Between two consecutive segments, the raw (unsplit) points list must
    # actually show a >180 degree jump at that boundary — confirms the
    # split happened at a real seam crossing, not an arbitrary point.
    boundary_index = len(segments[0])
    raw_points = trajectory.points
    jump = abs(raw_points[boundary_index].longitude_deg - raw_points[boundary_index - 1].longitude_deg)
    assert jump > 180.0


def test_ground_track_segments_of_short_trajectory_is_single_segment():
    # Short enough that no antimeridian crossing occurs.
    trajectory = orbit_service.generate_trajectory(
        ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=2), step_seconds=30
    )
    segments = orbit_service.ground_track_segments(trajectory)
    assert len(segments) == 1
    assert len(segments[0]) == trajectory.point_count


# --- Invalid time ranges / steps ------------------------------------------------

def test_end_before_start_raises():
    with pytest.raises(orbit_service.InvalidTrajectoryRequestError, match="must be after"):
        orbit_service.generate_trajectory(
            ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch - timedelta(minutes=5), step_seconds=60
        )


def test_end_equal_to_start_raises():
    with pytest.raises(orbit_service.InvalidTrajectoryRequestError, match="must be after"):
        orbit_service.generate_trajectory(ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch, step_seconds=60)


@pytest.mark.parametrize("bad_step", [0, -10, -0.5])
def test_non_positive_step_raises(bad_step):
    with pytest.raises(orbit_service.InvalidTrajectoryRequestError, match="step_seconds must be"):
        orbit_service.generate_trajectory(
            ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=10), step_seconds=bad_step
        )


def test_non_numeric_step_raises():
    with pytest.raises(orbit_service.InvalidTrajectoryRequestError, match="step_seconds must be"):
        orbit_service.generate_trajectory(
            ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(minutes=10), step_seconds="60"
        )


def test_naive_datetime_rejected():
    with pytest.raises(propagation_service.InvalidPropagationTimeError):
        orbit_service.generate_trajectory(
            ISS_RECORD, datetime(2026, 1, 1), datetime(2026, 1, 1, 1), step_seconds=60
        )


def test_excessive_point_count_raises():
    with pytest.raises(orbit_service.InvalidTrajectoryRequestError, match="exceeding the safety limit"):
        orbit_service.generate_trajectory(
            ISS_RECORD, ISS_RECORD.epoch, ISS_RECORD.epoch + timedelta(hours=1), step_seconds=1, max_points=100
        )


def test_invalid_duration_raises():
    with pytest.raises(orbit_service.InvalidTrajectoryRequestError, match="duration must be"):
        orbit_service.generate_trajectory_for_duration(
            ISS_RECORD, ISS_RECORD.epoch, timedelta(seconds=-30), step_seconds=60
        )


# --- Propagation failure handling -----------------------------------------------

def test_decay_partway_through_truncates_with_warning():
    trajectory = orbit_service.generate_trajectory(
        DECAYING_RECORD,
        DECAYING_RECORD.epoch,
        DECAYING_RECORD.epoch + timedelta(minutes=60),
        step_seconds=300,  # 5 min steps: points at 0,5,10,...,55,60 min; decay hits ~52 min
    )
    assert 0 < trajectory.point_count < 13  # fewer than the 13 points that would span the full window
    assert any("Trajectory truncated" in w for w in trajectory.warnings)
    # Every point that *was* generated must be genuinely before the decay point.
    assert trajectory.points[-1].time_utc < DECAYING_RECORD.epoch + timedelta(minutes=60)


def test_decay_on_first_point_raises():
    # Start already past the known decay point (~52 min) so the very first
    # requested point fails — nothing usable to return, so this must raise
    # rather than silently returning an empty trajectory.
    start = DECAYING_RECORD.epoch + timedelta(minutes=55)
    with pytest.raises(propagation_service.PropagationError):
        orbit_service.generate_trajectory(
            DECAYING_RECORD, start, start + timedelta(minutes=10), step_seconds=60
        )
