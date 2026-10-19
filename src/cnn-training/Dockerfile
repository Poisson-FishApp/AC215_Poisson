# syntax=docker/dockerfile:1

# Comments are provided throughout this file to help you get started.
# If you need more help, visit the Dockerfile reference guide at
# https://docs.docker.com/go/dockerfile-reference/

# Want to help us make this template better? Share your feedback here: https://forms.gle/ybq9Krt8jtBL3iCk7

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

# System packages: gcsfuse (+ fuse) and the shared libs OpenCV needs at import time.
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl gnupg ca-certificates fuse \
    libgl1 libglib2.0-0 libxcb1 libsm6 libxext6 libxrender1 \
    && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg \
         -o /usr/share/keyrings/cloud.google.asc \
    && echo "deb [signed-by=/usr/share/keyrings/cloud.google.asc] https://packages.cloud.google.com/apt gcsfuse-bookworm main" \
         > /etc/apt/sources.list.d/gcsfuse.list \
    && apt-get update && apt-get install -y --no-install-recommends gcsfuse \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Create a non-privileged user that the app will run under.
# See https://docs.docker.com/go/dockerfile-user-best-practices/

# It needs a real HOME (wandb, keras and matplotlib write config/cache under it) and it must
# OWN everything it writes to: /app (venv, experiments, wandb, figs), the mount point, the gcsfuse cache.
ARG UID=10001
RUN adduser \
        --disabled-password \
        --gecos "" \
        --home /home/appuser \
        --shell /sbin/nologin \
        --uid "${UID}" \
        appuser \
    && mkdir -p /mnt/data /tmp/gcsfuse-cache /app/experiments /app/figs \
    && chown -R appuser:appuser /app /mnt/data /tmp/gcsfuse-cache

# Download dependencies as a separate step to take advantage of Docker's caching.
# Leverage a cache mount to /root/.cache/pip to speed up subsequent builds.
# Leverage a bind mount to requirements.txt to avoid having to copy them into
# into this layer.
# RUN --mount=type=cache,target=/root/.cache/pip \
#     --mount=type=bind,source=requirements.txt,target=requirements.txt \
#     python -m pip install -r requirements.txt

# Install uv
RUN pip install --no-cache-dir uv

# Switch to the non-privileged user to run the application.
USER appuser

# (1) Dependencies only. Cached until pyproject.toml or uv.lock change
# The files must be COPIED in first ---> uv sync can't see them otherwise
COPY --chown=appuser:appuser pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

# (2) Source code. Copied after deps so code edits don't invalidate the uv sync layer.
COPY --chown=appuser:appuser cnn_training.py ./

# Mounts the bucket with gcsfuse, then runs CMD
COPY --chmod=755 entrypoint.sh /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]

# Default: train head, then fine-tune.
# Interactive shell instead:  docker run -it ... <image> bash
CMD ["python", "cnn_training.py", "--phase", "both"]
