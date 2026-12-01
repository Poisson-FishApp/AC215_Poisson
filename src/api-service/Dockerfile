# Use the official Debian-hosted Python image
FROM python:3.12-slim-bookworm AS base

# Tell Python to disable buffering so we don't lose any logs.
ENV PYTHONUNBUFFERED=1

# Tell uv to copy packages from the wheel into the site-packages
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/.venv
ENV PATH="/.venv/bin:$PATH"

# Install uv and create a user so we don't run the app as root
RUN set -ex; \
    pip install --no-cache-dir uv && \
    useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /app /.venv && \
    chown app:app /app /.venv

# Switch to the new user
USER app
WORKDIR /app

# Copy dependency files first for better layer caching
COPY --chown=app:app pyproject.toml uv.lock ./

# Install dependencies in a separate layer for better caching
RUN uv sync --frozen

# Copy the rest of the source code
COPY --chown=app:app . ./

EXPOSE 9000

# Serve the API on port 9000, or on the port Cloud Run sets in PORT (8080). No uvicorn access log:
# api/monitoring.py logs each request as structured JSON instead
CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-9000} --no-access-log"]


# -- Tests (CI): docker build --target test -t poisson-api-service:test . && docker run --rm poisson-api-service:test
# The image above already has the dev tools (uv sync installs them) and tests/; this only runs them.
# tests/system/ is skipped unless the app is running (see tests/system/README.md).
FROM base AS test
CMD ["pytest", "-v"]


# -- The served image: the default target (docker compose, deploy.sh)
FROM base AS production
