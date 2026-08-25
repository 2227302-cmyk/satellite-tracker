"""Data models for time-ordered satellite trajectories (Phase 5) and
classical orbital parameters (Phase 6)."""

from datetime import datetime
from typing import List, Tuple

from pydantic import BaseModel, Field


class TrajectoryPoint(BaseModel):
    """A satellite's full transformed state at one instant within a trajectory.

    Mirrors `CoordinateState` (Phase 4) plus `speed_km_s`. Every point is
    produced by exactly one call to `coordinate_service.transform()` — see
    `app.services.orbit_service`. Frame definitions (TEME vs ECEF/ITRS vs
    geodetic) are documented in `app.services.coordinate_service` and
    `docs/orbital-mechanics.md` — not repeated here to avoid the two
    documents drifting out of sync.
    """

    time_utc: datetime = Field(description="UTC instant of this point")

    teme_position_km: Tuple[float, float, float] = Field(description="TEME (Earth-centered inertial), km")
    teme_velocity_km_s: Tuple[float, float, float] = Field(description="TEME (Earth-centered inertial), km/s")

    ecef_position_km: Tuple[float, float, float] = Field(description="ECEF/ITRS (Earth-fixed), km")
    ecef_velocity_km_s: Tuple[float, float, float] = Field(description="ECEF/ITRS (Earth-fixed), km/s")

    latitude_deg: float = Field(description="Geodetic latitude (WGS84) of the sub-satellite point, degrees")
    longitude_deg: float = Field(description="Longitude, degrees, -180 to 180")
    altitude_km: float = Field(description="Height above the WGS84 ellipsoid, km")

    speed_km_s: float = Field(description="Inertial orbital speed: magnitude of teme_velocity_km_s, km/s")


class Trajectory(BaseModel):
    """A time-ordered sequence of TrajectoryPoints for one satellite.

    `points` carries everything needed for a 3-D CesiumJS orbital path
    (via `teme_position_km` for an inertial view, or `ecef_position_km` for
    an Earth-fixed view) AND, via `orbit_service.ground_track_segments()`,
    a 2-D ground track (`latitude_deg`/`longitude_deg`). These are
    different visual products from the same underlying data:

      - The ORBITAL TRAJECTORY is the satellite's path through 3-D space.
      - The GROUND TRACK is the path of its sub-satellite point
        (latitude/longitude only) projected onto the Earth's surface.

    Use `ground_track_segments()` rather than `points` directly for 2-D
    rendering — it pre-splits the sequence at ±180° longitude crossings so
    a map renderer doesn't draw a spurious line across the whole map.
    """

    norad_id: int
    name: str
    start_time_utc: datetime
    end_time_utc: datetime
    step_seconds: float = Field(description="Requested time step between points, seconds")
    points: List[TrajectoryPoint]

    point_count: int = Field(
        description="len(points) — may be less than the requested count if propagation failed partway through"
    )
    min_altitude_km: float
    max_altitude_km: float

    warnings: List[str] = Field(
        default_factory=list,
        description="e.g. truncation because propagation failed partway through the requested window",
    )


class OrbitalParameters(BaseModel):
    """Classical orbital elements and derived parameters for one TLE, at its epoch.

    Computed by `app.services.orbital_parameters_service.compute_orbital_parameters()`.
    Every field below is documented there (and in that module's docstring)
    with which of three categories it falls into:

      1. Directly decoded from the TLE (unit-converted, not otherwise transformed).
      2. Derived from the TLE's classical/mean orbital elements via standard
         two-body formulas — using SGP4's own internally corrected
         semi-major axis, NOT a naive textbook calculation from the raw
         TLE mean motion (see the module docstring for why these differ).
      3. Calculated from a propagated state vector (position/velocity at a
         specific time) — NONE of this model's fields fall in this
         category; see `docs/orbital-mechanics.md` for why, and
         `tests/test_orbital_parameters.py` for a propagated-state
         cross-check used only for validation.

    These parameters describe the TLE's *mean* orbit at its epoch. They do
    not evolve with time the way a propagated position does — for where the
    satellite actually is at some other time, use the propagation/orbit
    services (Phases 3 and 5), not this model.
    """

    norad_id: int
    name: str
    epoch: datetime = Field(description="UTC epoch these elements are valid for (TLERecord.epoch)")

    # --- Category 1: directly from the TLE ---
    inclination_deg: float = Field(description="Orbital plane tilt from the equator, degrees, 0-180. Directly from TLE line 2.")
    raan_deg: float = Field(
        description="Right Ascension of the Ascending Node: orientation of the orbital plane around "
        "the equator, degrees, 0-360. Directly from TLE line 2."
    )
    eccentricity: float = Field(description="Orbit shape, 0 (circular) to <1 (elliptical). Directly from TLE line 2.")
    argument_of_perigee_deg: float = Field(
        description="Angle from the ascending node to perigee, within the orbital plane, degrees, 0-360. "
        "Directly from TLE line 2. Numerically ill-defined for a near-circular orbit (e ~ 0)."
    )
    mean_anomaly_deg: float = Field(
        description="Mean anomaly AT EPOCH ONLY, degrees, 0-360. Directly from TLE line 2. Does not by "
        "itself describe the satellite's position at any other time — use the propagation services for that."
    )
    mean_motion_rev_per_day: float = Field(
        description="TLE-encoded mean motion (Kozai convention), revolutions/day. Directly from TLE line 2. "
        "See the module docstring: this is NOT the same as a naive two-body Keplerian mean motion."
    )

    # --- Category 2: derived from the TLE's mean elements ---
    semi_major_axis_km: float = Field(
        description="Mean semi-major axis, km. Derived from SGP4's internally corrected mean motion "
        "(satrec.a), not from a naive Kepler's-third-law calculation on mean_motion_rev_per_day directly."
    )
    orbital_period_minutes: float = Field(
        description="T = 2*pi*sqrt(a^3/mu), minutes, using semi_major_axis_km and Earth's gravitational "
        "parameter mu. The idealized two-body period implied by the mean orbit — not a measurement of "
        "the actual propagated ground-track repeat time, which SGP4 perturbations shift slightly."
    )
    perigee_altitude_km: float = Field(
        description="a*(1-e) - R_earth, km, using semi_major_axis_km and eccentricity. The mean/theoretical "
        "closest-approach altitude implied by the TLE's mean elements, not the minimum altitude actually "
        "observed in a propagated trajectory (which differs slightly due to short-period perturbations)."
    )
    apogee_altitude_km: float = Field(
        description="a*(1+e) - R_earth, km. Same caveats as perigee_altitude_km."
    )
