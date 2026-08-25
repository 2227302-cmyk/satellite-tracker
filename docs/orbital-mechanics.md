# Orbital Mechanics: TLE → SGP4 → Coordinate Transformation

This document explains the propagation and coordinate-transformation pipeline
implemented in `backend/app/services/propagation_service.py` (Phase 3) and
`backend/app/services/coordinate_service.py` (Phase 4). It will grow to cover
orbit/ground-track generation (Phase 5) and orbital parameters (Phase 6) as
those are built.

## Pipeline

```
 TLE / GP element set (CelesTrak)
        |
        |  sgp4.api.Satrec.sgp4()
        v
 TEME position & velocity            <-- Earth-centered, INERTIAL (non-rotating)
        |
        |  Skyfield: frame bias + precession/nutation (TEME -> ICRF),
        |  then Earth rotation angle / sidereal time (ICRF -> ITRS)
        v
 ECEF / ITRS position & velocity     <-- Earth-centered, EARTH-FIXED (rotates with the planet)
        |
        |  WGS84 ellipsoid inversion
        v
 Geodetic latitude, longitude, altitude
 (+ geocentric latitude, from ECEF x, y, z directly)
```

Each arrow is one specific, named transformation — not a vague "convert
coordinates" step. This matters because these frames disagree with each
other by amounts ranging from meters to thousands of kilometers depending on
which two you compare, and mixing them silently produces wrong answers that
look plausible.

## Frame and term definitions

| Term | Meaning | Where it's used here |
|---|---|---|
| **ECI** (Earth-Centered Inertial) | A general *category* of Earth-centered, non-rotating frames. Not itself precise — different ECI frames (J2000, GCRS, TEME, mean/true-of-date) disagree at the sub-km to multi-km level. | Used only in prose to describe the category; never as a field name. |
| **TEME** (True Equator, Mean Equinox) | The *specific* ECI frame SGP4 natively outputs. | `propagate_teme()`, `PropagationResult.teme_position_km`/`teme_velocity_km_s`, `CoordinateState.teme_*`. Validated to sub-mm agreement against the official Vallado/Crawford/Hujsak/Kelso SGP4 reference (`sgp4/tcppver.out`). |
| **ECEF** (Earth-Centered, Earth-Fixed) | General term for Cartesian frames that rotate with the solid Earth — a stationary ground point has constant coordinates. | Used interchangeably with ITRS in field names for readability. |
| **ITRS** (International Terrestrial Reference System) | The specific, rigorously defined ECEF realization this project actually computes (via Skyfield). | `coordinate_service.ecef_position_and_velocity()`, `CoordinateState.ecef_*`. |
| **Geocentric latitude** | Angle between the equatorial plane and the line from Earth's *center* to the point (Earth treated as a sphere). | `coordinate_service.geocentric_latitude_deg()`, `CoordinateState.geocentric_latitude_deg`. |
| **Geodetic latitude** | Angle between the equatorial plane and the *ellipsoid normal* at the point (WGS84). This is what GPS, maps, and every other latitude in this project means unless explicitly labeled geocentric. | `propagate_geodetic()`, `PropagationResult.latitude_deg`, `CoordinateState.geodetic_latitude_deg`. |
| **Longitude** | Identical in the geocentric and geodetic systems. | `longitude_deg` |
| **Altitude** | Height above the WGS84 reference ellipsoid — *not* terrain or sea level (no terrain/geoid model is used anywhere in this project). | `altitude_km` |

Geodetic and geocentric latitude are equal only at the equator and the
poles; the difference peaks at roughly **0.19 degrees (~11.5 arcminutes)**
near 45 degrees latitude, because the Earth is an oblate ellipsoid
(flattening ≈ 1/298.257), not a sphere. `tests/test_coordinates.py` checks
this difference is present at ISS's high-latitude passes and absent at the
equator.

## Time and Earth-orientation assumptions

- All times are UTC internally (`propagation_service.ensure_utc` rejects
  naive datetimes rather than guessing a timezone).
- Converting TEME to ITRS requires Earth's orientation at the requested
  instant: precession, nutation, sidereal time, and polar motion. This
  project uses Skyfield's `timescale(builtin=True)`, which supplies
  precession/nutation models and an approximate delta-T (UT1-UTC, accurate
  to a fraction of a second) **without** requiring a network download of
  IERS bulletins.
- **Polar motion is not applied** — it requires downloaded IERS
  finals2000A data, which this project deliberately avoids needing just to
  propagate an orbit. Polar motion's surface effect is well under 10
  meters, negligible next to SGP4/TLE propagation's own accuracy limits
  (typically hundreds of meters to kilometers, growing with distance from
  the TLE epoch). This is a documented simplification, not an oversight.

## What is *not* live data

Every value this pipeline produces is a **prediction** from a satellite's
last-known orbital elements (the TLE epoch), propagated forward or backward
with SGP4 — never live telemetry. Accuracy depends entirely on how far the
requested time is from that epoch; see `PropagationResult.warnings` and
Phase 2's TLE-epoch documentation in the root `README.md`.

## Validation approach

Two independent styles of check are used, deliberately not just one:

1. **Reference-implementation validation**: raw TEME output matched against
   the published Vallado/Crawford/Hujsak/Kelso SGP4 reference values
   (`tests/test_propagation.py`).
2. **Independent-formula validation**: orbital radius bounds derived from
   the TLE's own mean elements via Kepler two-body geometry
   (`Satrec.altp`/`alta`), and WGS84 reference points (equator, poles,
   ±180° longitude) computed via Skyfield's `wgs84.latlon()` — an
   authoritative geometric definition, not a number produced by this
   project's own propagation code (`tests/test_coordinates.py`).
