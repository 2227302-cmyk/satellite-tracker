# Satellite Tracking and Orbital Visualization System

A simplified, open-source satellite tracking and orbital visualization
platform, inspired by the workflow of professional mission-analysis tools
(such as STK) — built for educational and research purposes.

Open the app, pick a satellite (ISS is the default), and see it tracked on a
3-D globe with its orbital trajectory, ground track, live orbital
parameters, and a time-controlled animation of its motion.

This is **not** a replacement for professional mission-analysis software,
and it does **not** receive live satellite telemetry. It *predicts*
satellite position by propagating publicly available orbital data (TLE/GP
element sets from [CelesTrak](https://celestrak.org/)) using the SGP4
model. See [docs/orbital-mechanics.md](docs/orbital-mechanics.md) for a
full explanation of what that means and its limitations.

## Features

- **3-D globe** (CesiumJS) with a real-time-animated satellite marker, 3-D
  orbital trajectory, and 2-D ground track, correctly split at the ±180°
  antimeridian.
- **Search and category filtering** across CelesTrak's satellite catalog
  (Space Stations, Weather, Communications, Navigation, Earth Observation,
  Scientific, CubeSat) — the category list itself comes from the backend,
  never hard-coded in the UI.
- **Animation controls** — play/pause/reset and 1x/10x/100x/1000x speed,
  driven entirely by real SGP4-propagated positions (Phase 9), never an
  arbitrary or interpolated-for-looks motion.
- **Orbital parameters** (inclination, eccentricity, RAAN, argument of
  perigee, semi-major axis, period, perigee/apogee altitude) with explicit
  documentation of which are read directly from the TLE vs. derived.
- **A validated propagation core** — checked against the official Vallado
  SGP4 reference implementation and WGS84 ellipsoid geometry (see
  [docs/validation.md](docs/validation.md)); agreement is at the
  micrometer level.
- **Resilient to CelesTrak outages** — cached data with a documented
  stale-cache fallback, network-failure backoff, and concurrency-safe
  fetching, so the app stays usable during a temporary upstream outage
  rather than failing outright.

**Explicitly out of scope for this project:** observer-location input,
satellite pass prediction, sensor/coverage analysis. Not built, not stubbed.

## Quickstart

```bash
git clone <this-repo>
cd satellite-tracker/backend
python -m venv venv
# Windows: venv\Scripts\activate    macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000/** — that one URL serves both the app and its
API. There is no separate frontend server or build step to run.

### Or with Docker

```bash
docker compose up --build
```

Then open **http://localhost:8000/**. See [DEPLOYMENT.md](DEPLOYMENT.md) to
put this on the public internet (Render, Railway, Fly.io, or any
Docker-capable host — no paid services or API keys required).

## Running the tests

```bash
cd backend
venv/Scripts/python -m pytest        # Windows
venv/bin/python -m pytest            # macOS/Linux
```

131+ tests across TLE handling, SGP4 propagation, coordinate
transformation, orbit/ground-track generation, orbital parameters, the
HTTP API, category/search classification, and validation. One test
(a live CelesTrak connectivity check) skips gracefully rather than failing
when the network or CelesTrak itself is unreachable — by design, not a
flake.

## Project Architecture

```
satellite-tracker/
├── Dockerfile, docker-compose.yml, render.yaml   # deployment (see DEPLOYMENT.md)
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI app; also serves frontend/ as static files
│   │   ├── config.py        # Configuration (CelesTrak URL, categories, CORS, ...)
│   │   ├── models/          # Pydantic data models
│   │   ├── services/        # TLE fetching, SGP4 propagation, coordinates,
│   │   │                    #   orbit generation, orbital parameters, validation
│   │   ├── api/              # FastAPI route handlers (thin — no orbital-mechanics logic)
│   │   └── utils/           # Time helpers
│   ├── tests/                # pytest suite
│   └── requirements.txt      # Pinned exact versions
│
├── frontend/                 # Static HTML/CSS/JS + CesiumJS (no build step)
│   ├── index.html
│   ├── css/style.css
│   └── js/                   # api.js (HTTP only) / globe.js (Cesium only) / ...
│
├── data/                     # TLE cache directory (gitignored contents)
└── docs/                      # orbital-mechanics.md, validation.md
```

**Design principle:** the orbital-mechanics layer (`backend/app/services`)
has no dependency on FastAPI or the web and can be used directly from a
Python shell. The frontend's `api.js` (HTTP) and `globe.js` (CesiumJS) are
likewise kept strictly separate — one never imports the other's concern.

## Technology Stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, Skyfield, SGP4, NumPy,
  Pandas, Requests/httpx, Pydantic
- **Frontend:** HTML5, CSS3, JavaScript, CesiumJS (loaded via CDN, no
  build step, no Cesium Ion account needed)
- **Data:** CelesTrak GP/TLE data, fetched live and cached (never
  hard-coded)
- **Testing:** pytest
- **Deployment:** a single Docker container (see `Dockerfile`)

## API documentation

Once running, interactive API docs are at `/docs` (Swagger UI) and
`/openapi.json`. Every response field carries a description of its units
and coordinate frame directly in the schema — see
[docs/orbital-mechanics.md](docs/orbital-mechanics.md) for the full
TEME/ECEF/geodetic explanation those descriptions assume.

## Important Scientific Accuracy Notes

- This application performs **satellite orbit prediction**, not reception
  of live satellite telemetry.
- Positions are computed by propagating TLE/GP orbital element sets with
  the SGP4 model. Accuracy degrades as the requested time moves away from
  the data's epoch.
- Validation results are never fabricated. Where an independent reference
  wasn't actually available or queried, that's stated explicitly rather
  than invented — see [docs/validation.md](docs/validation.md).

## License / Attribution

Educational/research project. Orbital data courtesy of
[CelesTrak](https://celestrak.org/), operated by Dr. T.S. Kelso. 3-D globe
rendering by [CesiumJS](https://cesium.com/platform/cesiumjs/).
