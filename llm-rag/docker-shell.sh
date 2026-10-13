#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Set variables
export GCP_PROJECT="optimum-spring-508521-f2" # CHANGE TO YOUR PROJECT ID
export GOOGLE_APPLICATION_CREDENTIALS="../../../secrets/llm-service-account.json"
export IMAGE_NAME="llm-rag-cli"

docker compose up -d chromadb
if [ "$1" = "--pipeline" ]; then
    docker compose run --rm $IMAGE_NAME bash -c 'python cli.py --pipeline; exec /bin/bash'
else
    docker compose run --rm $IMAGE_NAME bash
fi