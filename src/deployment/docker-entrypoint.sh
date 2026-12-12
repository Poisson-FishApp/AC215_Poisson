#!/bin/bash

echo "Container is running!!!"
echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "kubectl $(kubectl version --client -o json | jq -r .clientVersion.gitVersion), pulumi $(pulumi version)"
docker info >/dev/null 2>&1 || echo "WARNING: cannot reach Docker through /var/run/docker.sock"

# The cluster's credentials stay in the ignored .local/, so they outlive this container
mkdir -p /app/.local
export KUBECONFIG=/app/.local/kubeconfig

if [[ -f "$GOOGLE_APPLICATION_CREDENTIALS" ]]; then
    # Authenticate gcloud using the deployment service account
    gcloud auth activate-service-account --key-file "$GOOGLE_APPLICATION_CREDENTIALS"
    gcloud config set project "$GCP_PROJECT"
    # Log Docker in to Artifact Registry, where deploy_images pushes
    gcloud auth configure-docker "$GCP_REGION-docker.pkg.dev" --quiet
    # Pulumi keeps its state in a bucket: create it once
    if ! gcloud storage buckets describe "$PULUMI_BUCKET" >/dev/null 2>&1; then
        echo "Bucket does not exist. Creating..."
        gcloud storage buckets create "$PULUMI_BUCKET" --project "$GCP_PROJECT" \
            --location "$GCP_REGION" --uniform-bucket-level-access
    else
        echo "Bucket already exists. Skipping creation."
    fi
    echo "Logging into Pulumi using GCS bucket: $PULUMI_BUCKET"
    pulumi login "$PULUMI_BUCKET"
else
    echo "No $GOOGLE_APPLICATION_CREDENTIALS: put the deployment key in the secrets folder (see README)."
fi

# Run Bash for interactive mode, or the given script
if [[ $# -eq 0 ]]; then
    echo -en "\033[92m
On GCP, in order (see the README's Kubernetes section):
    cd deploy_base && pulumi up --stack dev        the static IP, once
    cd deploy_images && pulumi up --stack dev      build and push the six images
    cd deploy_k8s && pulumi up --stack dev         the network and the GKE cluster
    ./scripts/models.sh list                       model versions in the Vertex AI Model Registry
    ./scripts/deploy-k8s.sh                        the workloads and the Gateway (production models)
    ./scripts/deploy-app.sh                        later changes: deploy_images, then deploy-k8s.sh
    ./scripts/load.sh 300 8 http://<ip>            keep the API busy, to watch the autoscaler
    ./scripts/destroy-k8s.sh                       take the cluster down
\033[0m
"
    exec /bin/bash
else
    exec /bin/bash "$@"
fi
