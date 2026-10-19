#!/usr/bin/env bash
set -euo pipefail   # quit loudly

GCS_BUCKET="${GCS_BUCKET:-poisson-app}"
GCS_DATA_PREFIX="${GCS_DATA_PREFIX-images}"
DATA_DIR="${DATA_DIR:-/mnt/data}"
mkdir -p "$DATA_DIR" /tmp/gcsfuse-cache

# SKIP_MOUNT=1 lets you open a shell without credentials, e.g. to debug.
if [[ "${SKIP_MOUNT:-0}" != "1" ]]; then
  echo "Mounting gs://${GCS_BUCKET}/${GCS_DATA_PREFIX} at ${DATA_DIR}"
  # Never put a comment after a trailing backslash in the command below.
  gcsfuse \
    --implicit-dirs \
    -o ro \
    ${GCS_DATA_PREFIX:+--only-dir "$GCS_DATA_PREFIX"} \
    --cache-dir /tmp/gcsfuse-cache \
    --file-cache-max-size-mb 10240 \
    --metadata-cache-ttl-secs 3600 \
    "$GCS_BUCKET" "$DATA_DIR"
fi

exec "$@"
