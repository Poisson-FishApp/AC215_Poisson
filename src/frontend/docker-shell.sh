#!/bin/bash

# exit immediately if a command exits with a non-zero status
set -e

# Use the root docker-compose.yml, wherever this script is run from
cd "$(dirname "$0")/../.."

# Build and serve the app at http://localhost:8080, plus the API it calls
# (http://localhost:9000) and ChromaDB. Stop with Ctrl+C.
docker compose up --build frontend
