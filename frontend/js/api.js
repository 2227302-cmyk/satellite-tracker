/**
 * api.js — all HTTP communication with the FastAPI backend (Phase 7).
 *
 * This module knows how to call the backend and shape its responses; it
 * contains no CesiumJS code and no DOM manipulation. Keeping this
 * boundary strict is what "keep visualization code separate from API
 * communication" (Phase 8's requirement) actually means in practice.
 */

// Empty string = "same origin as this page". The FastAPI backend serves
// this frontend directly (see backend/app/main.py's StaticFiles mount),
// both locally and in production, so the API is always reachable at a
// relative path on the same host/port the page itself was loaded from —
// no separate frontend server, and no CORS request is ever made. Only
// change this if you deploy the frontend and API as genuinely separate
// services (see README.md's deployment section for what that requires).
const API_BASE_URL = "";

/**
 * GET `path` on the backend with query params, returning parsed JSON.
 * Throws an Error with a message taken from the backend's own
 * `{"error": ..., "detail": ...}` body (see app/main.py's exception
 * handlers) when the response is not OK, so callers can show the real
 * reason (satellite not found, invalid time, etc.) rather than a generic
 * failure message.
 */
async function apiGet(path, params = {}) {
  // Explicit base (window.location.origin) so this resolves correctly
  // whether API_BASE_URL is empty (same-origin, the normal case) or a
  // full URL (a split frontend/backend deployment) — `new URL()` throws
  // on a bare relative path with no base at all.
  const url = new URL(API_BASE_URL + path, window.location.origin);
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null) {
      url.searchParams.set(key, value);
    }
  });

  let response;
  try {
    response = await fetch(url);
  } catch (networkError) {
    throw new Error(`Could not reach the backend at ${url.origin}. (${networkError.message})`);
  }

  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail || detail;
    } catch (_parseError) {
      // Response wasn't JSON (e.g. a proxy error page) — fall back to statusText.
    }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }

  return response.json();
}

const Api = {
  health() {
    return apiGet("/api/health");
  },

  /** List satellites by raw CelesTrak group OR app-level category (pass exactly one). */
  listSatellites({ group, category } = {}) {
    return apiGet("/api/satellites", { group, category });
  },

  /** App-level category taxonomy (Phase 10) — the frontend never hard-codes category names. */
  listCategories() {
    return apiGet("/api/categories");
  },

  /** Search by name substring or NORAD ID, scoped to a category, a raw group, or the broad default. */
  searchSatellites(query, { category, group, limit } = {}) {
    return apiGet("/api/satellites/search", { q: query, category, group, limit });
  },

  getSatellite(noradId, group) {
    return apiGet(`/api/satellites/${noradId}`, { group });
  },

  /** Current propagated state (PropagationResult): TEME + geodetic lat/lon/alt + speed. */
  getPosition(noradId, group, timeIso) {
    return apiGet(`/api/satellites/${noradId}/position`, { group, time: timeIso });
  },

  /** 3-D orbital trajectory (Trajectory): TEME + ECEF + geodetic per point. */
  getOrbit(noradId, group, durationMinutes, stepSeconds) {
    return apiGet(`/api/satellites/${noradId}/orbit`, {
      group,
      duration_minutes: durationMinutes,
      step_seconds: stepSeconds,
    });
  },

  /** 2-D ground track (GroundTrackResponse): lat/lon/alt only, pre-segmented at +-180deg. */
  getGroundTrack(noradId, group, durationMinutes, stepSeconds) {
    return apiGet(`/api/satellites/${noradId}/ground-track`, {
      group,
      duration_minutes: durationMinutes,
      step_seconds: stepSeconds,
    });
  },

  /** Classical orbital elements and derived parameters (OrbitalParameters). */
  getParameters(noradId, group) {
    return apiGet(`/api/satellites/${noradId}/parameters`, { group });
  },
};
