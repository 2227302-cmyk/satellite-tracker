# Deployment Guide

This project deploys as a **single container**: FastAPI serves both the
REST API and the static frontend from one process on one port (see
`backend/app/main.py`'s `StaticFiles` mount). There's no separate frontend
build step and no second service to stand up.

No secrets or API keys are required anywhere in this stack — CelesTrak's
data endpoint is public and unauthenticated, and CesiumJS is loaded
anonymously from a public CDN.

## Files involved

| File | Purpose |
|---|---|
| `Dockerfile` | Builds the single production image (Python 3.12-slim + this app) |
| `.dockerignore` | Keeps the venv, caches, and docs out of the image |
| `docker-compose.yml` | One-command local run, with a named volume so the TLE cache survives a restart |
| `render.yaml` | Optional one-click Blueprint for Render.com (see below) — not required, the manual steps work identically |

## Option A: Render.com (recommended — has a free tier, no credit card required for it)

1. **Push this repository to GitHub** (or GitLab/Bitbucket) if it isn't already there.
2. Go to [render.com](https://render.com) and sign in / create an account.
3. Click **New +** → **Web Service**.
4. Connect your GitHub account and select this repository.
5. Render will detect the root `Dockerfile` automatically. Confirm:
   - **Environment**: Docker
   - **Region**: any
   - **Instance Type**: Free
6. Under **Environment Variables**, add (optional, the default already works):
   - `CORS_ALLOWED_ORIGINS` = `*`
7. Click **Create Web Service**. Render builds the image and starts the container — this takes a few minutes the first time.
8. Once the deploy shows "Live", open the URL Render gives you (something like `https://satellite-tracker-xxxx.onrender.com`). That single URL is the whole app.

**Alternative — one click via Blueprint:** if you'd rather not click through step 4–6 manually, use **New +** → **Blueprint** instead, point it at this repo, and it will read `render.yaml` and configure the same thing automatically.

**Free-tier note:** Render's free web services spin down after a period of inactivity and take ~30–60 seconds to wake up on the next request — this is a hosting-platform characteristic, not an application bug. Upgrading the instance type removes this if it matters for your use.

## Option B: Railway.app

1. Push this repository to GitHub.
2. Go to [railway.app](https://railway.app), sign in, **New Project** → **Deploy from GitHub repo**.
3. Select this repository. Railway detects the `Dockerfile` automatically and builds it.
4. Railway injects `$PORT` automatically — the Dockerfile's `CMD` already reads it, no configuration needed.
5. Once deployed, open the generated public URL under the service's **Settings** → **Networking** (you may need to click "Generate Domain" once).

## Option C: Fly.io

1. Install `flyctl` and run `fly auth login`.
2. From the project root: `fly launch` (accept the detected Dockerfile; do **not** let it overwrite this repo's `Dockerfile`; skip adding a database).
3. `fly deploy`.
4. `fly open` to view the live app at its `https://<app-name>.fly.dev` URL.

## Option D: Any other Docker-friendly host (Google Cloud Run, AWS App Runner, Azure Container Apps, a VPS, ...)

The container is standard and portable — build it, push it to any registry, and run it with `$PORT` set (or `-p 8000:8000` for a plain VPS/`docker run`, since it defaults to 8000):

```bash
docker build -t satellite-tracker .
docker run -p 8000:8000 satellite-tracker
# open http://localhost:8000/
```

Or via Compose:

```bash
docker compose up --build
# open http://localhost:8000/
```

## Environment variables

| Variable | Default | When to change it |
|---|---|---|
| `PORT` | `8000` | Set automatically by most PaaS platforms (Render, Railway, Cloud Run, ...) — don't set it yourself unless running standalone Docker and you want a different host port. |
| `CORS_ALLOWED_ORIGINS` | `*` | Only matters if you serve the frontend from a *different* origin than this API (an unusual, unnecessary split for this project). Comma-separated list of allowed origins to restrict it. |

No other environment variables are read by this app. Nothing here is a secret — there is nothing to keep out of version control except the variables file itself, if you ever add one.

## Troubleshooting a Docker build failure

This project's dependencies (`sgp4`, `pydantic`, `numpy`, `pandas`) normally
install from prebuilt wheels on `python:3.12-slim`, requiring no compiler.
If a build fails with a compiler/`gcc not found` error while installing one
of them, switch the Dockerfile's first line from:

```dockerfile
FROM python:3.12-slim
```

to the full (non-slim) image, which includes build tools:

```dockerfile
FROM python:3.12
```

This produces a larger image but resolves any missing-wheel edge case.

## Verifying a deployment

Once live at `https://your-app-url`:

- `GET /api/health` should return `{"status": "ok", "time_utc": "..."}`.
- `GET /` should load the app; the ISS should appear automatically within a
  few seconds (this requires the deployed container to reach
  `celestrak.org` outbound — true by default on every platform listed
  above, since none of them block outbound HTTP by default).
- `GET /docs` shows the interactive API documentation (Swagger UI).
