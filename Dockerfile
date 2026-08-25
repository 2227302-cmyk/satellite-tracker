# Satellite Tracking and Orbital Visualization System — production image.
#
# Single service: FastAPI (backend/) serves both the REST API and the
# static frontend (frontend/) from one process on one port — see
# backend/app/main.py's StaticFiles mount. There is no separate frontend
# build step (plain HTML/CSS/JS, no bundler) and no second container
# needed for it.

FROM python:3.12-slim

# Keep Python from writing .pyc files / buffering stdout — standard for
# containerized Python, makes logs show up immediately.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first (separate layer) so code-only changes don't
# invalidate the pip install cache on rebuild.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Application code and the static frontend it serves.
COPY backend/ backend/
COPY frontend/ frontend/
COPY data/README.md data/README.md

WORKDIR /app/backend

# Informational only — the actual bound port is set by $PORT at runtime
# (below), which is how most container hosting platforms (Render, Railway,
# Fly.io, Cloud Run, ...) tell a container which port to listen on.
EXPOSE 8000

# Shell form deliberately: needs the shell to expand ${PORT:-8000}.
# Defaults to 8000 for `docker run` without an explicit PORT, matching
# docker-compose.yml's port mapping and local development.
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
