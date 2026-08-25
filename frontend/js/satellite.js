/**
 * satellite.js — orchestrates loading one satellite's current state:
 * fetches via api.js, then hands the results to globe.js (visuals) and
 * ui.js (info panel). This is the "select a satellite and see it on
 * Earth" workflow (Phase 8's requirement).
 */

async function selectSatellite(noradId, group) {
  setStatus(`Loading NORAD ${noradId}...`);
  try {
    const [satellite, position, parameters] = await Promise.all([
      Api.getSatellite(noradId, group),
      Api.getPosition(noradId, group),
      Api.getParameters(noradId, group),
    ]);

    renderSatelliteMarker(satellite.name, position.latitude_deg, position.longitude_deg, position.altitude_km);
    updateInfoPanel({ satellite, position, parameters });

    // Orbit/ground-track fetch is slower (many propagated points) — done
    // after the marker is already visible so the UI feels responsive.
    // This also (re)configures the animation clock for the new satellite
    // (see orbit.js / globe.js's configureSatelliteAnimation) — it always
    // starts paused, so reflect that in the Play/Pause buttons here.
    await loadOrbitAndGroundTrack(noradId, group, parameters.orbital_period_minutes);
    setAnimationControlsEnabled(true);
    setPlayPauseButtonState(false);

    // Fly after the orbit renders, so the camera frames the whole
    // trajectory rather than zooming in tight on a single point.
    flyToSatellite();

    setStatus(`Showing ${satellite.name} (NORAD ${satellite.norad_id})`);
    return { satellite, position, parameters };
  } catch (error) {
    console.error(error);
    setStatus(`Failed to load satellite ${noradId}: ${error.message}`, true);
    throw error;
  }
}
