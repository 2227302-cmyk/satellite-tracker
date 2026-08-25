/**
 * globe.js — CesiumJS viewer setup and rendering.
 *
 * This module only draws what it's given; it makes no API calls of its
 * own (see api.js) and holds no satellite-selection logic (see
 * satellite.js / orbit.js). It uses no CesiumIon-hosted assets (no
 * default terrain, no Ion-based imagery) so the app runs without
 * requiring a Cesium Ion account/token — imagery comes from OpenStreetMap
 * and the globe is the plain WGS84 ellipsoid.
 *
 * Coordinate frames used here (do not swap these accidentally — see
 * docs/orbital-mechanics.md for full definitions):
 *   - The satellite marker/label uses GEODETIC lat/lon/altitude
 *     (Cesium.Cartesian3.fromDegrees), from the /position endpoint.
 *   - The 3-D orbital trajectory uses ECEF/ITRS x,y,z directly (Cesium's
 *     scene is Earth-fixed by default, so ECEF meters map onto it without
 *     any further transformation), from the /orbit endpoint.
 *   - The 2-D ground track uses GEODETIC lat/lon only, clamped to the
 *     globe surface, from the /ground-track endpoint's pre-split segments.
 *
 * Phase 9 (animation) drives the marker's position from a Cesium
 * `SampledPositionProperty` built from the same ECEF trajectory points
 * used for the orbital trajectory line — Cesium interpolates between the
 * actual propagated samples as `viewer.clock` advances, so the animated
 * position always traces back to real SGP4 output, never an arbitrary
 * or randomly-moved marker. Play/pause/speed/reset are thin wrappers over
 * `viewer.clock`'s own state (the officially correct CesiumJS mechanism
 * for this), not a hand-rolled animation loop.
 */

let viewer = null;
let satelliteEntity = null;
let orbitEntity = null;
let groundTrackEntities = [];

function initGlobe(containerId) {
  viewer = new Cesium.Viewer(containerId, {
    // `imageryProvider` was removed from Viewer's constructor options in
    // recent Cesium versions (deprecated 1.104, removed 1.107) in favor of
    // `baseLayer`, which takes an ImageryLayer rather than a bare provider.
    baseLayer: new Cesium.ImageryLayer(
      new Cesium.OpenStreetMapImageryProvider({ url: "https://tile.openstreetmap.org/" })
    ),
    baseLayerPicker: false,
    geocoder: false,
    homeButton: true,
    sceneModePicker: true,
    navigationHelpButton: false,
    fullscreenButton: false,
    timeline: false,
    animation: false,
    infoBox: false,
    selectionIndicator: false,
  });
  viewer.scene.globe.enableLighting = false;
  return viewer;
}

/** ECEF/ITRS position in km (as returned by the backend) -> Cesium Cartesian3 in meters. */
function ecefKmToCartesian3(ecefPositionKm) {
  const [x, y, z] = ecefPositionKm;
  return new Cesium.Cartesian3(x * 1000, y * 1000, z * 1000);
}

/** Place or move the satellite marker + label at a GEODETIC lat/lon/altitude. */
function renderSatelliteMarker(name, latitudeDeg, longitudeDeg, altitudeKm) {
  const position = Cesium.Cartesian3.fromDegrees(longitudeDeg, latitudeDeg, altitudeKm * 1000);

  if (satelliteEntity) {
    satelliteEntity.position = position;
    satelliteEntity.label.text = name;
    return satelliteEntity;
  }

  satelliteEntity = viewer.entities.add({
    name,
    position,
    point: {
      pixelSize: 10,
      color: Cesium.Color.YELLOW,
      outlineColor: Cesium.Color.BLACK,
      outlineWidth: 1,
    },
    label: {
      text: name,
      font: "14px sans-serif",
      fillColor: Cesium.Color.WHITE,
      outlineColor: Cesium.Color.BLACK,
      outlineWidth: 2,
      style: Cesium.LabelStyle.FILL_AND_OUTLINE,
      verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
      pixelOffset: new Cesium.Cartesian2(0, -12),
    },
  });
  return satelliteEntity;
}

/** Draw the 3-D orbital trajectory from a Trajectory's `points` (ECEF x,y,z). */
function renderOrbitTrajectory(points) {
  const positions = points.map((point) => ecefKmToCartesian3(point.ecef_position_km));

  if (orbitEntity) {
    viewer.entities.remove(orbitEntity);
  }
  orbitEntity = viewer.entities.add({
    name: "Orbital trajectory (ECEF)",
    polyline: {
      positions,
      width: 2,
      material: Cesium.Color.CYAN.withAlpha(0.85),
      arcType: Cesium.ArcType.NONE, // connect the actual sampled points directly, no great-circle interpolation
    },
  });
  return orbitEntity;
}

/** Draw the 2-D ground track from pre-split GroundTrackResponse segments (geodetic lat/lon). */
function renderGroundTrack(segments) {
  groundTrackEntities.forEach((entity) => viewer.entities.remove(entity));

  groundTrackEntities = segments.map((segment, index) => {
    const positions = segment.map((point) =>
      Cesium.Cartesian3.fromDegrees(point.longitude_deg, point.latitude_deg)
    );
    return viewer.entities.add({
      name: `Ground track segment ${index + 1}`,
      polyline: {
        positions,
        width: 2,
        material: Cesium.Color.ORANGE.withAlpha(0.9),
        clampToGround: true,
      },
    });
  });
  return groundTrackEntities;
}

/**
 * Fly the camera to frame the satellite's orbital path (preferred) or, if
 * the orbit hasn't been rendered yet, just the marker. Framing the orbit
 * rather than the marker alone avoids zooming in so close to a single
 * point that the trajectory/ground-track lines end up outside the view.
 *
 * Uses `zoomTo` rather than `flyTo`: both animate, but `flyTo`'s framing
 * heuristic (tuned for single points/small bounding volumes) tended to
 * pick a camera angle where the orbit's thin polyline was hard to see
 * against the full globe — `zoomTo` reliably fits the entity's actual
 * bounding sphere, verified visually during development.
 */
function flyToSatellite() {
  if (orbitEntity) {
    viewer.zoomTo(orbitEntity);
  } else if (satelliteEntity) {
    viewer.zoomTo(satelliteEntity);
  }
}

/** Remove all satellite-specific visuals (used when switching satellites cleanly). */
function clearSatelliteVisuals() {
  if (satelliteEntity) {
    viewer.entities.remove(satelliteEntity);
    satelliteEntity = null;
  }
  if (orbitEntity) {
    viewer.entities.remove(orbitEntity);
    orbitEntity = null;
  }
  groundTrackEntities.forEach((entity) => viewer.entities.remove(entity));
  groundTrackEntities = [];
}

// --- Phase 9: animation, driven by viewer.clock + a SampledPositionProperty ---

/**
 * Wire the satellite marker's position to a time-sampled property built
 * from `points` (the same trajectory points rendered as the orbit line),
 * and bound `viewer.clock` to that same time range. This is what makes
 * the marker move as the clock advances — every intermediate position
 * Cesium shows is interpolated *between actual SGP4-propagated samples*,
 * not invented.
 *
 * `LagrangePolynomialApproximation` (degree 5) is CesiumJS's standard,
 * documented interpolation choice for smoothly-curving orbital paths —
 * far better suited here than the default linear interpolation, since
 * consecutive samples are seconds to tens of seconds apart along a
 * curving orbit.
 */
function configureSatelliteAnimation(points) {
  if (!satelliteEntity || points.length === 0) {
    return;
  }

  const sampledPosition = new Cesium.SampledPositionProperty();
  sampledPosition.setInterpolationOptions({
    interpolationDegree: 5,
    interpolationAlgorithm: Cesium.LagrangePolynomialApproximation,
  });

  points.forEach((point) => {
    const time = Cesium.JulianDate.fromDate(new Date(point.time_utc));
    sampledPosition.addSample(time, ecefKmToCartesian3(point.ecef_position_km));
  });

  satelliteEntity.position = sampledPosition;

  const startTime = Cesium.JulianDate.fromDate(new Date(points[0].time_utc));
  const stopTime = Cesium.JulianDate.fromDate(new Date(points[points.length - 1].time_utc));

  viewer.clock.startTime = startTime.clone();
  viewer.clock.stopTime = stopTime.clone();
  viewer.clock.currentTime = startTime.clone();
  // Loop back to the start when playback reaches the end of the loaded
  // trajectory (one orbital period, per orbit.js's sizing) rather than
  // stopping — demonstrates the orbit's periodicity and needs no re-fetch.
  viewer.clock.clockRange = Cesium.ClockRange.LOOP_STOP;
  viewer.clock.shouldAnimate = false; // require an explicit Play; never auto-starts
}

function setAnimationPlaying(isPlaying) {
  viewer.clock.shouldAnimate = isPlaying;
}

function isAnimationPlaying() {
  return viewer.clock.shouldAnimate;
}

function setAnimationSpeedMultiplier(multiplier) {
  viewer.clock.multiplier = multiplier;
}

function resetAnimationToStart() {
  viewer.clock.currentTime = viewer.clock.startTime.clone();
}

/** Register a callback fired on every clock tick, receiving the current JS Date (UTC). */
function onAnimationTick(callback) {
  viewer.clock.onTick.addEventListener((clock) => {
    callback(Cesium.JulianDate.toDate(clock.currentTime));
  });
}
