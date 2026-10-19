#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Git Bash on Windows rewrites paths like /secrets into Windows paths; turn that off
export MSYS_NO_PATHCONV=1

# Settings (project, bucket, key file) are in the root docker-compose.yml
IMAGE_NAME="llm-rag-cli"

# Use the root docker-compose.yml, wherever this script is run from
cd "$(dirname "$0")/../.."

# `run` also starts ChromaDB (depends_on)
if [ "$1" = "--pipeline" ]; then
    docker compose run --rm --build $IMAGE_NAME bash -c 'python cli.py --pipeline; exec /bin/bash'
else
    docker compose run --rm --build $IMAGE_NAME bash
fi
