#!/bin/bash
# shellcheck disable=SC2155  # export VAR=$(pwd) is this script's style

# A shell in the deployment container (run from src/deployment):
#   ./docker-shell.sh                              an interactive shell
#   ./docker-shell.sh ./scripts/deploy-app.sh      run one script in it and stop (what GitHub Actions does)

# Git Bash on Windows rewrites paths like /secrets into Windows paths; turn that off
export MSYS_NO_PATHCONV=1

# Settings. GitHub Actions sets its own; on a laptop the defaults apply.
export IMAGE_NAME="poisson-deployment"
export BASE_DIR=$(pwd)
export SECRETS_DIR="${SECRETS_DIR:-$(pwd)/../../../secrets/}"
export GCP_PROJECT="${GCP_PROJECT:-ac215-poisson}"
export GCP_REGION="${GCP_REGION:-us-central1}"
export GCP_ZONE="${GCP_ZONE:-us-central1-a}"
export GOOGLE_APPLICATION_CREDENTIALS=/secrets/deployment.json
export PULUMI_BUCKET="gs://$GCP_PROJECT-pulumi-state-bucket"

# Local Pulumi plugins and Docker config directories, kept between runs
# (a folder, not a single config.json: docker login and gcloud replace that file by renaming over it)
mkdir -p "$BASE_DIR/pulumi-plugins" "$BASE_DIR/docker-config"

# Keyboard and colours only when a person is at a terminal: a GitHub Action has none
tty=()
if [ -t 0 ] && [ -t 1 ]; then
    tty=(-ti)
fi

# Check if the container is already running
if docker ps --format "table {{.Names}}" | grep -q "^${IMAGE_NAME}$"; then
    echo "Container '${IMAGE_NAME}' is already running. Shelling into existing container..."
    docker exec "${tty[@]}" $IMAGE_NAME /bin/bash ./docker-entrypoint.sh "$@"
else
    echo "Container '${IMAGE_NAME}' is not running. Building and starting new container..."

    # Build the image based on the Dockerfile, for this machine's architecture (no emulation)
    docker build -t $IMAGE_NAME -f Dockerfile .

    # Run the container
    # The Docker socket: deploy_images builds the service images on this machine's Docker
    # Each service folder is mounted read-only at /<service>, the context deploy_images builds; and all of
    # src/ read-only at /src, for the model pipelines (scripts/retrain.sh compiles and builds from there)
    docker run --rm --name $IMAGE_NAME "${tty[@]}" \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -v "$BASE_DIR":/app \
    -v "$SECRETS_DIR":/secrets:ro \
    -v "$BASE_DIR/docker-config":/root/.docker \
    -v "$BASE_DIR/pulumi-plugins":/root/.pulumi/plugins \
    -v "$BASE_DIR/../frontend":/frontend:ro \
    -v "$BASE_DIR/../api-service":/api-service:ro \
    -v "$BASE_DIR/../llm-rag":/llm-rag:ro \
    -v "$BASE_DIR/../location-service":/location-service:ro \
    -v "$BASE_DIR/../detector-service":/detector-service:ro \
    -v "$BASE_DIR/../zero-shot-deploy":/zero-shot-deploy:ro \
    -v "$BASE_DIR/..":/src:ro \
    -e GOOGLE_APPLICATION_CREDENTIALS="$GOOGLE_APPLICATION_CREDENTIALS" \
    -e GCP_PROJECT="$GCP_PROJECT" \
    -e GCP_REGION="$GCP_REGION" \
    -e GCP_ZONE="$GCP_ZONE" \
    -e PULUMI_BUCKET="$PULUMI_BUCKET" \
    -e GOOGLE_CLIENT_ID="${GOOGLE_CLIENT_ID:-}" \
    -e SIGN_IN_REQUIRED="${SIGN_IN_REQUIRED:-}" \
    -e ALLOWED_DOMAINS="${ALLOWED_DOMAINS:-}" \
    -e ALLOWED_EMAILS="${ALLOWED_EMAILS:-}" \
    $IMAGE_NAME "$@"
fi
