/**
 * ui.js — DOM wiring: element lookups, populating controls, updating the
 * info panel, and status messages. No CesiumJS code and no fetch calls
 * live here — see globe.js and api.js respectively.
 */

const el = {
  categorySelect: () => document.getElementById("category-select"),
  satelliteSearch: () => document.getElementById("satellite-search"),
  satelliteSelect: () => document.getElementById("satellite-select"),
  satelliteSelectLabel: () => document.getElementById("satellite-select-label"),
  infoName: () => document.getElementById("info-name"),
  infoNorad: () => document.getElementById("info-norad"),
  infoAltitude: () => document.getElementById("info-altitude"),
  infoVelocity: () => document.getElementById("info-velocity"),
  infoLatitude: () => document.getElementById("info-latitude"),
  infoLongitude: () => document.getElementById("info-longitude"),
  infoInclination: () => document.getElementById("info-inclination"),
  infoEccentricity: () => document.getElementById("info-eccentricity"),
  infoPeriod: () => document.getElementById("info-period"),
  infoEpochAge: () => document.getElementById("info-epoch-age"),
  statusBar: () => document.getElementById("status-bar"),
  btnPlay: () => document.getElementById("btn-play"),
  btnPause: () => document.getElementById("btn-pause"),
  btnReset: () => document.getElementById("btn-reset"),
  speedSelect: () => document.getElementById("speed-select"),
  simTime: () => document.getElementById("sim-time"),
};

/**
 * Populate the satellite dropdown. Each <option>'s `data-group` carries
 * the satellite's *own* underlying CelesTrak group (SatelliteSummary.group
 * — see backend/app/api/schemas.py) — required because a category or a
 * search can span multiple different CelesTrak groups, so the frontend
 * can no longer assume every listed satellite came from the same group
 * (Phase 8/9 always assumed "stations"). app.js reads this back on
 * selection to call the per-satellite endpoints with the right group.
 */
function populateSatelliteDropdown(satellites) {
  const select = el.satelliteSelect();
  select.innerHTML = "";

  if (satellites.length === 0) {
    const option = document.createElement("option");
    option.textContent = "No satellites found";
    option.disabled = true;
    select.appendChild(option);
    return;
  }

  satellites
    .slice()
    .sort((a, b) => a.name.localeCompare(b.name))
    .forEach((satellite) => {
      const option = document.createElement("option");
      option.value = satellite.norad_id;
      option.dataset.group = satellite.group;
      option.textContent = `${satellite.name} (NORAD ${satellite.norad_id})`;
      select.appendChild(option);
    });
}

function populateCategoryDropdown(categories) {
  const select = el.categorySelect();
  select.innerHTML = "";
  categories.forEach((category) => {
    const option = document.createElement("option");
    option.value = category.key;
    option.textContent = category.label;
    select.appendChild(option);
  });
}

function updateSatelliteSelectLabel(count) {
  el.satelliteSelectLabel().textContent = `Satellite (${count} found)`;
}

/** (noradId, group) of the currently-selected dropdown option, or null if none. */
function getSelectedSatelliteRef() {
  const select = el.satelliteSelect();
  const option = select.selectedOptions[0];
  if (!option || !option.value) return null;
  return { noradId: Number(option.value), group: option.dataset.group };
}

function updateInfoPanel({ satellite, position, parameters }) {
  el.infoName().textContent = satellite.name;
  el.infoNorad().textContent = satellite.norad_id;
  el.infoAltitude().textContent = `${position.altitude_km.toFixed(2)} km`;
  el.infoVelocity().textContent = `${position.speed_km_s.toFixed(3)} km/s`;
  el.infoLatitude().textContent = `${position.latitude_deg.toFixed(4)}°`;
  el.infoLongitude().textContent = `${position.longitude_deg.toFixed(4)}°`;
  el.infoInclination().textContent = `${parameters.inclination_deg.toFixed(4)}°`;
  el.infoEccentricity().textContent = parameters.eccentricity.toFixed(6);
  el.infoPeriod().textContent = `${parameters.orbital_period_minutes.toFixed(2)} min`;
  el.infoEpochAge().textContent = `${satellite.epoch_age_days.toFixed(2)} days`;
}

function clearInfoPanel() {
  ["infoName", "infoNorad", "infoAltitude", "infoVelocity", "infoLatitude", "infoLongitude",
   "infoInclination", "infoEccentricity", "infoPeriod", "infoEpochAge"].forEach((key) => {
    el[key]().textContent = "—";
  });
}

function setStatus(message, isError = false) {
  const bar = el.statusBar();
  bar.textContent = message;
  bar.classList.toggle("status-error", isError);
}

// --- Phase 9: animation controls ---------------------------------------------

function setAnimationControlsEnabled(enabled) {
  [el.btnPlay(), el.btnPause(), el.btnReset(), el.speedSelect()].forEach((element) => {
    element.disabled = !enabled;
  });
}

function setPlayPauseButtonState(isPlaying) {
  el.btnPlay().classList.toggle("active", isPlaying);
  el.btnPause().classList.toggle("active", !isPlaying);
}

/** Update only the fields that reflect a single instant (not the orbit-wide parameters). */
function updateLivePositionFields(point) {
  if (!point) return;
  el.infoAltitude().textContent = `${point.altitude_km.toFixed(2)} km`;
  el.infoVelocity().textContent = `${point.speed_km_s.toFixed(3)} km/s`;
  el.infoLatitude().textContent = `${point.latitude_deg.toFixed(4)}°`;
  el.infoLongitude().textContent = `${point.longitude_deg.toFixed(4)}°`;
}

function updateSimTimeDisplay(date) {
  el.simTime().textContent = `${date.toISOString().replace("T", " ").slice(0, 19)} UTC`;
}
