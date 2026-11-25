#!/bin/bash
# Serve the built app: the image's default command (Cloud Run).
# API_BASE_URL (deploy.sh sets it to api-service's URL) goes into config.js, where src/api.js reads it.
set -e
if [ -n "$API_BASE_URL" ]; then
    echo "window.POISSON_API_URL = '$API_BASE_URL';" > /app/config.js
    echo "API: $API_BASE_URL"
fi
# -c300: browsers may cache files for 5 minutes, so a redeploy shows up soon (the bundle's
# file names change with its content, so a new build is never mixed with an old one)
exec http-server /app -p "${PORT:-8080}" -c300
