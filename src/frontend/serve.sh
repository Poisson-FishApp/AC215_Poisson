#!/bin/bash
# Serve the app: the image's default command (Cloud Run). docker compose runs http-server itself.
# API_BASE_URL (deploy.sh sets it to api-service's URL) goes into config.js, where api.js reads it.
set -e
if [ -n "$API_BASE_URL" ]; then
    echo "window.POISSON_API_URL = '$API_BASE_URL';" > /app/config.js
    echo "API: $API_BASE_URL"
fi
# -c300: browsers may cache files for 5 minutes, so a redeploy shows up soon
exec http-server /app -p "${PORT:-8080}" -c300
