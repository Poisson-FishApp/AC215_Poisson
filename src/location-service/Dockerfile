# syntax=docker/dockerfile:1

# Small image: no ML libraries, only FastAPI, Pillow (EXIF) and shapely (the jurisdiction lookup).
ARG PYTHON_VERSION=3.12.11
FROM python:${PYTHON_VERSION}-slim-bookworm AS base

# Prevents Python from writing pyc files.
ENV PYTHONDONTWRITEBYTECODE=1

# Keeps Python from buffering stdout and stderr to avoid situations where
# the application crashes without emitting any logs due to buffering.
ENV PYTHONUNBUFFERED=1

# UV_PYTHON_DOWNLOADS=never: use the image's Python, fail loudly instead of downloading another.
ENV UV_LINK_MODE=copy
ENV UV_PYTHON_DOWNLOADS=never
ENV PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Create a non-privileged user that the app will run under; it must own /app (venv) and the cache.
ARG UID=10001
RUN adduser \
        --disabled-password \
        --gecos "" \
        --home /home/appuser \
        --shell /sbin/nologin \
        --uid "${UID}" \
        appuser \
    && mkdir -p /tmp/poisson-location \
    && chown -R appuser:appuser /app /tmp/poisson-location

# Install uv
RUN pip install --no-cache-dir uv

# Switch to the non-privileged user to run the application.
USER appuser

# (1) Dependencies only (not the test tools). Cached until pyproject.toml or uv.lock change
COPY --chown=appuser:appuser pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

# (2) Source code. Copied after deps so code edits don't invalidate the uv sync layer.
COPY --chown=appuser:appuser location_service.py locate.py ./

# Download cache: the release's jurisdictions.geojson (~10 MB)
ENV MODEL_DIR=/tmp/poisson-location

# Expose the port that the server listens on (8000 ChromaDB, 8001 cnn-deploy, 8002 zero-shot-deploy).
EXPOSE 8003

# Default: pull the release's boundaries and serve.
# One-off instead:  docker run ... <image> python location_service.py point 27.98 -83.60
CMD ["python", "location_service.py", "serve"]


# -- Tests (CI): docker build --target test -t poisson-location-service:test . && docker run --rm poisson-location-service:test
# Adds the dev tools (pytest, pytest-cov) and tests/ on top of the served image; the default build leaves them out.
FROM base AS test
RUN uv sync --locked --no-install-project
COPY --chown=appuser:appuser tests ./tests
CMD ["pytest", "-v"]


# -- The served image: the default target (docker compose, deploy.sh)
FROM base AS production
