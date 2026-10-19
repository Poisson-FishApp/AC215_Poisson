# syntax=docker/dockerfile:1

# Same Python as cnn-training so TensorFlow/Keras versions (and the saved .keras files) match.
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
# It needs a real HOME (keras writes config/cache under it) and must own /app (venv) and the model cache.
ARG UID=10001
RUN adduser \
        --disabled-password \
        --gecos "" \
        --home /home/appuser \
        --shell /sbin/nologin \
        --uid "${UID}" \
        appuser \
    && mkdir -p /tmp/poisson-model \
    && chown -R appuser:appuser /app /tmp/poisson-model

# Install uv
RUN pip install --no-cache-dir uv

# Switch to the non-privileged user to run the application.
USER appuser

# (1) Dependencies only. Cached until pyproject.toml or uv.lock change
COPY --chown=appuser:appuser pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

# (2) Source code. Copied after deps so code edits don't invalidate the uv sync layer.
COPY --chown=appuser:appuser cnn_deploy.py ./

# Model cache: where the .keras + labels.json are downloaded
ENV MODEL_DIR=/tmp/poisson-model

# Expose the port that the server listens on (8000 is ChromaDB's in the root compose file).
EXPOSE 8001

# Default: pull the model and serve POST /predict.
# One-off prediction instead:  docker run ... <image> python cnn_deploy.py predict /images/fish.jpg
CMD ["python", "cnn_deploy.py", "serve"]
