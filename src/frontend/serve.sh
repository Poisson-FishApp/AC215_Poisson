#!/bin/bash
# Serve the built app: the image's default command (Cloud Run).
# API_BASE_URL (deploy.sh sets it to api-service's URL) goes into config.js, where src/api.js reads it.
set -e
# GOOGLE_CLIENT_ID (deploy.sh, when set) turns on "Sign in with Google"; empty leaves it off.
if [ -n "$API_BASE_URL" ] || [ -n "$GOOGLE_CLIENT_ID" ]; then
    {
        echo "window.POISSON_API_URL = '${API_BASE_URL:-}';"
        echo "window.POISSON_GOOGLE_CLIENT_ID = '${GOOGLE_CLIENT_ID:-}';"
        case "${SIGN_IN_REQUIRED:-false}" in
            1|true|TRUE|True|yes) echo "window.POISSON_SIGN_IN_REQUIRED = true;" ;;
            *) echo "window.POISSON_SIGN_IN_REQUIRED = false;" ;;
        esac
    } > /app/config.js
    echo "API: ${API_BASE_URL:-(this host, port 9000)}; sign-in: $([ -n "${GOOGLE_CLIENT_ID:-}" ] && echo on || echo off), required: ${SIGN_IN_REQUIRED:-false}"
fi
# -c300: browsers may cache files for 5 minutes, so a redeploy shows up soon (the bundle's
# file names change with its content, so a new build is never mixed with an old one)
exec http-server /app -p "${PORT:-8080}" -c300
