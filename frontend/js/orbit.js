/**
 * orbit.js — fetches and renders the orbital trajectory + ground track for
 * the currently selected satellite, and configures its animation (Phase 9).
 * Orchestrates api.js (data) and globe.js (rendering); no Cesium viewer
 * setup and no DOM/info-panel code of its own.
 */

// The trajectory points for whichever satellite is currently loaded —
// shared with app.js's animation-tick handler (ui.js) so it can look up
// the satellite's live position at the current simulated time without a
// network call, and with satellite.js so it can label the initial state.
// This is a plain top-level `let`, not an ES module export, matching how
// globe.js already shares `satelliteEntity`/`orbitEntity` across files
// via plain <script> includes.
let currentTrajectoryPoints = [];

/**
 * Load one full orbit's trajectory and ground track, render both, and
 * configure the satellite marker to animate across that same trajectory
 * (see globe.js's configureSatelliteAnimation).
 *
 * `orbitalPeriodMinutes` (from /parameters, Phase 6) sizes the requested
 * duration so the drawn path — and the animation loop — is a complete
 * orbit rather than an arbitrary fixed window; falls back to 90 minutes
 * (roughly one LEO orbit) if it's not available for some reason.
 */
async function loadOrbitAndGroundTrack(noradId, group, orbitalPeriodMinutes) {
  const durationMinutes = orbitalPeriodMinutes && orbitalPeriodMinutes > 0 ? orbitalPeriodMinutes : 90;
  // ~180 samples per orbit: dense enough for a smooth path, far under the
  // backend's trajectory point-count safety cap (orbit_service.DEFAULT_MAX_POINTS).
  const stepSeconds = Math.max(Math.round((durationMinutes * 60) / 180), 5);

  const [orbit, groundTrack] = await Promise.all([
    Api.getOrbit(noradId, group, durationMinutes, stepSeconds),
    Api.getGroundTrack(noradId, group, durationMinutes, stepSeconds),
  ]);

  renderOrbitTrajectory(orbit.points);
  renderGroundTrack(groundTrack.segments);

  currentTrajectoryPoints = orbit.points;
  configureSatelliteAnimation(orbit.points);

  return { orbit, groundTrack };
}

/**
 * The trajectory point whose timestamp is closest to `date` — used to
 * drive the "live" info-panel fields (altitude/speed/lat/lon) from the
 * currently loaded trajectory as the animation clock advances, without
 * any additional network requests. A plain linear scan is used
 * deliberately: with ~180 points, a "clever" search isn't worth the
 * complexity, and the animation tick rate this is called from is already
 * throttled (see ui.js).
 */
function findNearestTrajectoryPoint(date, points) {
  if (points.length === 0) return null;

  const targetMs = date.getTime();
  let nearest = points[0];
  let smallestDiff = Math.abs(new Date(points[0].time_utc).getTime() - targetMs);

  for (let i = 1; i < points.length; i++) {
    const diff = Math.abs(new Date(points[i].time_utc).getTime() - targetMs);
    if (diff < smallestDiff) {
      smallestDiff = diff;
      nearest = points[i];
    }
  }
  return nearest;
}
