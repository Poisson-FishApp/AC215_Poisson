#!/usr/bin/env bash
# Deploy Poisson's services to Cloud Run, in the buckets' region (us-central1).
#
#   ./deploy.sh setup             one time: APIs, the Artifact Registry repository, service accounts and roles,
#                                 the Firestore database and the corrections bucket (safe to rerun: it
#                                 skips what exists)
#   ./deploy.sh rag-service       build the image with Cloud Build (unless that commit's image
#                                 already exists), then deploy it
#   ./deploy.sh location-service  the same
#   ./deploy.sh zero-shot-deploy  the same (CPU only: Dockerfile.cpu)
#   ./deploy.sh detector-service  the same
#   ./deploy.sh api-service       the same; it calls whichever services are already deployed
#   ./deploy.sh frontend          the same, pointed at api-service (which then allows its origin)
#   ./deploy.sh rag-refresh       the rag-refresh Cloud Run Job (src/llm-rag/refresh.py): finds and
#                                 downloads regulation documents, versions them with DVC, publishes a
#                                 new index and opens a PR. Needs the GitHub token secret (see below)
#   ./deploy.sh rag-refresh-schedule  run that job on a schedule with Cloud Scheduler (REFRESH_SCHEDULE)
#
# Order: the services api-service calls, then api-service, then the frontend. Rerun api-service
# after deploying another service it calls: it looks their URLs up at deploy time.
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
RAG_INDEX=${RAG_INDEX:-index_20261204T154146Z}  # refresh 20261204T150723Z (rag_docs_v6, species_v3)
RAG_SA="rag-service@$PROJECT.iam.gserviceaccount.com"

# The zero-shot release (gs://poisson-app/models/zero-shot/release_<timestamp>/): location-service
# reads its jurisdictions.geojson, zero-shot-deploy its classes. Empty: the newest one at deploy
# time, pinned, so both use the same release until they're redeployed
IMAGE_BUCKET=${IMAGE_BUCKET:-poisson-app}
ZERO_SHOT_RELEASE=${ZERO_SHOT_RELEASE:-}
LOCATION_SA="location-service@$PROJECT.iam.gserviceaccount.com"
ZERO_SHOT_SA="zero-shot-deploy@$PROJECT.iam.gserviceaccount.com"

# detector-service: DETECTOR_MODEL, the ONNX detector in the bucket; empty: detector_service.py's default
DETECTOR_MODEL=${DETECTOR_MODEL:-}
DETECTOR_SA="detector-service@$PROJECT.iam.gserviceaccount.com"

# api-service: public (the browser calls it); it calls the private services with ID tokens.
# ALLOWED_ORIGINS, the browser origins allowed to call it: default the deployed frontend's URLs
API_SA="api-service@$PROJECT.iam.gserviceaccount.com"
ALLOWED_ORIGINS=${ALLOWED_ORIGINS:-}
# Where `setup` makes the Firestore database for the catch logs (only if there's none yet)
FIRESTORE_LOCATION=${FIRESTORE_LOCATION:-$REGION}
# The anglers' species corrections ("Wrong species?", api/feedback.py): a private bucket of their own,
# which api-service may add to but not read, change or delete from
FEEDBACK_BUCKET=${FEEDBACK_BUCKET:-$PROJECT-feedback}

# Sign-in with Google (api-service's api/user_auth.py, the frontend's hooks/useAuth.js). Empty: off.
# GOOGLE_CLIENT_ID: an OAuth 2.0 "Web application" client from APIs & Services > Credentials, with the
# frontend's URLs as authorized JavaScript origins. It is public (it's in the page), not a secret.
# ALLOWED_DOMAINS / ALLOWED_EMAILS: who may sign in, comma-separated; both empty: any Google account.
# Pass the same values to `./deploy.sh api-service` and `./deploy.sh frontend`.
GOOGLE_CLIENT_ID=${GOOGLE_CLIENT_ID:-}
ALLOWED_DOMAINS=${ALLOWED_DOMAINS:-}
ALLOWED_EMAILS=${ALLOWED_EMAILS:-}

# rag-refresh (Cloud Run Job): Gemini, the RAG bucket (documents, DVC remote, indexes) and a GitHub
# token in Secret Manager, to push a data-refresh branch and open a PR. Create the secret yourself,
# with a fine-grained token for this repo only (Contents and Pull requests: read and write):
#   read -rs TOKEN && printf %s "$TOKEN" | gcloud secrets create rag-refresh-github-token --data-file=- --project ac215-poisson
# Schedule: cron in REFRESH_TIMEZONE (default: 06:00 on the 1st of every month)
REFRESH_SA="rag-refresh@$PROJECT.iam.gserviceaccount.com"
REFRESH_SECRET=${REFRESH_SECRET:-rag-refresh-github-token}
GITHUB_REPO=${GITHUB_REPO:-$(git remote get-url origin 2>/dev/null | sed -E 's#^(https://github.com/|git@github.com:)##; s#\.git$##')}
REFRESH_SCHEDULE=${REFRESH_SCHEDULE:-0 6 1 * *}
REFRESH_TIMEZONE=${REFRESH_TIMEZONE:-America/New_York}

cd "$(dirname "$0")"

# Image tag: the last commit that changed the folder, so commits elsewhere keep its tag (and build()
# reuses the image); marked -dirty if the folder has uncommitted changes
tag_for() {
    local tag
    tag=$(git log -1 --format=%h -- "$1")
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

retry() {  # run a command, retrying for up to a minute
    # A new service account takes a few seconds to be known everywhere: granting it a role right
    # away can fail with "does not exist"
    local attempt
    for attempt in 1 2 3 4 5 6; do
        if "$@"; then return 0; fi
        echo "Retrying in 10 s ..." >&2
        sleep 10
    done
    "$@"
}

setup() {
    gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
        aiplatform.googleapis.com secretmanager.googleapis.com cloudscheduler.googleapis.com \
        firestore.googleapis.com --project "$PROJECT"

    if ! gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" \
            --description "Poisson service images" --project "$PROJECT"
    fi

    # rag-service: Gemini (Vertex AI), and read-only access to its bucket (index and species lists)
    service_account rag-service "Poisson rag-service (Cloud Run)"
    retry gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$RAG_SA" \
        --role roles/aiplatform.user --condition None >/dev/null
    retry gcloud storage buckets add-iam-policy-binding "gs://$RAG_BUCKET" --member "serviceAccount:$RAG_SA" \
        --role roles/storage.objectViewer >/dev/null

    # location-service: read-only access to the zero-shot releases (jurisdictions.geojson)
    service_account location-service "Poisson location-service (Cloud Run)"
    retry gcloud storage buckets add-iam-policy-binding "gs://$IMAGE_BUCKET" --member "serviceAccount:$LOCATION_SA" \
        --role roles/storage.objectViewer >/dev/null

    # zero-shot-deploy: read-only access to the releases and the BioCLIP 2 weights
    service_account zero-shot-deploy "Poisson zero-shot-deploy (Cloud Run)"
    retry gcloud storage buckets add-iam-policy-binding "gs://$IMAGE_BUCKET" --member "serviceAccount:$ZERO_SHOT_SA" \
        --role roles/storage.objectViewer >/dev/null

    # detector-service: read-only access to the ONNX detector
    service_account detector-service "Poisson detector-service (Cloud Run)"
    retry gcloud storage buckets add-iam-policy-binding "gs://$IMAGE_BUCKET" --member "serviceAccount:$DETECTOR_SA" \
        --role roles/storage.objectViewer >/dev/null

    # api-service: read/write on Firestore, where signed-in anglers' catch logs are kept (api/catch_log.py);
    # `./deploy.sh api-service` lets it invoke each deployed service. The GKE deployment uses the same
    # account (Workload Identity), so this covers both
    service_account api-service "Poisson api-service (Cloud Run)"
    retry gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$API_SA" \
        --role roles/datastore.user --condition None >/dev/null

    # The corrections bucket: private (no public access, one set of permissions for the whole bucket),
    # made once; api-service may only create objects in it (objectCreator: no reading, overwriting or
    # deleting), so the corrections are kept even if the service were misused
    if ! gcloud storage buckets describe "gs://$FEEDBACK_BUCKET" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud storage buckets create "gs://$FEEDBACK_BUCKET" --location "$REGION" --project "$PROJECT" \
            --uniform-bucket-level-access --public-access-prevention
    fi
    retry gcloud storage buckets add-iam-policy-binding "gs://$FEEDBACK_BUCKET" --member "serviceAccount:$API_SA" \
        --role roles/storage.objectCreator >/dev/null

    # The project's (default) Firestore database, in native mode, for the catch logs. Made once: its
    # location can't change afterwards, and it holds the anglers' logs, so it's never replaced or deleted
    if ! gcloud firestore databases describe --database="(default)" --project "$PROJECT" >/dev/null 2>&1; then
        gcloud firestore databases create --database="(default)" --location "$FIRESTORE_LOCATION" \
            --type firestore-native --project "$PROJECT"
    fi

    # rag-refresh: Gemini, and read/write on its bucket (documents, DVC remote, indexes, run reports).
    # Its GitHub token secret is granted by `./deploy.sh rag-refresh`, once the secret exists
    service_account rag-refresh "Poisson rag-refresh (Cloud Run Job)"
    retry gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$REFRESH_SA" \
        --role roles/aiplatform.user --condition None >/dev/null
    retry gcloud storage buckets add-iam-policy-binding "gs://$RAG_BUCKET" --member "serviceAccount:$REFRESH_SA" \
        --role roles/storage.objectAdmin >/dev/null
    echo "Setup done: $REGISTRY, $RAG_SA, $LOCATION_SA, $ZERO_SHOT_SA, $DETECTOR_SA, $API_SA, $REFRESH_SA, Firestore (default), gs://$FEEDBACK_BUCKET"
}

service_url() {  # a deployed service's URL, or nothing if it isn't deployed
    gcloud run services describe "$1" --project "$PROJECT" --region "$REGION" \
        --format 'value(status.url)' 2>/dev/null || true
}

service_origins() {
    # Both addresses Cloud Run answers a service on, comma-separated: the URL it reports, and
    # https://<service>-<project number>.<region>.run.app (or the hashed form, whichever it isn't)
    local url number
    url=$(service_url "$1")
    [ -n "$url" ] || return 0
    number=$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')
    local other="https://$1-$number.$REGION.run.app"
    if [ "$url" = "$other" ]; then echo "$url"; else echo "$url,$other"; fi
}

zero_shot_release() {  # ZERO_SHOT_RELEASE, or the newest complete release (it has release.json)
    if [ -n "$ZERO_SHOT_RELEASE" ]; then
        echo "$ZERO_SHOT_RELEASE"
        return
    fi
    gcloud storage ls "gs://$IMAGE_BUCKET/models/zero-shot/release_*/release.json" --project "$PROJECT" \
        | sed -n 's#.*/\(release_[0-9]*\)/release\.json$#\1#p' | sort -t_ -k2 -n | tail -1
}

build() {  # folder, image[, dockerfile]: build the folder with Cloud Build and push the image
    # Already built from this commit of the folder: reuse it (a -dirty image is always rebuilt,
    # since its uncommitted changes may differ; FORCE_BUILD=1 rebuilds anyway)
    if [[ "$2" != *-dirty && -z "${FORCE_BUILD:-}" ]] &&
        gcloud artifacts docker images describe "$2" --project "$PROJECT" >/dev/null 2>&1; then
        echo "Reusing $2 (already built; FORCE_BUILD=1 to rebuild)"
        return
    fi
    echo "Building $2"
    local dockerfile=${3:-Dockerfile}
    if grep -q "AS production" "$1/$dockerfile"; then
        # The served image only: Cloud Build's classic builder would otherwise build every stage,
        # and the `test` stage copies tests/, which .gcloudignore leaves out of the upload
        gcloud builds submit "$1" --project "$PROJECT" --timeout 30m \
            --config cloudbuild.dockerfile.yaml --substitutions "_IMAGE=$2,_DOCKERFILE=$dockerfile,_TARGET=production"
    else
        gcloud builds submit "$1" --project "$PROJECT" --tag "$2" --timeout 30m
    fi
}

deploy_rag_service() {
    local image
    image="$REGISTRY/rag-service:$(tag_for src/llm-rag)"
    build src/llm-rag "$image" Dockerfile.rag-service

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
    url=$(service_url rag-service)
    echo
    echo "rag-service: $url"
    echo "Check it:  curl -H \"Authorization: Bearer \$(gcloud auth print-identity-token)\" $url/health"
}

deploy_location_service() {
    local release image url
    release=$(zero_shot_release)
    [ -n "$release" ] || { echo "No zero-shot release in gs://$IMAGE_BUCKET/models/zero-shot/" >&2; exit 1; }
    image="$REGISTRY/location-service:$(tag_for src/location-service)"
    build src/location-service "$image"

    # Small: boundary lookups on ~10 MB of GeoJSON, downloaded at startup into /tmp (memory).
    # Private: only api-service calls it.
    echo "Deploying location-service with $release"
    gcloud run deploy location-service --project "$PROJECT" --region "$REGION" --image "$image" \
        --service-account "$LOCATION_SA" --no-allow-unauthenticated \
        --memory 512Mi --cpu 1 --cpu-boost --concurrency 40 --timeout 60 \
        --min-instances 0 --max-instances 3 \
        --set-env-vars "GCP_PROJECT=$PROJECT,GCS_BUCKET=$IMAGE_BUCKET,MODEL_RELEASE=$release"

    url=$(service_url location-service)
    echo
    echo "location-service: $url"
    echo "Check it:  curl -H \"Authorization: Bearer \$(gcloud auth print-identity-token)\" $url/health"
    echo "Then rerun ./deploy.sh api-service so api-service calls it"
}

deploy_zero_shot_deploy() {
    local release image url
    release=$(zero_shot_release)
    [ -n "$release" ] || { echo "No zero-shot release in gs://$IMAGE_BUCKET/models/zero-shot/" >&2; exit 1; }
    image="$REGISTRY/zero-shot-deploy:$(tag_for src/zero-shot-deploy)"
    build src/zero-shot-deploy "$image" Dockerfile.cpu

    # CPU only (no GPU quota): BioCLIP 2 takes a few seconds a photo on 4 vCPUs. Memory: the weights
    # (1.7 GB) are downloaded into /tmp, which Cloud Run keeps in memory, then loaded (~2 GB), so
    # ~4-5 GB in use. A few photos at a time per instance, since each uses all the CPUs.
    # Scales to zero; the first photo after that waits ~1-2 min for the download and the model load,
    # hence the 300 s request timeout (api-service waits up to PREDICT_TIMEOUT, 180 s).
    # Private: only api-service calls it.
    echo "Deploying zero-shot-deploy with $release"
    gcloud run deploy zero-shot-deploy --project "$PROJECT" --region "$REGION" --image "$image" \
        --service-account "$ZERO_SHOT_SA" --no-allow-unauthenticated \
        --memory 8Gi --cpu 4 --cpu-boost --concurrency 4 --timeout 300 \
        --min-instances 0 --max-instances 2 \
        --set-env-vars "GCP_PROJECT=$PROJECT,GCS_BUCKET=$IMAGE_BUCKET,MODEL_RELEASE=$release"

    url=$(service_url zero-shot-deploy)
    echo
    echo "zero-shot-deploy: $url"
    echo "Check it:  curl -H \"Authorization: Bearer \$(gcloud auth print-identity-token)\" $url/health"
    echo "Then rerun ./deploy.sh api-service so api-service calls it"
}

deploy_detector_service() {
    local image url env
    image="$REGISTRY/detector-service:$(tag_for src/detector-service)"
    build src/detector-service "$image"

    # Small: a ~10 MB ONNX model on onnxruntime (CPU). Private: only api-service calls it
    env="GCP_PROJECT=$PROJECT,GCS_BUCKET=$IMAGE_BUCKET"
    if [ -n "$DETECTOR_MODEL" ]; then env="$env,DETECTOR_MODEL=$DETECTOR_MODEL"; fi
    echo "Deploying detector-service"
    gcloud run deploy detector-service --project "$PROJECT" --region "$REGION" --image "$image" \
        --service-account "$DETECTOR_SA" --no-allow-unauthenticated \
        --memory 1Gi --cpu 1 --cpu-boost --concurrency 8 --timeout 60 \
        --min-instances 0 --max-instances 2 \
        --set-env-vars "$env"

    url=$(service_url detector-service)
    echo
    echo "detector-service: $url"
    echo "Check it:  curl -H \"Authorization: Bearer \$(gcloud auth print-identity-token)\" $url/health"
    echo "Then rerun ./deploy.sh api-service so api-service calls it"
}

deploy_api_service() {
    # The browser origins allowed to call the API: the deployed frontend's (or ALLOWED_ORIGINS)
    local origins=${ALLOWED_ORIGINS:-$(service_origins frontend)}
    origins=${origins:-http://localhost:8080}
    echo "api-service allows calls from: $origins"

    # The services api-service forwards to: each one already deployed gets its URL in the matching
    # variable, and api-service's account may invoke it. The others keep their compose defaults
    # (unreachable here), so their endpoints answer 503 until they're deployed and this is rerun.
    # The variables are separated with @, since ALLOWED_ORIGINS holds commas (gcloud's ^@^ escaping)
    # GCP_PROJECT: monitoring.py links each request's log entry to Cloud Run's log of that request
    # FEEDBACK_BUCKET: where species corrections are kept (made by setup)
    local env="ALLOWED_ORIGINS=$origins@GCP_PROJECT=$PROJECT@FEEDBACK_BUCKET=$FEEDBACK_BUCKET"
    env="$env@GOOGLE_CLIENT_ID=$GOOGLE_CLIENT_ID@ALLOWED_DOMAINS=$ALLOWED_DOMAINS@ALLOWED_EMAILS=$ALLOWED_EMAILS"
    if [ -n "$GOOGLE_CLIENT_ID" ]; then
        echo "Sign-in on; allowed: ${ALLOWED_DOMAINS:-any domain}${ALLOWED_EMAILS:+, plus $ALLOWED_EMAILS}"
    else
        echo "Sign-in off (GOOGLE_CLIENT_ID unset)"
    fi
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
    build src/api-service "$image"

    # Timeout 300 s: longer than a photo's wait for a cold zero-shot-deploy (PREDICT_TIMEOUT, 180 s)
    echo "Deploying api-service"
    gcloud run deploy api-service --project "$PROJECT" --region "$REGION" --image "$image" \
        --service-account "$API_SA" --allow-unauthenticated \
        --memory 512Mi --cpu 1 --concurrency 40 --timeout 300 \
        --min-instances 0 --max-instances 3 \
        --set-env-vars "^@^$env"

    url=$(service_url api-service)
    echo
    echo "api-service: $url"
    echo "Check it:  curl $url/health"
}

deploy_frontend() {
    local api image url origins
    api=$(service_url api-service)
    [ -n "$api" ] || { echo "Deploy api-service first: the frontend needs its URL" >&2; exit 1; }
    image="$REGISTRY/frontend:$(tag_for src/frontend)"
    build src/frontend "$image"

    # Static files; public. serve.sh writes API_BASE_URL and GOOGLE_CLIENT_ID into config.js at startup
    echo "Deploying frontend, calling $api; sign-in $([ -n "${GOOGLE_CLIENT_ID:-}" ] && echo on || echo off)"
    gcloud run deploy frontend --project "$PROJECT" --region "$REGION" --image "$image" \
        --allow-unauthenticated \
        --memory 256Mi --cpu 1 --concurrency 80 --timeout 30 \
        --min-instances 0 --max-instances 2 \
        --set-env-vars "API_BASE_URL=$api,GOOGLE_CLIENT_ID=$GOOGLE_CLIENT_ID"

    # Let the browser call the API from the frontend's addresses: a new api-service revision with
    # only ALLOWED_ORIGINS changed (no rebuild)
    origins=$(service_origins frontend)
    echo "Allowing $origins on api-service"
    gcloud run services update api-service --project "$PROJECT" --region "$REGION" \
        --update-env-vars "^@^ALLOWED_ORIGINS=$origins" >/dev/null

    url=$(service_url frontend)
    echo
    echo "frontend: $url"
}

deploy_rag_refresh() {
    local image
    [ -n "$GITHUB_REPO" ] || { echo "Set GITHUB_REPO=owner/name (no GitHub origin remote found)" >&2; exit 1; }
    if ! gcloud secrets describe "$REFRESH_SECRET" --project "$PROJECT" >/dev/null 2>&1; then
        echo "No secret $REFRESH_SECRET: create it first (see REFRESH_SECRET at the top of deploy.sh)" >&2
        exit 1
    fi
    gcloud secrets add-iam-policy-binding "$REFRESH_SECRET" --project "$PROJECT" \
        --member "serviceAccount:$REFRESH_SA" --role roles/secretmanager.secretAccessor >/dev/null

    # The llm-rag pipeline image (Dockerfile: scraping, DVC, Gemini); refresh_job.sh clones the repo
    # and runs refresh.py from the clone, so the image only has to carry the dependencies
    image="$REGISTRY/rag-refresh:$(tag_for src/llm-rag)"
    build src/llm-rag "$image"

    # One task, no retries (a rerun would search every state again). Every state's search plus the
    # downloads, species extraction and embeddings take a few hours; the timeout leaves room for that
    echo "Deploying the rag-refresh job ($GITHUB_REPO)"
    gcloud run jobs deploy rag-refresh --project "$PROJECT" --region "$REGION" --image "$image" \
        --service-account "$REFRESH_SA" --command bash --args refresh_job.sh \
        --tasks 1 --max-retries 0 --task-timeout 8h --memory 4Gi --cpu 2 \
        --set-env-vars "GCP_PROJECT=$PROJECT,GCS_BUCKET_NAME=$RAG_BUCKET,GITHUB_REPO=$GITHUB_REPO" \
        --set-secrets "GITHUB_TOKEN=$REFRESH_SECRET:latest"

    echo
    echo "Run it now:          gcloud run jobs execute rag-refresh --region $REGION --project $PROJECT"
    echo "Some states, a test: gcloud run jobs execute rag-refresh --region $REGION --project $PROJECT \\"
    echo "                         --update-env-vars \"^@^REFRESH_STATES=Georgia,Ohio\" --args refresh_job.sh,--dry-run"
    echo "                     (^@^ makes @ gcloud's separator, so the commas stay in the list of states)"
    echo "On a schedule:       ./deploy.sh rag-refresh-schedule"
}

schedule_rag_refresh() {
    # Cloud Scheduler calls the Cloud Run Admin API to start the job, as the job's own service account
    gcloud run jobs add-iam-policy-binding rag-refresh --project "$PROJECT" --region "$REGION" \
        --member "serviceAccount:$REFRESH_SA" --role roles/run.invoker >/dev/null
    local uri="https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs/rag-refresh:run"
    local verb=create
    if gcloud scheduler jobs describe rag-refresh-schedule --project "$PROJECT" --location "$REGION" >/dev/null 2>&1; then
        verb=update
    fi
    gcloud scheduler jobs "$verb" http rag-refresh-schedule --project "$PROJECT" --location "$REGION" \
        --schedule "$REFRESH_SCHEDULE" --time-zone "$REFRESH_TIMEZONE" --uri "$uri" --http-method POST \
        --oauth-service-account-email "$REFRESH_SA"
    echo "rag-refresh runs on \"$REFRESH_SCHEDULE\" ($REFRESH_TIMEZONE)."
    echo "Pause it: gcloud scheduler jobs pause rag-refresh-schedule --location $REGION --project $PROJECT"
}

case "${1:-}" in
    setup) setup ;;
    rag-service) deploy_rag_service ;;
    rag-refresh) deploy_rag_refresh ;;
    rag-refresh-schedule) schedule_rag_refresh ;;
    location-service) deploy_location_service ;;
    zero-shot-deploy) deploy_zero_shot_deploy ;;
    detector-service) deploy_detector_service ;;
    api-service) deploy_api_service ;;
    frontend) deploy_frontend ;;
    *) echo "Usage: $0 setup | rag-service | location-service | zero-shot-deploy | detector-service | api-service | frontend | rag-refresh | rag-refresh-schedule" >&2
       exit 1 ;;
esac
