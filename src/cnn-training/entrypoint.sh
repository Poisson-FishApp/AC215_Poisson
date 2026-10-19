#!/usr/bin/env bash

set -euo pipefail   # quit loudly

GCS_BUCKET="${GCS_BUCKET:-poisson-app}"
GCS_DATA_PREFIX="${GCS_DATA_PREFIX-combined}"
DATA_DIR="${DATA_DIR:-/mnt/data}"
mkdir -p "$DATA_DIR" /tmp/gcsfuse-cache


# SKIP_MOUNT=1 lets you open a shell without credentials, e.g. to debug.
if [[ "${SKIP_MOUNT:-0}" != "1" ]]; then
  echo "Mounting gs://${GCS_BUCKET}/${GCS_DATA_PREFIX} at ${DATA_DIR}"

#   --implicit-dirs : show subfolders even if the bucket has no explicit folder objects
#   -o ro           : read-only mount (models are uploaded with the storage client instead)
if [[ -n "${GCS_DATA_BUCKET:-}" ]]; then
  echo "Mounting gs://${GCS_DATA_BUCKET} at ${DATA_DIR}"
  gcsfuse \
    --implicit-dirs \
    -o ro \ 
    ${GCS_DATA_PREFIX:+--only-dir "$GCS_DATA_PREFIX"} \
    --cache-dir /tmp/gcsfuse-cache \
    --file-cache-max-size-mb 10240 \
    --metadata-cache-ttl-secs 3600 \
    "$GCS_DATA_BUCKET" "$DATA_DIR"
fi

exec "$@"