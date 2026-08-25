"""Classical orbital elements and derived parameters, from a TLE at its epoch.

This module reuses `propagation_service.build_satrec()` (Phase 3) for TLE
parsing and SGP4 initialization — it does not re-parse TLE lines itself.
Everything it reports is either:

  1. Decoded directly from the TLE (inclination, RAAN, eccentricity,
     argument of perigee, mean anomaly, mean motion) — unit-converted from
     radians/TLE-native units to degrees or revolutions/day, nothing else.

  2. Derived from those mean elements via standard two-body formulas
     (semi-major axis, orbital period, perigee/apogee altitude) — but see
     the warning below about which mean motion this derivation actually uses.

Nothing here is calculated from a propagated state vector (position and
velocity at a specific time) — that would be a *different* kind of
computation (osculating elements from a state vector), not attempted by
this service. `tests/test_orbital_parameters.py` cross-checks these
"mean/theoretical" values against Phase 5's actually-propagated trajectory
purely for validation, not as something this service itself computes.

--- Why TLE mean motion is NOT a simple two-body Keplerian mean motion ---

The TLE's mean-motion field (line 2, columns 53-63) is the "Kozai mean
motion": one specific convention from Brouwer's artificial-satellite theory
as modified by Kozai, chosen because it's what the original NORAD tracking
software produced — not because it's the mean motion of an idealized
two-body Kepler orbit.

If you naively plug this value into the textbook formula

    a = (mu / n^2)^(1/3)          (n in rad/s, mu = Earth's GM)

you get a semi-major axis that is measurably wrong for a real TLE. For the
ISS TLE used in this project's tests, that naive calculation differs from
the value SGP4 actually uses internally by about **0.5 km** — small in
relative terms, but not negligible, and definitely not zero. This project
verified that difference numerically (see test_orbital_parameters.py)
before writing this module, rather than asserting it from memory.

SGP4 handles this correctly during initialization (Vallado's "un-Kozai"
procedure) and exposes the *correctly derived* semi-major axis as
`Satrec.a`. This module always uses `satrec.a` — never a hand-rolled
Kepler's-third-law calculation from the raw TLE mean motion — for
`semi_major_axis_km`, and derives `orbital_period_minutes`,
`perigee_altitude_km`, and `apogee_altitude_km` from that same corrected
`a`, so all four values are mutually consistent with each other and with
what SGP4 itself actually propagates.

`mean_motion_rev_per_day` is still reported (it's a directly-encoded TLE
field, useful on its own), but it must not be treated as interchangeable
with an idealized Keplerian mean motion computed from `semi_major_axis_km`
— they are related but not numerically identical, for the reason above.

Units: degrees for all angles, km for distances, minutes for the orbital
period, dimensionless for eccentricity and mean motion (revolutions/day).
"""

from __future__ import annotations

import math

from app.models.orbit import OrbitalParameters
from app.models.satellite import TLERecord
from app.services import propagation_service


def compute_orbital_parameters(record: TLERecord) -> OrbitalParameters:
    """Classical orbital elements and derived parameters for `record`, at its TLE epoch.

    Raises `propagation_service.PropagationError` if the TLE lines cannot
    be parsed/initialized by SGP4, or parse to non-physical elements — the
    same exception type and failure mode as malformed input to the
    propagation service, deliberately not a separate exception type for
    what is the same underlying problem.

    Note: `Satrec.twoline2rv()` itself is lenient — for lines that aren't
    valid TLE data at all, it does not raise; it silently defaults fields
    like mean motion to 0, which would otherwise produce a non-finite
    semi-major axis here. `propagate_teme()` happens to catch this at
    propagation time (via SGP4's own error codes), but this service never
    calls `.sgp4()`, so it checks the mean elements explicitly instead of
    silently returning nonsense.
    """
    satrec = propagation_service.build_satrec(record)

    if not (satrec.no_kozai > 0) or not (0.0 <= satrec.ecco < 1.0) or not math.isfinite(satrec.a):
        raise propagation_service.PropagationError(
            f"TLE for '{record.name}' (NORAD {record.norad_id}) does not contain valid orbital "
            f"elements (mean_motion_rad_per_min={satrec.no_kozai}, eccentricity={satrec.ecco}, "
            f"semi_major_axis_earth_radii={satrec.a}); cannot compute orbital parameters."
        )

    semi_major_axis_km = satrec.a * satrec.radiusearthkm
    perigee_altitude_km = satrec.altp * satrec.radiusearthkm
    apogee_altitude_km = satrec.alta * satrec.radiusearthkm
    orbital_period_minutes = 2 * math.pi * math.sqrt(semi_major_axis_km ** 3 / satrec.mu) / 60.0

    return OrbitalParameters(
        norad_id=record.norad_id,
        name=record.name,
        epoch=record.epoch,
        inclination_deg=math.degrees(satrec.inclo),
        raan_deg=math.degrees(satrec.nodeo),
        eccentricity=satrec.ecco,
        argument_of_perigee_deg=math.degrees(satrec.argpo),
        mean_anomaly_deg=math.degrees(satrec.mo),
        mean_motion_rev_per_day=satrec.no_kozai * 1440.0 / (2 * math.pi),
        semi_major_axis_km=semi_major_axis_km,
        orbital_period_minutes=orbital_period_minutes,
        perigee_altitude_km=perigee_altitude_km,
        apogee_altitude_km=apogee_altitude_km,
    )
