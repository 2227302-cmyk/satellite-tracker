# Validation (Phase 13)

This document explains how `backend/app/services/validation_service.py` checks
this project's SGP4 propagation and coordinate transformation against
independent references, what the results were, and — just as importantly —
what was **not** checked and why.

## Why validation matters here

Phases 3–6 built SGP4 propagation and coordinate transformation on top of the
`sgp4` and `skyfield` libraries rather than reimplementing the underlying
mathematics. That's the right engineering choice, but it doesn't by itself
prove the *wiring* around those libraries — unit conversions, frame handling,
epoch parsing — is correct. Validation closes that gap: it checks the
project's actual output against something computed independently of this
project's own code.

## Check 1: TEME propagation against the Vallado reference

**What it compares:** `propagation_service.propagate_teme()`'s output for
NORAD 5 ("TEST", the standard SGP4 verification satellite) at 13 instants —
its TLE epoch, then every 6 hours out to epoch + 72 hours — against the
official reference values published by Vallado, Crawford, Hujsak & Kelso in
their SGP4 verification suite. Those reference values are shipped as
`sgp4/tcppver.out` inside the installed `sgp4` package: the actual numerical
output of the *reference C++ implementation*, transcribed directly into
`validation_service.VALLADO_REFERENCE_POINTS` — not recomputed with this
project's own propagator. This is the same benchmark the aerospace software
community uses to validate any SGP4 implementation.

**Result:** across all 13 points, mean position error **5.0 µm**, maximum
**6.8 µm**, RMSE **5.2 µm**, over an orbit whose radius is roughly 7,000 km.
Velocity error: mean **0.54 µm/s**, maximum **0.77 µm/s**. These are at the
level of floating-point rounding noise, not a meaningful discrepancy — this
project's SGP4 wrapper reproduces the reference implementation's output to
the precision limits of double-precision arithmetic.

**Why this comparison is meaningful and not circular:** the reference numbers
were computed once, years ago, by a different program (a C++
implementation) and published as static data — evaluating our own code
against them cannot "helpfully" agree by construction. `tests/test_validation.py`
includes a check that *deliberately injects* a wrong reference value and
confirms the error metrics actually detect it (`position_error_km` for the
corrupted point dominates the max-error statistic) — proving the comparison
would catch a real discrepancy, not just report zero regardless of input.

## Check 2: WGS84 ellipsoid geometry

**What it compares:** `coordinate_service`'s geodetic↔ECEF conversion
(via Skyfield's `wgs84.latlon()`) at five known geodetic locations — the
equator at the prime meridian, both poles, and both signs of the ±180°
antimeridian — against the exact ECEF coordinates those locations must have
by the WGS84 ellipsoid's own defining constants (semi-major axis
a = 6378.137 km, inverse flattening 1/f = 298.257223563 — the 1984 World
Geodetic System's own definition, not derived from this project's code).

**Result:** mean error **7.1 × 10⁻¹³ km**, maximum **9.9 × 10⁻¹³ km** —
literally at the limit of double-precision floating point. Exact, as
expected for a correct implementation of a closed-form geometric definition.

**What this does and doesn't prove:** this validates that the coordinate
*transformation* — the ellipsoid math — is geometrically correct. It is not
a check of any specific satellite's computed ground position; see the next
section.

## What was not validated, and why

**No live satellite's ground position was compared against an independent
third-party tracking service** (e.g. a second, separately-implemented SGP4
propagator, or a commercial satellite-tracking API/website). None was
queried for this validation.

This is a deliberate, documented gap, not an oversight:

- CelesTrak itself was intermittently unreachable for extended periods
  during this project's development — confirmed directly via `curl`
  connectivity checks at the time, not assumed. Introducing a *second*
  network dependency for validation would have the same reliability problem.
- This project's own rules explicitly prohibit manufacturing validation
  results. Inventing a plausible-looking "independent" comparison number
  without actually having queried an independent source would violate that
  rule far more seriously than simply stating the gap.
- The two checks that *are* included (Vallado reference, WGS84 geometry)
  require no network access at all, so they run reliably in the automated
  test suite regardless of CelesTrak's availability — which is itself part
  of why they were chosen as this project's primary validation method.

If a live third-party comparison is added later, it belongs in
`validation_service.py` as a clearly-labeled third function, naming exactly
which external source it queried.

## Possible sources of discrepancy (in general)

The checks above show near-zero discrepancy for this project's specific
implementation, but it's worth understanding what *would* cause a
disagreement between two independently computed satellite positions in
general, since this matters when interpreting any future comparison
(including a live third-party one):

- **Different propagation epochs.** Comparing positions computed from TLEs
  with different epochs compares two different orbital-element snapshots,
  not two implementations of the same math — any difference would reflect
  orbital evolution and data staleness, not a bug.
- **Different orbital data.** Even TLEs for the same satellite issued
  minutes apart can differ slightly due to new tracking observations being
  incorporated.
- **Coordinate frame conventions.** TEME, GCRS/J2000, and various
  "true-of-date" frames disagree at the sub-kilometer level — a comparison
  that silently mixes frames will show a spurious discrepancy that has
  nothing to do with propagation accuracy (see `docs/orbital-mechanics.md`).
- **Earth orientation assumptions.** Polar motion, precession/nutation
  model choice, and UT1-UTC (delta-T) precision all affect the TEME→ECEF
  step; this project's own known simplification (no polar motion, see
  `coordinate_service.py`) is one example.
- **Time precision.** Sub-second differences in the instant being compared
  translate directly into a position difference of several km/s × that time
  offset for a LEO satellite.
- **Propagation model limitations.** SGP4 itself is an approximation
  (analytic perturbation theory); a comparison against a numerically
  integrated "truth" trajectory (not attempted here) would show growing
  disagreement with time since epoch, which is expected physics, not error.

## Reproducing this validation

```bash
cd backend
venv/Scripts/python -m pytest tests/test_validation.py -v
```

Or interactively:

```python
from app.services import validation_service

teme_report = validation_service.validate_teme_against_vallado_reference()
geometry_report = validation_service.validate_wgs84_ellipsoid_geometry()
```

Both return Pydantic models (`ValidationReport`, `GeometryValidationReport` in
`app/models/validation.py`) with the full per-point breakdown and
mean/max/RMSE summary statistics.
