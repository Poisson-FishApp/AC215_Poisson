#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Git Bash on Windows rewrites paths like /app into Windows paths; turn that off
export MSYS_NO_PATHCONV=1

# Define some environment variables
export IMAGE_NAME="poisson-frontend-simple"
# Windows-style path in Git Bash (pwd -W), plain pwd elsewhere
export BASE_DIR=$(pwd -W 2>/dev/null || pwd)

# Build the image based on the Dockerfile
docker build -t $IMAGE_NAME -f Dockerfile .

# Run the container and serve the app at http://localhost:8080
# -v: mount this folder, so edits show up on reload
# -c-1: disable caching, so the browser always gets the latest files
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-p 8080:8080 $IMAGE_NAME -c "http-server -c-1 -p 8080"
