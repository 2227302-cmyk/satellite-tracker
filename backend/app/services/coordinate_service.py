"""Earth-fixed coordinate transformation service.

This module formalizes and extends the coordinate transformation that
`app.services.propagation_service` already performs internally, and
explicitly exposes the ECEF/ITRS intermediate frame that Phase 3 computed
but never returned. It reuses Phase 3's `propagate_teme` and
`propagate_geodetic` directly rather than recomputing TEME or the WGS84
geodetic subpoint — see `transform()` below.

Transformation pipeline:

    SGP4 / TEME position & velocity   (Earth-centered, INERTIAL)
                |
                |  Skyfield: frame bias + precession/nutation (TEME -> ICRF),
                |  then Earth rotation angle / sidereal time (ICRF -> ITRS)
                v
    ECEF / ITRS position & velocity   (Earth-centered, EARTH-FIXED)
                |
                |  WGS84 ellipsoid inversion
                v
    Geodetic latitude, longitude, altitude
    (+ geocentric latitude, derived directly from ECEF x, y, z)

Definitions — these terms are related but NOT interchangeable:

  ECI (Earth-Centered Inertial): a general category of reference frames
    that are centered on the Earth but do not rotate with it. "ECI" names
    the *category*; it is not itself a fully specified frame (different ECI
    frames — J2000, GCRS, TEME, mean-of-date, true-of-date — disagree with
    each other at the sub-kilometer to multi-kilometer level depending on
    epoch, because they use different precession/nutation conventions).

  TEME (True Equator, Mean Equinox): the *specific* ECI frame that SGP4
    natively outputs. This is what `propagation_service.propagate_teme()`
    returns, unmodified. Because "ECI" is ambiguous but TEME is exact, this
    project always says "TEME" for SGP4's inertial output and reserves
    "ECI" only for describing the general category in prose.

  ECEF (Earth-Centered, Earth-Fixed): a general term for Cartesian frames
    that rotate with the solid Earth, so a stationary ground point has
    constant coordinates in them.

  ITRS (International Terrestrial Reference System): the specific,
    rigorously defined ECEF realization used here (via Skyfield). This
    project uses "ECEF" and "ITRS" together/interchangeably in field names
    for readability, but always means this specific, standard realization
    — never an approximate or ad hoc Earth-fixed frame.

  Geocentric latitude: angle between the equatorial plane and the line from
    Earth's *center* to the point, treating Earth as a sphere.

  Geodetic latitude: angle between the equatorial plane and the *ellipsoid
    normal* at the point (WGS84) — this is what GPS, maps, and every other
    field in this project's output (ground tracks, observer input in later
    phases) means by "latitude" unless explicitly labeled geocentric.
    Geodetic and geocentric latitude are equal only at the equator and the
    poles; they differ by up to ~0.19 degrees (~11.5 arcminutes) at
    mid-latitudes because the Earth is an oblate ellipsoid, not a sphere.

  Longitude: identical in the geocentric and geodetic systems — the
    sphere/ellipsoid distinction only affects latitude and radius/height.

  Altitude: height above the WGS84 reference ellipsoid. This is NOT height
    above local terrain or mean sea level (no terrain/geoid model is used
    anywhere in this project).

Time and Earth-orientation assumptions:

  - All times are UTC (see `propagation_service._ensure_utc`).
  - The TEME -> ITRS rotation requires Earth's orientation at the requested
    instant: precession, nutation, sidereal time (Earth's rotation angle),
    and polar motion. This service uses Skyfield's `timescale(builtin=True)`
    (see propagation_service.py), which supplies precession/nutation models
    and an approximate delta-T (UT1-UTC, accurate to a fraction of a
    second) without requiring a network download of IERS bulletins.
  - Polar motion (the few-hundred-millisecond-of-arc wobble of Earth's
    rotation axis relative to the crust) is NOT applied, because it comes
    only from downloaded IERS finals2000A data, which this service
    deliberately avoids requiring for propagation. Polar motion's surface
    effect is sub-10-meter, negligible next to the accuracy limits of
    SGP4/TLE propagation itself (typically hundreds of meters to kilometers
    even near epoch) — but it is a real, documented simplification, not an
    oversight.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Tuple

from skyfield.framelib import itrs

from app.models.satellite import CoordinateState, TLERecord
from app.services import propagation_service


def ecef_position_and_velocity(
    record: TLERecord, time_utc: datetime
) -> Tuple[Tuple[float, float, float], Tuple[float, float, float]]:
    """ECEF/ITRS (x, y, z) position (km) and (vx, vy, vz) velocity (km/s).

    Derived from the same Skyfield geocentric computation Phase 3 already
    performs for the geodetic subpoint (see
    `propagation_service.compute_geocentric_position`), so this does not
    trigger a second independent SGP4 evaluation.
    """
    geocentric = propagation_service.compute_geocentric_position(record, time_utc)
    position, velocity = geocentric.frame_xyz_and_velocity(itrs)
    return position.km, velocity.km_per_s


def geocentric_latitude_deg(ecef_x_km: float, ecef_y_km: float, ecef_z_km: float) -> float:
    """Geocentric (spherical) latitude, degrees, from ECEF/ITRS Cartesian coordinates.

    Plain spherical trigonometry (angle of the position vector above the
    equatorial plane) — deliberately NOT the WGS84 ellipsoid inversion,
    which is what makes it different from geodetic latitude. See the
    module docstring.
    """
    equatorial_radius_km = math.hypot(ecef_x_km, ecef_y_km)
    return math.degrees(math.atan2(ecef_z_km, equatorial_radius_km))


def transform(record: TLERecord, time_utc: datetime) -> CoordinateState:
    """Full TEME -> ECEF -> geodetic transformation for one satellite at one UTC instant.

    Reuses Phase 3's `propagate_teme` (TEME position/velocity) and
    `propagate_geodetic` (WGS84 geodetic lat/lon/alt) verbatim, and adds
    the ECEF/ITRS position+velocity and geocentric latitude that Phase 3
    did not expose.
    """
    time_utc = propagation_service.ensure_utc(time_utc)

    teme_position_km, teme_velocity_km_s = propagation_service.propagate_teme(record, time_utc)
    geodetic_latitude, longitude_deg, altitude_km = propagation_service.propagate_geodetic(record, time_utc)
    ecef_position_km, ecef_velocity_km_s = ecef_position_and_velocity(record, time_utc)
    geocentric_latitude = geocentric_latitude_deg(*ecef_position_km)

    return CoordinateState(
        norad_id=record.norad_id,
        name=record.name,
        time_utc=time_utc,
        teme_position_km=teme_position_km,
        teme_velocity_km_s=teme_velocity_km_s,
        ecef_position_km=ecef_position_km,
        ecef_velocity_km_s=ecef_velocity_km_s,
        geodetic_latitude_deg=geodetic_latitude,
        geocentric_latitude_deg=geocentric_latitude,
        longitude_deg=longitude_deg,
        altitude_km=altitude_km,
    )
