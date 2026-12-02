#!/bin/bash
# Entry point of the rag-refresh Cloud Run Job (`./deploy.sh rag-refresh`): clone the repo, then run
# refresh.py from the clone, so the run applies changes, versions with DVC and commits against the
# repo's current branch rather than the copy baked into the image.
#
# Environment (deploy.sh sets it): GCP_PROJECT, GCS_BUCKET_NAME, GITHUB_REPO (owner/name) and
# GITHUB_TOKEN (from Secret Manager). Optional: REFRESH_BRANCH (default main), REFRESH_STATES
# ("Georgia,Ohio"), REFRESH_MAX_STEPS, REFRESH_REPO_URL (clone from elsewhere, e.g. a local path).
# Arguments go to refresh.py, e.g. --dry-run or --skip-discover.
set -euo pipefail

BRANCH=${REFRESH_BRANCH:-main}
REPO_URL=${REFRESH_REPO_URL:-https://github.com/${GITHUB_REPO:?set GITHUB_REPO to owner/name}.git}
WORK=$(mktemp -d /tmp/refresh.XXXXXX)

# The token goes in a request header for this command only, never into the clone's remote URL or the log
auth=()
if [ -n "${GITHUB_TOKEN:-}" ] && [[ "$REPO_URL" == https://github.com/* ]]; then
    auth=(-c "http.https://github.com/.extraheader=AUTHORIZATION: basic $(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)")
fi

# A local repo (a test run on a mounted checkout) is owned by another user; let git read it
if [ -d "$REPO_URL" ]; then
    git config --global --add safe.directory "$(cd "$REPO_URL" && pwd)"
fi

echo "Cloning $REPO_URL ($BRANCH)"
git "${auth[@]}" clone --quiet --depth 1 --branch "$BRANCH" "$REPO_URL" "$WORK/repo"
cd "$WORK/repo/src/llm-rag"

# The image has this folder's dependencies; resync only if the branch's lock file has changed since
if ! cmp -s uv.lock /app/uv.lock; then
    echo "uv.lock differs from the image's: syncing dependencies"
    uv sync --frozen
fi

exec python refresh.py "$@"
