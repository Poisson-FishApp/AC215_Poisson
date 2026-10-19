#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Use the root docker-compose.yml, wherever this script is run from
cd "$(dirname "$0")/../.."

# Build and serve the API at http://localhost:9000, with auto-reload on code edits
# (also starts ChromaDB). Stop with Ctrl+C.
docker compose up --build api-service
