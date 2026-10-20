#!/bin/bash

echo "Container is running!!!"
echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"

# Mount the bucket's docs/ folder at ./docs, so the download scripts write to GCS
# and the pipeline (and DVC) read from it. This part runs as root: FUSE does not let
# other users mount onto the bind-mounted repo. --uid/--gid/allow_other give "app" access.
if [ -n "$GCS_BUCKET_NAME" ]; then
    mkdir -p docs
    # --key-file only when a key is configured; otherwise gcsfuse uses ADC (VM metadata)
    if gcsfuse --log-severity=warning ${GOOGLE_APPLICATION_CREDENTIALS:+--key-file="$GOOGLE_APPLICATION_CREDENTIALS"} \
        --implicit-dirs --only-dir docs --uid "$(id -u app)" --gid "$(id -g app)" -o allow_other \
        "$GCS_BUCKET_NAME" docs; then
        echo "Mounted gs://$GCS_BUCKET_NAME/docs at $(pwd)/docs"
    else
        echo "ERROR: could not mount gs://$GCS_BUCKET_NAME/docs (is the container privileged?)" >&2
        exit 1
    fi
else
    echo "GCS_BUCKET_NAME not set; docs/ is a local folder"
fi

# The mounted repo is owned by the host user; let git (used by DVC) read it
runuser -u app -- git config --global --add safe.directory /poisson

echo "Environment ready! Virtual environment /.venv is on PATH."

# Execute the command passed as arguments to the script, as the "app" user
exec runuser -u app -- "$@"
