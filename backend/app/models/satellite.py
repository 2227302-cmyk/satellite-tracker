"""Data models for satellite orbital data (TLE/GP records) and propagated state."""

from datetime import datetime
from typing import Tuple

from pydantic import BaseModel, Field

from app.utils.time_utils import days_since


class TLERecord(BaseModel):
    """A single satellite's orbital elements as parsed from a CelesTrak TLE/GP record.

    This model carries the *raw* orbital data (the two TLE lines) plus enough
    metadata to know where it came from and how fresh it is. Derived
    quantities such as inclination, eccentricity, or orbital period are not
    stored here — those are computed from `line1`/`line2` by the propagation
    and orbit services in later phases, so there is exactly one source of
    truth for the orbital state.
    """

    name: str = Field(description="Satellite name, e.g. 'ISS (ZARYA)'")
    norad_id: int = Field(description="NORAD catalog number, a unique satellite identifier")
    classification: str = Field(description="'U' unclassified, 'C' classified, or 'S' secret")
    line1: str = Field(description="TLE line 1 (satellite number, epoch, drag terms, checksum)")
    line2: str = Field(description="TLE line 2 (orbital elements: inclination, RAAN, eccentricity, etc.)")
    epoch: datetime = Field(description="UTC time the orbital elements are valid for")
    fetched_at: datetime = Field(description="UTC time this record was retrieved (from CelesTrak or cache)")
    source: str = Field(description="Where this record came from, e.g. 'celestrak:stations'")

    @property
    def epoch_age_days(self) -> float:
        """How many days old this TLE's epoch is, relative to now. Larger means less accurate SGP4 output."""
        return days_since(self.epoch)


class PropagationResult(BaseModel):
    """A satellite's propagated state at one UTC instant.

    This is orbit *prediction* from SGP4, not live telemetry: it reflects
    where the satellite is expected to be based on the orbital elements in
    the source TLERecord (valid at `TLERecord.epoch`), propagated forward or
    backward in time to `time_utc`. Accuracy degrades as `time_utc` moves
    away from that epoch — see `warnings`.

    Two distinct coordinate frames are reported and must never be mixed
    numerically:
      - `teme_position_km` / `teme_velocity_km_s`: raw SGP4 output in TEME
        (True Equator, Mean Equinox) — an Earth-centered *inertial* frame.
      - `latitude_deg` / `longitude_deg` / `altitude_km`: the WGS84 geodetic
        sub-satellite point, derived via TEME -> ICRF -> ITRS (Earth-fixed)
        -> ellipsoid inversion.
    """

    norad_id: int
    name: str
    time_utc: datetime = Field(description="UTC instant this state was computed for")
    time_since_epoch_minutes: float = Field(
        description="Minutes between the TLE epoch and time_utc (negative if time_utc precedes epoch)"
    )

    teme_position_km: Tuple[float, float, float] = Field(
        description="Position (x, y, z) in the TEME frame — Earth-centered inertial, km. Raw SGP4 output."
    )
    teme_velocity_km_s: Tuple[float, float, float] = Field(
        description="Velocity (vx, vy, vz) in the TEME frame, km/s. Raw SGP4 output."
    )
    speed_km_s: float = Field(
        description="Inertial orbital speed: magnitude of the TEME velocity vector, km/s. "
        "This is NOT ground-track speed relative to Earth's rotating surface, which is "
        "lower by up to ~0.46 km/s (Earth's equatorial rotation speed) depending on latitude and heading."
    )

    latitude_deg: float = Field(description="Geodetic latitude of the sub-satellite point (WGS84), degrees, -90 to 90")
    longitude_deg: float = Field(description="Geodetic longitude of the sub-satellite point (WGS84), degrees, -180 to 180")
    altitude_km: float = Field(description="Height above the WGS84 reference ellipsoid, km")

    warnings: list[str] = Field(default_factory=list, description="Non-fatal accuracy or data-quality notices")


class CoordinateState(BaseModel):
    """Full Earth-referenced coordinate transformation of a satellite's state at one instant.

    Formalizes the transformation pipeline implemented in
    `app.services.coordinate_service`:

        TEME (inertial)  -->  ECEF/ITRS (Earth-fixed)  -->  WGS84 geodetic lat/lon/alt

    Three distinct coordinate frames appear here — see
    `coordinate_service`'s module docstring for full definitions of TEME,
    ECI, ECEF/ITRS, geocentric latitude, and geodetic latitude. Do not mix
    values across frames (e.g. do not combine a TEME position with an ECEF
    velocity, or treat geocentric and geodetic latitude as interchangeable).
    """

    norad_id: int
    name: str
    time_utc: datetime = Field(description="UTC instant this state was computed for")

    teme_position_km: Tuple[float, float, float] = Field(
        description="Position (x, y, z) in the TEME frame — Earth-centered inertial, km. Same value as PropagationResult.teme_position_km."
    )
    teme_velocity_km_s: Tuple[float, float, float] = Field(
        description="Velocity (vx, vy, vz) in the TEME frame, km/s."
    )

    ecef_position_km: Tuple[float, float, float] = Field(
        description="Position (x, y, z) in the ECEF/ITRS frame — Earth-fixed (rotates with the planet), km."
    )
    ecef_velocity_km_s: Tuple[float, float, float] = Field(
        description="Velocity (vx, vy, vz) in the ECEF/ITRS frame, km/s. This is velocity relative to "
        "Earth's rotating surface, so its magnitude is generally smaller than the TEME (inertial) speed."
    )

    geodetic_latitude_deg: float = Field(
        description="Latitude w.r.t. the WGS84 ellipsoid normal, degrees, -90 to 90. "
        "The standard latitude used for maps, GPS, and this project's ground tracks."
    )
    geocentric_latitude_deg: float = Field(
        description="Latitude w.r.t. Earth's center, degrees, -90 to 90 (treats Earth as a sphere). "
        "Differs from geodetic latitude by up to ~0.19 degrees at mid-latitudes due to WGS84 oblateness; "
        "identical to geodetic latitude only at the equator and poles."
    )
    longitude_deg: float = Field(
        description="Longitude, degrees, -180 to 180. Identical in both the geocentric and geodetic systems."
    )
    altitude_km: float = Field(description="Height above the WGS84 reference ellipsoid, km (not terrain/sea-level).")
