#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Set variables
export GCP_PROJECT="ac215-poisson" # CHANGE TO YOUR PROJECT ID
export GOOGLE_APPLICATION_CREDENTIALS="/secrets/data-service-account.json"
export GCS_BUCKET_NAME="" # Set to upload processed data to GCS, e.g. "poisson-data"
export IMAGE_NAME="image-preprocessing-cli"

if [ "$1" = "--pipeline" ]; then
    docker compose run --rm $IMAGE_NAME bash -c 'python cli.py --pipeline; exec /bin/bash'
else
    docker compose run --rm $IMAGE_NAME bash
fi
