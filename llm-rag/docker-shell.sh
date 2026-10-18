#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Set variables
export GCP_PROJECT="ac215-poisson"
export GOOGLE_APPLICATION_CREDENTIALS="/secrets/llm-service-account.json" # path inside the container
export GCS_BUCKET_NAME="rag-regulation-docs"
export IMAGE_NAME="llm-rag-cli"
export MSYS_NO_PATHCONV=1

docker compose up -d chromadb
if [ "$1" = "--pipeline" ]; then
    docker compose run --rm $IMAGE_NAME bash -c 'python cli.py --pipeline; exec /bin/bash'
else
    docker compose run --rm $IMAGE_NAME bash
fi