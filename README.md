# Satellite Tracking and Orbital Visualization System Using TLE/SGP4 Propagation

## Status: Phase 1 — Environment Setup (in progress)

A simplified, open-source satellite tracking and orbital visualization
platform, inspired by the workflow of professional mission-analysis tools
(such as STK) — built for educational and academic purposes.

This is **not** a replacement for professional mission-analysis software, and
it does **not** receive live satellite telemetry. It predicts satellite
position by propagating publicly available orbital data (TLE/GP element sets
from [CelesTrak](https://celestrak.org/)) using the SGP4 model. See
[docs/orbital-mechanics.md](docs/orbital-mechanics.md) (added in a later
phase) for a full explanation of what that means and its limitations.

## Project Architecture

```
satellite-tracker/
│
├── backend/                 # Orbital mechanics + API (independent of frontend)
│   ├── app/
│   │   ├── main.py          # FastAPI app entry point
│   │   ├── config.py        # Configuration / environment variables
│   │   ├── models/          # Pydantic data models (satellite, observer)
│   │   ├── services/        # TLE fetching, SGP4 propagation, coordinates,
│   │   │                    #   orbit generation, pass prediction, validation
│   │   ├── api/              # FastAPI route handlers
│   │   └── utils/           # Shared helpers (time handling, etc.)
│   ├── tests/                # pytest test suite
│   └── requirements.txt
│
├── frontend/                 # Static HTML/CSS/JS + CesiumJS (no build step)
│   ├── index.html
│   ├── css/
│   ├── js/
│   └── assets/
│
├── data/                     # Cache directory for fetched orbital data (gitignored)
├── docs/                      # Architecture, orbital mechanics, API, validation docs
│
├── .gitignore
└── README.md
```

**Design principle:** the orbital-mechanics layer (`backend/app/services`) is
fully independent of the web framework and can be used/tested on its own,
without FastAPI or a browser involved.

## Technology Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn, Skyfield, SGP4, NumPy, Pandas,
  Requests/httpx, Pydantic
- **Frontend:** HTML5, CSS3, JavaScript, CesiumJS (3-D globe), optional
  Leaflet (2-D ground track)
- **Data:** CelesTrak GP/TLE data, fetched live (not hard-coded)
- **Testing:** pytest
- **Version control:** Git

## Prerequisites

| Tool | Required version | Verified on this machine |
|---|---|---|
| Python | 3.11+ | 3.12.10 ✅ |
| pip | any recent | 25.0.1 ✅ |
| Git | any recent | 2.55.0 ✅ |
| Node.js | **not required** — frontend has no build step, CesiumJS loads via CDN | — |

## Environment Setup

### Windows (PowerShell)

```powershell
cd satellite-tracker\backend
python -m venv venv
venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

### Linux / macOS (bash)

```bash
cd satellite-tracker/backend
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## Verifying the Installation

With the virtual environment activated:

```bash
python -c "import fastapi, uvicorn, skyfield, sgp4, numpy, pandas, requests, httpx, pydantic; print('All core dependencies imported successfully')"
pytest --version
```

Both commands should complete without `ModuleNotFoundError`.

## Project Phases

This project is being built incrementally, phase by phase, with each stage
tested before moving to the next:

1. ✅ Environment setup
2. ⬜ TLE/GP data service (CelesTrak)
3. ⬜ SGP4 propagation engine
4. ⬜ Coordinate transformation (TEME → ECEF → geodetic)
5. ⬜ Orbit / ground-track generation
6. ⬜ Orbital parameter calculation
7. ⬜ FastAPI backend
8. ⬜ CesiumJS 3-D globe
9. ⬜ Real-time animation
10. ⬜ Satellite search and filtering
11. ⬜ Observer location input
12. ⬜ Satellite pass prediction
13. ⬜ Validation against independent source
14. ⬜ Automated testing
15. ⬜ Dashboard UI
16. ⬜ Error handling
17. ⬜ Security and code quality pass
18. ⬜ Documentation
19. ⬜ Academic project report
20. ⬜ Docker (optional)
21. ⬜ Final demonstration

## Important Scientific Accuracy Notes

- This application performs **satellite orbit prediction**, not reception of
  live satellite telemetry.
- Positions are computed by propagating TLE/GP orbital element sets with the
  SGP4 model. Accuracy degrades as the requested time moves away from the
  data's epoch — see the TLE explanation added in Phase 2.
- Validation results (Phase 13) will never be fabricated. If independent
  reference data is unavailable for a comparison, that will be stated
  explicitly rather than showing invented numbers.

## License / Attribution

Educational/academic project. Orbital data courtesy of
[CelesTrak](https://celestrak.org/), operated by Dr. T.S. Kelso.
