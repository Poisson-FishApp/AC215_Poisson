#!/usr/bin/env bash
set -euo pipefail   # quit loudly

GCS_BUCKET="${GCS_BUCKET:-poisson-app}"
GCS_DATA_PREFIX="${GCS_DATA_PREFIX-images}"
DATA_DIR="${DATA_DIR:-/mnt/data}"
mkdir -p "$DATA_DIR" /tmp/gcsfuse-cache

# `--use-gcsfuse false` (passed to cnn_training.py) trains on the local copy at LOCAL_DATA_DIR,
# so there's nothing to mount. Same flag name and values as parse_args() in cnn_training.py.
prev=""
for arg in "$@"; do
  lower="$(printf '%s' "$arg" | tr '[:upper:]' '[:lower:]')"
  if [[ "$lower" == "--use-gcsfuse=false" || ( "$prev" == "--use-gcsfuse" && "$lower" == "false" ) ]]; then
    SKIP_MOUNT=1
    echo "--use-gcsfuse false: not mounting the bucket; reading the dataset from ${LOCAL_DATA_DIR:-/app/data}"
  fi
  prev="$arg"
done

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
