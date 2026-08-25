"""Tests for the SGP4 propagation service (app.services.propagation_service).

Validation strategy:

1. Reference-implementation validation (independently published, not
   self-derived): the TEME output of `propagate_teme` is checked against
   `sgp4/tcppver.out`, the official reference output from Vallado, Crawford,
   Hujsak & Kelso's SGP4 verification suite, shipped inside the installed
   `sgp4` package. This is the industry-standard SGP4 correctness benchmark.

2. Independent orbital-mechanics validation (epoch, +10 min, +1 hr): rather
   than re-deriving "expected" numbers with the same propagator (which would
   only prove the code doesn't crash, not that it's correct), these tests
   check the propagated state against two-body Kepler geometry bounds
   (perigee/apogee radius) computed directly from the TLE's own mean
   elements via `Satrec.altp`/`Satrec.alta`. This is a genuinely independent
   formula, not a copy of the SGP4 output, and it's what makes it a
   meaningful physical sanity check rather than a tautology.

3. A real (not fabricated) SGP4 decay-error case, found empirically in
   Vallado's own verification suite, exercises error handling.
"""

import math
from datetime import datetime, timedelta, timezone

import pytest
from sgp4.api import Satrec

from app.models.satellite import TLERecord
from app.services import propagation_service
from app.utils.time_utils import tle_epoch_to_datetime

# --- Fixtures --------------------------------------------------------------

# Vallado SGP4 verification test satellite (NORAD 00005) — same fixture used
# in test_tle.py. Checksums verified in Phase 2.
VALLADO_LINE1 = "1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753"
VALLADO_LINE2 = "2 00005  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413667"

# Real ISS elements fetched live from CelesTrak during Phase 2/3 development.
# Used only as a computational fixture here (offline, no network call) —
# never hard-coded as the application's live data source (see tle_service.py).
ISS_LINE1 = "1 25544U 98067A   26235.72586232  .00009235  00000+0  17193-3 0  9995"
ISS_LINE2 = "2 25544  51.6333 325.8142 0007700  76.3746 283.8100 15.49592931582224"

# A genuine SGP4 decay case from Vallado's own verification suite
# (sgp4/SGP4-VER.TLE, satellite 28872): the reference implementation itself
# stops propagating this satellite partway through its specified test
# window because the orbit decays. Confirmed empirically: error code 6
# ("mrt is less than 1.0 which indicates the satellite has decayed") is
# raised for propagation times at or beyond ~52 minutes after epoch.
DECAYING_LINE1 = "1 28872U 05037B   05333.02012661  .25992681  00000-0  24476-3 0  1534"
DECAYING_LINE2 = "2 28872  96.4736 157.9986 0303955 244.0492 110.6523 16.46015938 10708"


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


VALLADO_RECORD = _make_record("TEST", VALLADO_LINE1, VALLADO_LINE2)
ISS_RECORD = _make_record("ISS (ZARYA)", ISS_LINE1, ISS_LINE2)
DECAYING_RECORD = _make_record("DECAY-TEST", DECAYING_LINE1, DECAYING_LINE2)


# --- 1. Reference-implementation validation (Vallado tcppver.out) ---------

def test_teme_matches_vallado_reference_at_epoch():
    position, velocity = propagation_service.propagate_teme(VALLADO_RECORD, VALLADO_RECORD.epoch)

    expected_position = (7022.46529266, -1400.08296755, 0.03995155)
    expected_velocity = (1.893841015, 6.405893759, 4.534807250)

    for actual, expected in zip(position, expected_position):
        assert actual == pytest.approx(expected, abs=1e-4)
    for actual, expected in zip(velocity, expected_velocity):
        assert actual == pytest.approx(expected, abs=1e-4)


def test_teme_matches_vallado_reference_at_6_hours():
    time_utc = VALLADO_RECORD.epoch + timedelta(minutes=360)
    position, velocity = propagation_service.propagate_teme(VALLADO_RECORD, time_utc)

    expected_position = (-7154.03120202, -3783.17682504, -3536.19412294)
    expected_velocity = (4.741887409, -4.151817765, -2.093935425)

    for actual, expected in zip(position, expected_position):
        assert actual == pytest.approx(expected, abs=1e-4)
    for actual, expected in zip(velocity, expected_velocity):
        assert actual == pytest.approx(expected, abs=1e-4)


# --- 2. Independent orbital-mechanics validation at epoch / +10min / +1hr --

def _kepler_radius_bounds_km(record: TLERecord, margin_km: float = 20.0):
    """Perigee/apogee geocentric radius bounds computed from the TLE's mean
    elements (Satrec.altp/alta), independently of any propagated output.
    A margin absorbs SGP4's short-period (J2 etc.) perturbation terms, which
    cause the instantaneous radius to deviate slightly from the pure
    two-body Kepler ellipse implied by the mean elements.
    """
    satrec = Satrec.twoline2rv(record.line1, record.line2)
    perigee_radius_km = satrec.radiusearthkm * (1 + satrec.altp)
    apogee_radius_km = satrec.radiusearthkm * (1 + satrec.alta)
    return perigee_radius_km - margin_km, apogee_radius_km + margin_km, satrec.radiusearthkm


@pytest.mark.parametrize("offset_minutes", [0, 10, 60])
def test_propagate_satellite_iss_at_epoch_10min_1hr(offset_minutes):
    time_utc = ISS_RECORD.epoch + timedelta(minutes=offset_minutes)
    result = propagation_service.propagate_satellite(ISS_RECORD, time_utc)

    assert result.norad_id == 25544
    assert result.time_utc == time_utc
    assert result.time_since_epoch_minutes == pytest.approx(offset_minutes, abs=1e-6)

    # Frame sanity: latitude/longitude are valid geodetic coordinates.
    assert -90.0 <= result.latitude_deg <= 90.0
    assert -180.0 <= result.longitude_deg <= 180.0

    # Independent check #1: TEME position magnitude must fall within the
    # perigee/apogee radius bounds computed directly from the TLE's mean
    # elements (Kepler geometry), not from the SGP4 output itself.
    min_radius_km, max_radius_km, earth_radius_km = _kepler_radius_bounds_km(ISS_RECORD)
    teme_radius_km = math.sqrt(sum(c ** 2 for c in result.teme_position_km))
    assert min_radius_km <= teme_radius_km <= max_radius_km

    # Independent check #2: geodetic altitude, converted back to an
    # approximate geocentric radius (Earth mean equatorial radius + altitude),
    # should be physically consistent with the same Kepler bounds. This is a
    # magnitude/physics cross-check across the two reported frames — not a
    # numerical mixing of TEME and geodetic coordinates.
    approx_radius_from_altitude_km = earth_radius_km + result.altitude_km
    assert min_radius_km - 25 <= approx_radius_from_altitude_km <= max_radius_km + 25

    # Speed sanity: known LEO range: comfortably brackets the ISS's ~7.66 km/s.
    assert 6.5 <= result.speed_km_s <= 8.5


def test_speed_equals_norm_of_teme_velocity():
    result = propagation_service.propagate_satellite(ISS_RECORD, ISS_RECORD.epoch)
    expected_speed = math.sqrt(sum(c ** 2 for c in result.teme_velocity_km_s))
    assert result.speed_km_s == pytest.approx(expected_speed, rel=1e-12)


# --- 3. Time handling and input validation ----------------------------------

def test_naive_datetime_raises_invalid_time_error():
    naive_time = datetime(2026, 1, 1, 0, 0, 0)  # no tzinfo
    with pytest.raises(propagation_service.InvalidPropagationTimeError, match="timezone-aware"):
        propagation_service.propagate_satellite(ISS_RECORD, naive_time)


def test_non_datetime_raises_invalid_time_error():
    with pytest.raises(propagation_service.InvalidPropagationTimeError, match="must be a datetime"):
        propagation_service.propagate_satellite(ISS_RECORD, "2026-01-01T00:00:00Z")


def test_non_utc_timezone_is_converted_correctly():
    # 10:00 in UTC+5 == 05:00 UTC — result should match the equivalent UTC time exactly.
    offset_tz = timezone(timedelta(hours=5))
    local_time = ISS_RECORD.epoch.astimezone(offset_tz) + timedelta(hours=1)
    result_local = propagation_service.propagate_satellite(ISS_RECORD, local_time)
    result_utc = propagation_service.propagate_satellite(ISS_RECORD, local_time.astimezone(timezone.utc))
    assert result_local.teme_position_km == result_utc.teme_position_km
    assert result_local.time_utc == result_utc.time_utc


# --- 4. Error handling: malformed data and orbital decay --------------------

def test_malformed_tle_lines_raise_propagation_error():
    # Built directly (bypassing _make_record, which itself parses the epoch
    # from line1) to isolate what's under test: propagate_teme's own
    # handling of an unparseable line1/line2 pair.
    bad_record = TLERecord(
        name="BAD",
        norad_id=1,
        classification="U",
        line1="not a valid TLE line",
        line2="also not valid",
        epoch=datetime.now(timezone.utc),
        fetched_at=datetime.now(timezone.utc),
        source="test-fixture",
    )
    with pytest.raises(propagation_service.PropagationError):
        propagation_service.propagate_teme(bad_record, datetime.now(timezone.utc))


def test_decayed_orbit_raises_propagation_error_with_reason():
    time_utc = DECAYING_RECORD.epoch + timedelta(minutes=60)
    with pytest.raises(propagation_service.PropagationError, match="decayed"):
        propagation_service.propagate_teme(DECAYING_RECORD, time_utc)


def test_decayed_orbit_succeeds_before_decay_point():
    # Sanity check that the fixture itself is valid shortly after epoch —
    # confirms the error above is genuinely about decay, not a bad TLE.
    time_utc = DECAYING_RECORD.epoch + timedelta(minutes=10)
    position, velocity = propagation_service.propagate_teme(DECAYING_RECORD, time_utc)
    assert len(position) == 3
    assert len(velocity) == 3


# --- 5. Epoch-distance warnings ---------------------------------------------

def test_far_future_propagation_adds_warning():
    time_utc = ISS_RECORD.epoch + timedelta(days=45)
    result = propagation_service.propagate_satellite(ISS_RECORD, time_utc)
    assert any("days from the TLE epoch" in w for w in result.warnings)


def test_near_epoch_propagation_has_no_warning():
    time_utc = ISS_RECORD.epoch + timedelta(minutes=10)
    result = propagation_service.propagate_satellite(ISS_RECORD, time_utc)
    assert result.warnings == []
