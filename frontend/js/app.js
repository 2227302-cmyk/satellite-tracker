/**
 * app.js — application entry point. Wires api.js, globe.js, ui.js,
 * satellite.js, and orbit.js together on page load. No orbital-mechanics
 * or Cesium-drawing logic of its own.
 */

// Initial category shown on load — matches Phase 8/9's original default
// (the "stations" CelesTrak group, ISS auto-selected). The full category
// list itself is never hard-coded here: it's fetched from
// GET /api/categories (app.config.CATEGORIES on the backend), per Phase
// 10's requirement to avoid UI-only classification labels.
const DEFAULT_CATEGORY = "space_stations";

const SEARCH_DEBOUNCE_MS = 300;
const SEARCH_RESULT_LIMIT = 100;

// How often (ms of real wall-clock time) the "live" info-panel fields and
// simulated-time readout refresh from the animation clock. The clock
// itself ticks every rendered frame (~60/s); throttling the DOM/text
// updates avoids needless layout work without affecting the marker's own
// smooth per-frame motion, which Cesium drives independently.
const LIVE_UPDATE_INTERVAL_MS = 200;

let currentCategory = DEFAULT_CATEGORY;

// Monotonically increasing token guarding the satellite dropdown against
// out-of-order responses: a category switch and a debounced search both
// populate the same dropdown, and without this a slower *earlier* request
// (e.g. a large category's fetch) can resolve *after* a faster *later*
// one and overwrite it with stale results. Every write checks it's still
// the most recently issued request before touching the DOM.
let dropdownRequestToken = 0;

function wireAnimationControls() {
  el.btnPlay().addEventListener("click", () => {
    setAnimationPlaying(true);
    setPlayPauseButtonState(true);
  });

  el.btnPause().addEventListener("click", () => {
    setAnimationPlaying(false);
    setPlayPauseButtonState(false);
  });

  el.btnReset().addEventListener("click", () => {
    resetAnimationToStart();
  });

  el.speedSelect().addEventListener("change", (event) => {
    setAnimationSpeedMultiplier(Number(event.target.value));
  });
  setAnimationSpeedMultiplier(Number(el.speedSelect().value));

  let lastUpdateMs = 0;
  onAnimationTick((currentDate) => {
    const nowMs = Date.now();
    if (nowMs - lastUpdateMs < LIVE_UPDATE_INTERVAL_MS) {
      return;
    }
    lastUpdateMs = nowMs;

    updateSimTimeDisplay(currentDate);
    const nearestPoint = findNearestTrajectoryPoint(currentDate, currentTrajectoryPoints);
    updateLivePositionFields(nearestPoint);
  });
}

/**
 * Fetch a category's satellites and populate the dropdown — but only if no
 * newer dropdown-populating request (another category load, or a search)
 * has been issued since this one started. Returns the list regardless (the
 * caller may still need it, e.g. to pick a default selection), but skips
 * the DOM write when stale.
 */
async function loadCategorySatellites(category) {
  const requestToken = ++dropdownRequestToken;
  const list = await Api.listSatellites({ category });
  if (requestToken === dropdownRequestToken) {
    populateSatelliteDropdown(list.satellites);
    updateSatelliteSelectLabel(list.count);
  }
  return list.satellites;
}

/**
 * Search by name/NORAD ID across the broad "active" satellite catalog —
 * deliberately NOT scoped to the currently selected category, since some
 * categories (e.g. "communications") intentionally exclude huge
 * constellations like Starlink from their browsable listing for UI/
 * performance reasons (see backend/app/config.py's CATEGORIES comment),
 * but a search should still be able to find them by name. "Category" is
 * for browsing a curated bucket; "Search" is for finding anything by
 * name/ID regardless of category. An empty query reverts to the current
 * category's full listing.
 */
async function runSearch(query) {
  const requestToken = ++dropdownRequestToken;

  // The "active" catalog (this search's scope) is large (order 10,000+
  // satellites) and can take several seconds to fetch on a cold cache —
  // shown explicitly rather than leaving the old dropdown looking
  // unchanged/stuck with no feedback while that happens.
  if (query.trim()) {
    setStatus(`Searching for "${query.trim()}"...`);
  }

  const satellites = query.trim()
    ? (await Api.searchSatellites(query, { limit: SEARCH_RESULT_LIMIT })).satellites
    : (await Api.listSatellites({ category: currentCategory })).satellites;

  if (requestToken !== dropdownRequestToken) {
    return; // a newer search or category switch has since been issued; discard this stale response
  }
  populateSatelliteDropdown(satellites);
  updateSatelliteSelectLabel(satellites.length);
  if (query.trim()) {
    setStatus(`Found ${satellites.length} match(es) for "${query.trim()}" — pick one from the list.`);
  }
}

function wireSearchAndCategoryControls() {
  const select = el.satelliteSelect();
  let searchDebounceTimer = null;

  select.addEventListener("change", () => {
    const ref = getSelectedSatelliteRef();
    if (ref) {
      selectSatellite(ref.noradId, ref.group);
    }
  });

  el.categorySelect().addEventListener("change", async (event) => {
    clearTimeout(searchDebounceTimer); // a pending search from the old category must not resolve into the new one
    currentCategory = event.target.value;
    el.satelliteSearch().value = "";
    setStatus(`Loading ${currentCategory} satellites...`);
    try {
      const satellites = await loadCategorySatellites(currentCategory);
      if (satellites.length === 0) {
        setStatus(`No satellites available in category "${currentCategory}".`, true);
        return;
      }
      const first = satellites.slice().sort((a, b) => a.name.localeCompare(b.name))[0];
      select.value = first.norad_id;
      await selectSatellite(first.norad_id, first.group);
    } catch (error) {
      console.error(error);
      setStatus(`Could not load category "${currentCategory}": ${error.message}`, true);
    }
  });

  // Search-as-you-type only repopulates the dropdown (never auto-loads a
  // result onto the globe) — avoids reconfiguring the animation/trajectory
  // on every keystroke while the user is still typing; the user picks
  // from the filtered list explicitly, same as any other selection.
  el.satelliteSearch().addEventListener("input", (event) => {
    clearTimeout(searchDebounceTimer);
    const query = event.target.value;
    searchDebounceTimer = setTimeout(() => {
      runSearch(query).catch((error) => {
        console.error(error);
        setStatus(`Search failed: ${error.message}`, true);
      });
    }, SEARCH_DEBOUNCE_MS);
  });
}

async function main() {
  initGlobe("cesiumContainer");
  wireAnimationControls();

  setStatus("Checking backend connection...");
  try {
    await Api.health();
  } catch (error) {
    setStatus(`Cannot reach the backend API at ${window.location.origin}/api. If you're running this locally, ` +
      `start it with "uvicorn app.main:app" from backend/ and reload this page.`, true);
    return;
  }

  setStatus("Loading categories...");
  try {
    const categoryList = await Api.listCategories();
    populateCategoryDropdown(categoryList.categories);
    el.categorySelect().value = DEFAULT_CATEGORY;
  } catch (error) {
    console.error(error);
    setStatus(`Could not load categories: ${error.message}`, true);
    return;
  }

  setStatus(`Loading ${DEFAULT_CATEGORY} satellites...`);
  try {
    const satellites = await loadCategorySatellites(currentCategory);
    if (satellites.length === 0) {
      setStatus(`No satellites available in category "${currentCategory}".`, true);
      return;
    }

    wireSearchAndCategoryControls();

    // Fire-and-forget: warm the backend's cache for the "active" catalog
    // (the search box's scope) now, in the background, rather than waiting
    // for the user's first search to trigger that — potentially large —
    // cold fetch. A human takes at least a few seconds to reach for the
    // search box after the page loads, so this is very likely to have
    // already landed (or be well underway) by then; deliberately not
    // awaited, and errors are swallowed since this is purely a latency
    // optimization; a failed prefetch just means the first real search
    // fetches it instead, exactly as if this call weren't here at all.
    Api.searchSatellites("", { limit: 1 }).catch(() => {});

    const select = el.satelliteSelect();
    const defaultEntry = satellites.find((s) => s.name.includes("ZARYA")) || satellites[0];
    select.value = defaultEntry.norad_id;
    await selectSatellite(defaultEntry.norad_id, defaultEntry.group);
  } catch (error) {
    console.error(error);
    setStatus(`Could not load satellite list: ${error.message}`, true);
  }
}

window.addEventListener("DOMContentLoaded", main);
