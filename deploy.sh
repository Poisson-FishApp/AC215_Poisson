#!/usr/bin/env bash
# Deploy Poisson's services to Cloud Run, in the buckets' region (us-central1).
#
#   ./deploy.sh setup          one time: APIs, the Artifact Registry repository, service accounts and roles
#   ./deploy.sh rag-service    build the image with Cloud Build, then deploy it
#
# Needs gcloud, logged in (`gcloud auth login`) as someone who can manage the project; run from the
# repo root (Git Bash, Cloud Shell, a VM). Images are built by Cloud Build from the uploaded source,
# so nothing large is pushed from your machine. Override any setting below with an environment
# variable, e.g. RAG_INDEX=latest ./deploy.sh rag-service
set -euo pipefail

PROJECT=${GCP_PROJECT:-ac215-poisson}
REGION=${REGION:-us-central1}
REPO=${REPO:-poisson}
REGISTRY="$REGION-docker.pkg.dev/$PROJECT/$REPO"

# rag-service: the index is pinned, so publishing a new one (cli.py --publish-index) changes nothing
# until it's deployed on purpose; "latest" follows gs://rag-regulation-docs/chromadb/LATEST
RAG_BUCKET=${RAG_BUCKET:-rag-regulation-docs}
RAG_INDEX=${RAG_INDEX:-index_20261111T234004Z}
RAG_SA="rag-service@$PROJECT.iam.gserviceaccount.com"

cd "$(dirname "$0")"

# Image tag: the commit the source came from, marked -dirty if that folder has uncommitted changes
tag_for() {
    local tag
    tag=$(git rev-parse --short HEAD)
    if [ -n "$(git status --porcelain -- "$1")" ]; then
        tag="$tag-dirty"
    fi
    echo "$tag"
}

service_account() {  # name, description: create it if it doesn't exist
    if ! gcloud iam service-accounts describe "$1@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud iam service-accounts create "$1" --display-name "$2" --project "$PROJECT"
    fi
}

setup() {
    gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
        aiplatform.googleapis.com --project "$PROJECT"

    if ! gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" \
            --description "Poisson service images" --project "$PROJECT"
    fi

    # rag-service: Gemini (Vertex AI), and read-only access to its bucket (index and species lists)
    service_account rag-service "Poisson rag-service (Cloud Run)"
    gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$RAG_SA" \
        --role roles/aiplatform.user --condition None >/dev/null
    gcloud storage buckets add-iam-policy-binding "gs://$RAG_BUCKET" --member "serviceAccount:$RAG_SA" \
        --role roles/storage.objectViewer >/dev/null
    echo "Setup done: $REGISTRY, $RAG_SA"
}

deploy_rag_service() {
    local image
    image="$REGISTRY/rag-service:$(tag_for src/llm-rag)"
    echo "Building $image"
    gcloud builds submit src/llm-rag --project "$PROJECT" \
        --config src/llm-rag/cloudbuild.rag-service.yaml --substitutions "_IMAGE=$image"

    # Memory: the server (~300 MB) plus the index, which Cloud Run keeps in memory (/tmp, ~150 MB).
    # Private (--no-allow-unauthenticated): only api-service, with an ID token, and project members.
    # Scales to zero when idle; the first question after that waits ~40 s while the index downloads.
    echo "Deploying rag-service with index $RAG_INDEX"
    gcloud run deploy rag-service --project "$PROJECT" --region "$REGION" --image "$image" \
        --service-account "$RAG_SA" --no-allow-unauthenticated \
        --memory 1Gi --cpu 1 --cpu-boost --concurrency 10 --timeout 120 \
        --min-instances 0 --max-instances 3 \
        --set-env-vars "GCP_PROJECT=$PROJECT,GCS_BUCKET_NAME=$RAG_BUCKET,CHROMADB_PATH=/tmp/rag-index,RAG_INDEX=$RAG_INDEX"

    local url
    url=$(gcloud run services describe rag-service --project "$PROJECT" --region "$REGION" --format 'value(status.url)')
    echo
    echo "rag-service: $url"
    echo "Check it:  curl -H \"Authorization: Bearer \$(gcloud auth print-identity-token)\" $url/health"
}

case "${1:-}" in
    setup) setup ;;
    rag-service) deploy_rag_service ;;
    *) echo "Usage: $0 setup | rag-service" >&2; exit 1 ;;
esac
