"""Tests for the FastAPI HTTP layer (app.main / app.api.*).

These test HTTP wiring only — request/response shapes, status codes, and
error-to-status-code mapping — not orbital-mechanics correctness, which is
already covered by test_tle.py / test_propagation.py / test_coordinates.py
/ test_orbit.py / test_orbital_parameters.py. TLE fetching is monkeypatched
to avoid a real network call and keep these tests deterministic, the same
approach used in test_tle.py.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import tle_service

ISS_NAME = "ISS (ZARYA)"
ISS_LINE1 = "1 25544U 98067A   26235.72586232  .00009235  00000+0  17193-3 0  9995"
ISS_LINE2 = "2 25544  51.6333 325.8142 0007700  76.3746 283.8100 15.49592931582224"
FIXTURE_RAW = f"{ISS_NAME}\n{ISS_LINE1}\n{ISS_LINE2}\n"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(tle_service, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: FIXTURE_RAW)
    return TestClient(app)


# --- Health --------------------------------------------------------------------

def test_health():
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "time_utc" in body


def test_openapi_schema_lists_all_endpoints():
    response = TestClient(app).get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    for expected in [
        "/api/health",
        "/api/satellites",
        "/api/satellites/{norad_id}",
        "/api/satellites/{norad_id}/position",
        "/api/satellites/{norad_id}/orbit",
        "/api/satellites/{norad_id}/ground-track",
        "/api/satellites/{norad_id}/parameters",
    ]:
        assert expected in paths


# --- Satellite list / detail -----------------------------------------------------

def test_list_satellites(client):
    response = client.get("/api/satellites", params={"group": "stations"})
    assert response.status_code == 200
    body = response.json()
    assert body["group"] == "stations"
    assert body["count"] == 1
    assert body["satellites"][0]["norad_id"] == 25544
    assert "line1" not in body["satellites"][0]  # summary view omits raw TLE lines


def test_get_satellite_detail(client):
    response = client.get("/api/satellites/25544", params={"group": "stations"})
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == ISS_NAME
    assert body["line1"] == ISS_LINE1
    assert body["line2"] == ISS_LINE2
    assert "epoch_age_days" in body


def test_get_satellite_not_found(client):
    response = client.get("/api/satellites/99999", params={"group": "stations"})
    assert response.status_code == 404
    body = response.json()
    assert body["error"] == "SatelliteNotFoundError"
    assert "99999" in body["detail"]


# --- Position --------------------------------------------------------------------

def test_get_position_default_time(client):
    response = client.get("/api/satellites/25544/position", params={"group": "stations"})
    assert response.status_code == 200
    body = response.json()
    assert len(body["teme_position_km"]) == 3
    assert -90 <= body["latitude_deg"] <= 90
    assert -180 <= body["longitude_deg"] <= 180


def test_get_position_explicit_time(client):
    response = client.get(
        "/api/satellites/25544/position", params={"group": "stations", "time": "2026-08-23T18:00:00Z"}
    )
    assert response.status_code == 200
    assert response.json()["time_utc"].startswith("2026-08-23T18:00:00")


def test_get_position_naive_time_rejected(client):
    response = client.get(
        "/api/satellites/25544/position", params={"group": "stations", "time": "2026-08-23T18:00:00"}
    )
    assert response.status_code == 400
    assert response.json()["error"] == "InvalidPropagationTimeError"


def test_get_position_unknown_satellite(client):
    response = client.get("/api/satellites/1/position", params={"group": "stations"})
    assert response.status_code == 404


# --- Orbit / ground-track ----------------------------------------------------------

def test_get_orbit_default_duration(client):
    response = client.get("/api/satellites/25544/orbit", params={"group": "stations", "step_seconds": 300})
    assert response.status_code == 200
    body = response.json()
    assert body["point_count"] > 1
    assert len(body["points"][0]["teme_position_km"]) == 3


def test_get_orbit_explicit_end(client):
    response = client.get(
        "/api/satellites/25544/orbit",
        params={"group": "stations", "start": "2026-08-23T17:25:14.504448Z",
                "end": "2026-08-23T17:35:14.504448Z", "step_seconds": 300},
    )
    assert response.status_code == 200
    assert response.json()["point_count"] == 3


def test_get_orbit_end_and_duration_conflict(client):
    response = client.get(
        "/api/satellites/25544/orbit",
        params={"group": "stations", "end": "2026-08-24T00:00:00Z", "duration_minutes": 30},
    )
    assert response.status_code == 400


def test_get_orbit_invalid_step_rejected_by_query_validation(client):
    response = client.get("/api/satellites/25544/orbit", params={"group": "stations", "step_seconds": -5})
    # FastAPI/pydantic's own query constraint (gt=0) catches this before it
    # ever reaches orbit_service — a different validation layer than
    # InvalidTrajectoryRequestError, hence FastAPI's standard 422 here.
    assert response.status_code == 422


def test_get_ground_track(client):
    response = client.get(
        "/api/satellites/25544/ground-track",
        params={"group": "stations", "duration_minutes": 90, "step_seconds": 60},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["segment_count"] >= 1
    total_points = sum(len(segment) for segment in body["segments"])
    assert total_points > 1
    for segment in body["segments"]:
        for point in segment:
            assert "teme_position_km" not in point  # lighter shape than /orbit
            assert set(point.keys()) == {"time_utc", "latitude_deg", "longitude_deg", "altitude_km"}


# --- Orbital parameters --------------------------------------------------------------

def test_get_orbital_parameters(client):
    response = client.get("/api/satellites/25544/parameters", params={"group": "stations"})
    assert response.status_code == 200
    body = response.json()
    assert body["norad_id"] == 25544
    assert 90 <= body["orbital_period_minutes"] <= 95
    assert body["eccentricity"] < 0.01


# --- Phase 10: categories and search --------------------------------------------------

FAKE_CATEGORIES = {
    "space_stations": {"label": "Space Stations", "groups": ["stations"]},
    "weather": {"label": "Weather", "groups": ["weather"]},
}


@pytest.fixture()
def category_client(client, monkeypatch):
    """Same monkeypatched TLE fetch as `client`, plus a small fake category
    map so category endpoints can be tested without depending on real
    CelesTrak group names/content.
    """
    monkeypatch.setattr(tle_service, "CATEGORIES", FAKE_CATEGORIES)
    monkeypatch.setattr("app.main.CATEGORIES", FAKE_CATEGORIES)
    return client


def test_list_categories(category_client):
    response = category_client.get("/api/categories")
    assert response.status_code == 200
    body = response.json()
    keys = {c["key"] for c in body["categories"]}
    assert keys == {"space_stations", "weather"}
    stations_entry = next(c for c in body["categories"] if c["key"] == "space_stations")
    assert stations_entry["label"] == "Space Stations"
    assert stations_entry["groups"] == ["stations"]


def test_list_satellites_by_category(category_client):
    response = category_client.get("/api/satellites", params={"category": "space_stations"})
    assert response.status_code == 200
    body = response.json()
    assert body["category"] == "space_stations"
    assert body["group"] is None
    assert body["count"] == 1
    assert body["satellites"][0]["norad_id"] == 25544
    assert body["satellites"][0]["group"] == "stations"  # the underlying CelesTrak group, not the category key


def test_list_satellites_group_and_category_conflict(category_client):
    response = category_client.get("/api/satellites", params={"group": "stations", "category": "weather"})
    assert response.status_code == 400


def test_list_satellites_unknown_category(category_client):
    response = category_client.get("/api/satellites", params={"category": "not_a_real_category"})
    assert response.status_code == 400
    assert response.json()["error"] == "UnknownCategoryError"


def test_search_satellites_by_name(category_client):
    response = category_client.get("/api/satellites/search", params={"q": "zarya", "category": "space_stations"})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["satellites"][0]["norad_id"] == 25544


def test_search_satellites_no_match(category_client):
    response = category_client.get("/api/satellites/search", params={"q": "nonexistent-xyz"})
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_search_satellites_group_and_category_conflict(category_client):
    response = category_client.get(
        "/api/satellites/search", params={"q": "iss", "group": "stations", "category": "weather"}
    )
    assert response.status_code == 400


def test_search_satellites_default_scope_is_active_group(category_client, monkeypatch):
    seen_groups = []
    original = tle_service.get_group

    def spy_get_group(group=None, **kwargs):
        seen_groups.append(group)
        return original(group=group, **kwargs)

    monkeypatch.setattr(tle_service, "get_group", spy_get_group)
    response = category_client.get("/api/satellites/search", params={"q": "zarya"})
    assert response.status_code == 200
    assert "active" in seen_groups


def test_satellite_summary_group_strips_stale_cache_suffix(client, monkeypatch):
    """Regression test: found via a real CelesTrak outage during development.

    tle_service.get_group() tags a stale-cache fallback's source as
    'celestrak:<group> (stale cache)' (see tle_service.py). The API layer's
    SatelliteSummary.group must still be the clean, valid CelesTrak group
    name — not a string with that suffix still attached — because the
    frontend passes this value straight back into other endpoints'
    `group` query parameter, which would otherwise be silently broken
    every time the app was serving stale cached data.
    """
    monkeypatch.setattr(tle_service, "fetch_group_raw", lambda group: (_ for _ in ()).throw(tle_service.TLEFetchError("simulated outage")))
    # Pre-seed a cache so get_group() has something stale to fall back to.
    tle_service._write_cache("stations", FIXTURE_RAW, tle_service.utc_now())

    response = client.get("/api/satellites", params={"group": "stations"})
    assert response.status_code == 200
    body = response.json()
    assert body["satellites"][0]["group"] == "stations"  # not "stations (stale cache)"

    # And that clean value must actually work when used against another endpoint.
    detail_response = client.get(f"/api/satellites/{body['satellites'][0]['norad_id']}", params={"group": "stations"})
    assert detail_response.status_code == 200
