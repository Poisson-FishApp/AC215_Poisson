#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Git Bash on Windows rewrites paths like /app into Windows paths; turn that off
export MSYS_NO_PATHCONV=1

# Define some environment variables
export IMAGE_NAME="poisson-api-service"
# Windows-style path in Git Bash (pwd -W), plain pwd elsewhere
export BASE_DIR=$(pwd -W 2>/dev/null || pwd)

# Build the image based on the Dockerfile
docker build -t $IMAGE_NAME -f Dockerfile .

# Run the container and serve the API at http://localhost:9000
# -v: mount this folder, so code edits reload the server (--reload)
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-p 9000:9000 $IMAGE_NAME \
uvicorn api.main:app --host 0.0.0.0 --port 9000 --reload
