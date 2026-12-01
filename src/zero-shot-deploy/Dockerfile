# syntax=docker/dockerfile:1

# Same Python as zero-shot, so torch/open_clip match the code that computed the release's text features.
# PyTorch's Linux wheels (uv.lock) bundle CUDA: the server uses an NVIDIA GPU when the container can see
# one (docker-compose.gcp.yml on the VM) and the CPU otherwise.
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

# Create a non-privileged user that the app will run under.
# It needs a real HOME (torch writes caches under it) and must own /app (venv) and the model cache.
ARG UID=10001
RUN adduser \
        --disabled-password \
        --gecos "" \
        --home /home/appuser \
        --shell /sbin/nologin \
        --uid "${UID}" \
        appuser \
    && mkdir -p /tmp/poisson-zero-shot \
    && chown -R appuser:appuser /app /tmp/poisson-zero-shot

# Install uv
RUN pip install --no-cache-dir uv

# Switch to the non-privileged user to run the application.
USER appuser

# (1) Dependencies only. Cached until pyproject.toml or uv.lock change
COPY --chown=appuser:appuser pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

# (2) Source code. Copied after deps so code edits don't invalidate the uv sync layer.
COPY --chown=appuser:appuser zero_shot_deploy.py ./

# Download cache: the release and the BioCLIP 2 weights (1.7 GB). docker-compose.yml keeps it in a
# volume, so the weights are downloaded once, not every time the container is recreated
ENV MODEL_DIR=/tmp/poisson-zero-shot

# Expose the port that the server listens on (8000 is ChromaDB's and 8001 cnn-deploy's in the root compose file).
EXPOSE 8002

# Tests: Dockerfile.cpu's `test` stage (CI); or locally, `uv run pytest` (README).
# Default: pull the release and serve POST /predict.
# One-off prediction instead:  docker run ... <image> python zero_shot_deploy.py predict /images/fish.jpg
CMD ["python", "zero_shot_deploy.py", "serve"]
