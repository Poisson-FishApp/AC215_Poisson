#!/usr/bin/env bash
# Deploy Poisson's services to Cloud Run, in the buckets' region (us-central1).
#
#   ./deploy.sh setup          one time: APIs, the Artifact Registry repository, service accounts and roles
#   ./deploy.sh rag-service    build the image with Cloud Build, then deploy it
#   ./deploy.sh api-service    the same; it calls whichever services are already deployed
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

# api-service: public (the browser calls it); it calls the private services with ID tokens. The
# browser origins allowed to call it: the frontend's URL once it's deployed (comma-separated)
API_SA="api-service@$PROJECT.iam.gserviceaccount.com"
ALLOWED_ORIGINS=${ALLOWED_ORIGINS:-http://localhost:8080}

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

    # api-service: no roles of its own; `./deploy.sh api-service` lets it invoke each deployed service
    service_account api-service "Poisson api-service (Cloud Run)"
    echo "Setup done: $REGISTRY, $RAG_SA, $API_SA"
}

service_url() {  # a deployed service's URL, or nothing if it isn't deployed
    gcloud run services describe "$1" --project "$PROJECT" --region "$REGION" \
        --format 'value(status.url)' 2>/dev/null || true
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

deploy_api_service() {
    # The services api-service forwards to: each one already deployed gets its URL in the matching
    # variable, and api-service's account may invoke it. The others keep their compose defaults
    # (unreachable here), so their endpoints answer 503 until they're deployed and this is rerun.
    # The variables are separated with @, since ALLOWED_ORIGINS holds commas (gcloud's ^@^ escaping)
    local env="ALLOWED_ORIGINS=$ALLOWED_ORIGINS"
    local service var url
    for pair in rag-service:RAG_SERVICE_URL zero-shot-deploy:ZERO_SHOT_DEPLOY_URL \
                location-service:LOCATION_SERVICE_URL detector-service:DETECTOR_URL; do
        service=${pair%%:*}
        var=${pair#*:}
        url=$(service_url "$service")
        if [ -n "$url" ]; then
            echo "api-service -> $service: $url"
            env="$env@$var=$url"
            gcloud run services add-iam-policy-binding "$service" --project "$PROJECT" --region "$REGION" \
                --member "serviceAccount:$API_SA" --role roles/run.invoker >/dev/null
        else
            echo "api-service -> $service: not deployed yet"
        fi
    done

    local image
    image="$REGISTRY/api-service:$(tag_for src/api-service)"
    echo "Building $image"
    gcloud builds submit src/api-service --project "$PROJECT" --tag "$image"

    echo "Deploying api-service"
    gcloud run deploy api-service --project "$PROJECT" --region "$REGION" --image "$image" \
        --service-account "$API_SA" --allow-unauthenticated \
        --memory 512Mi --cpu 1 --concurrency 40 --timeout 120 \
        --min-instances 0 --max-instances 3 \
        --set-env-vars "^@^$env"

    url=$(service_url api-service)
    echo
    echo "api-service: $url"
    echo "Check it:  curl $url/health"
}

case "${1:-}" in
    setup) setup ;;
    rag-service) deploy_rag_service ;;
    api-service) deploy_api_service ;;
    *) echo "Usage: $0 setup | rag-service | api-service" >&2; exit 1 ;;
esac
