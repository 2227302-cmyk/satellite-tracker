"""SGP4 orbital propagation service.

Pipeline:

    TLE lines --sgp4.api.Satrec.sgp4()--> TEME position/velocity (raw SGP4 output)
             --Skyfield EarthSatellite + wgs84.subpoint()--> geodetic lat/lon/altitude

This module calls the SGP4 algorithm through the `sgp4` and `skyfield`
libraries rather than reimplementing it — per the project's engineering
principle of relying on validated scientific libraries for the propagation
mathematics itself, while documenting precisely what each step produces.

Coordinate frames (do not mix these numerically):

  - TEME (True Equator, Mean Equinox): SGP4's native output frame. It is
    Earth-centered but *inertial* (non-rotating with the planet) — this is
    what `propagate_teme()` returns, unmodified from the `sgp4` library.
    This exact code path was validated against the official Vallado/
    Crawford/Hujsak/Kelso SGP4 reference implementation output
    (`sgp4/tcppver.out`, shipped with the installed `sgp4` package) to
    sub-millimeter agreement — see tests/test_propagation.py.

  - Geodetic latitude/longitude/altitude: derived by `propagate_geodetic()`
    via Skyfield, which internally converts the same TEME state to the
    ICRF frame, then to ITRS (Earth-fixed, i.e. conceptually the same
    family as ECEF), then inverts the WGS84 ellipsoid equation to get
    geodetic coordinates. Skyfield performs this using the *same*
    underlying `sgp4` propagator (its `EarthSatellite.model` is a
    `Satrec` instance), so both code paths trace back to one verified
    computation, then diverge only in which well-tested frame
    transformation is applied afterward.

This service performs orbit *prediction* from a satellite's last-known
orbital elements (the TLE epoch) — it is not live telemetry. The further
`time_utc` is from that epoch, the less trustworthy the result; see
`PropagationResult.warnings`.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import List, Tuple

from sgp4.api import SGP4_ERRORS, Satrec, jday
from skyfield.api import EarthSatellite, load, wgs84

from app.config import EPOCH_STALE_WARNING_DAYS
from app.models.satellite import PropagationResult, TLERecord

logger = logging.getLogger(__name__)


class PropagationError(RuntimeError):
    """Raised when SGP4 cannot produce a valid state vector for the requested time."""


class InvalidPropagationTimeError(ValueError):
    """Raised when the requested time is not a valid, timezone-aware UTC datetime."""


# Skyfield timescale, built once. `builtin=True` uses the data bundled with
# the library (leap seconds, approximate delta-T) instead of downloading
# IERS bulletins — sub-second timing accuracy, which is far tighter than
# SGP4's own error budget, so no network access is required for propagation
# (only Phase 2's TLE fetch needs the network).
_timescale = load.timescale(builtin=True)


def ensure_utc(time_utc: datetime) -> datetime:
    if not isinstance(time_utc, datetime):
        raise InvalidPropagationTimeError(f"time_utc must be a datetime, got {type(time_utc).__name__}.")
    if time_utc.tzinfo is None:
        raise InvalidPropagationTimeError(
            "time_utc must be timezone-aware (e.g. datetime.now(timezone.utc)); "
            "a naive datetime is ambiguous about which timezone it represents."
        )
    return time_utc.astimezone(timezone.utc)


def build_satrec(record: TLERecord) -> Satrec:
    """Parse and SGP4-initialize `record`'s TLE lines into a `Satrec`.

    Shared by `propagate_teme` (below) and
    `app.services.orbital_parameters_service` (Phase 6), so TLE parsing and
    SGP4 initialization happen in exactly one place. `Satrec.twoline2rv`
    also computes the mean orbital elements (semi-major axis, perigee/apogee
    altitude, etc.) that orbital_parameters_service reports — see that
    module for what's derived from them.
    """
    try:
        return Satrec.twoline2rv(record.line1, record.line2)
    except Exception as exc:
        raise PropagationError(
            f"Could not initialize SGP4 for '{record.name}' (NORAD {record.norad_id}): {exc}"
        ) from exc


def propagate_teme(
    record: TLERecord, time_utc: datetime
) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    """Raw SGP4 propagation: returns (position_km, velocity_km_s) in the TEME frame.

    Raises PropagationError if SGP4 cannot compute a valid state (e.g. the
    orbit has decayed by the requested time, or the underlying elements are
    numerically invalid at that point) or if the TLE lines are malformed.
    """
    time_utc = ensure_utc(time_utc)
    satrec = build_satrec(record)

    jd, fr = jday(
        time_utc.year, time_utc.month, time_utc.day,
        time_utc.hour, time_utc.minute, time_utc.second + time_utc.microsecond / 1e6,
    )
    error_code, position_km, velocity_km_s = satrec.sgp4(jd, fr)
    if error_code != 0:
        reason = SGP4_ERRORS.get(error_code, f"unknown SGP4 error code {error_code}")
        raise PropagationError(
            f"SGP4 propagation failed for '{record.name}' (NORAD {record.norad_id}) "
            f"at {time_utc.isoformat()}: {reason}"
        )
    return position_km, velocity_km_s


def compute_geocentric_position(record: TLERecord, time_utc: datetime):
    """Build Skyfield's `Geocentric` position for `record` at `time_utc`.

    This is the one Skyfield/SGP4 evaluation shared by `propagate_geodetic`
    (below) and `app.services.coordinate_service` (Phase 4), so that both
    the geodetic subpoint and the explicit ECEF/ITRS coordinates come from
    a single computation rather than two independent SGP4 calls. Most
    callers should use `propagate_teme`, `propagate_geodetic`, or
    `propagate_satellite` instead — this is a shared building block, not
    part of the primary public interface.
    """
    time_utc = ensure_utc(time_utc)
    try:
        satellite = EarthSatellite(record.line1, record.line2, record.name, _timescale)
        t = _timescale.from_datetime(time_utc)
        return satellite.at(t)
    except Exception as exc:
        raise PropagationError(
            f"Could not compute geocentric position for '{record.name}' (NORAD {record.norad_id}) "
            f"at {time_utc.isoformat()}: {exc}"
        ) from exc


def propagate_geodetic(record: TLERecord, time_utc: datetime) -> Tuple[float, float, float]:
    """Geodetic subpoint (latitude_deg, longitude_deg, altitude_km) via Skyfield + WGS84.

    This is a different coordinate frame from `propagate_teme`'s output —
    see the module docstring. Raises PropagationError under the same
    conditions as `propagate_teme` (it propagates the same TLE internally).
    """
    geocentric = compute_geocentric_position(record, time_utc)
    subpoint = wgs84.subpoint(geocentric)
    return subpoint.latitude.degrees, subpoint.longitude.degrees, subpoint.elevation.km


def propagate_satellite(record: TLERecord, time_utc: datetime) -> PropagationResult:
    """Full propagated state for one satellite at one UTC instant.

    Combines TEME position/velocity and geodetic latitude/longitude/altitude,
    both computed from `record` at `time_utc`. See PropagationResult and the
    module docstring for what each field means and which frame it is in.
    """
    time_utc = ensure_utc(time_utc)

    teme_position_km, teme_velocity_km_s = propagate_teme(record, time_utc)
    latitude_deg, longitude_deg, altitude_km = propagate_geodetic(record, time_utc)

    speed_km_s = math.sqrt(sum(component ** 2 for component in teme_velocity_km_s))
    minutes_since_epoch = (time_utc - record.epoch).total_seconds() / 60.0

    warnings: List[str] = []
    days_from_epoch = abs(minutes_since_epoch) / 1440.0
    if days_from_epoch > EPOCH_STALE_WARNING_DAYS:
        warnings.append(
            f"Requested time is {days_from_epoch:.1f} days from the TLE epoch "
            f"({record.epoch.isoformat()}); SGP4 accuracy degrades the further "
            f"propagation moves from epoch."
        )

    return PropagationResult(
        norad_id=record.norad_id,
        name=record.name,
        time_utc=time_utc,
        time_since_epoch_minutes=minutes_since_epoch,
        teme_position_km=teme_position_km,
        teme_velocity_km_s=teme_velocity_km_s,
        speed_km_s=speed_km_s,
        latitude_deg=latitude_deg,
        longitude_deg=longitude_deg,
        altitude_km=altitude_km,
        warnings=warnings,
    )
