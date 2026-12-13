#!/usr/bin/env bash
# Start a model's Vertex AI pipeline (in the deployment container, which mounts src/ read-only at /src):
#   ./scripts/retrain.sh zero-shot --commit SHA [--publish]
#   ./scripts/retrain.sh fish-detector [--publish] [--smoke]
# It builds the pipeline's image first if Artifact Registry doesn't have it yet (tagged by a hash of what goes
# into the image, so unchanged inputs reuse it), then compiles and submits the pipeline and returns: the run
# continues on Vertex AI. Without --publish the pipeline evaluates and publishes nothing. With it, a model
# that meets the thresholds is published and the pipeline starts the Promote workflow (promote-model.yml),
# which runs the deployment gate against production, promotes and deploys. The Retrain workflow
# (retrain.yml) runs this; docs/ml-pipeline.md has the whole flow.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."

project="${GCP_PROJECT:?Set GCP_PROJECT (the deployment container does)}"
region="${GCP_REGION:-us-central1}"
registry="${region}-docker.pkg.dev/${project}/poisson"
src="${SRC_DIR:-/src}"
kfp="kfp==2.18.3"   # the version Dockerfile.pipeline bakes in

usage() {
    sed -n '2,4p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

[[ $# -ge 1 ]] || usage
model="$1"
shift
commit="" publish=false smoke=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --commit) commit="${2:?--commit needs a SHA}"; shift ;;
        --publish) publish=true ;;
        --smoke) smoke=true ;;
        *) usage ;;
    esac
    shift
done

# image NAME CONTEXT DOCKERFILE FILES...: the image's ref, built and pushed if the tag (a hash of FILES) is new
image() {
    local name="$1" context="$2" dockerfile="$3" tag ref
    shift 3
    tag="$( (cd "${context}" && sha256sum "$@") | sha256sum | cut -c1-12)"
    ref="${registry}/${name}:${tag}"
    if gcloud artifacts docker images describe "${ref}" >/dev/null 2>&1; then
        echo "Image ${ref} exists" >&2
    else
        echo "Building ${ref}" >&2
        docker buildx build --platform linux/amd64 -f "${context}/${dockerfile}" -t "${ref}" --push "${context}" >&2
    fi
    echo "${ref}"
}

# submit PIPELINE_FILE ARGS...: compile and submit with kfp in a throwaway environment (not in any uv.lock)
submit() {
    local file="$1"
    shift
    PIPELINE_SPEC="$(mktemp -d)/pipeline.json" GCP_PROJECT="${project}" REGION="${region}" \
        uv run --quiet --python 3.12 --no-project --with "${kfp}" --with "google-cloud-aiplatform>=1.70" \
        python "${file}" --submit "$@"
}

flags=()
[[ "${publish}" == true ]] && flags+=(--publish)
case "${model}" in
    zero-shot)
        [[ -n "${commit}" ]] || { echo "zero-shot needs --commit: the pipeline runs one commit's code" >&2; exit 2; }
        [[ "${smoke}" == false ]] || { echo "--smoke is for fish-detector" >&2; exit 2; }
        PIPELINE_IMAGE="$(image zero-shot-pipeline "${src}/zero-shot" Dockerfile.pipeline \
            Dockerfile.pipeline pyproject.toml uv.lock)" \
            submit "${src}/zero-shot/vertex_pipeline.py" --commit "${commit}" "${flags[@]}"
        ;;
    fish-detector)
        [[ "${smoke}" == true ]] && flags+=(--smoke)
        # The detector's code is baked into its image (prepare_data.py ... train.py), so the tag hashes it too.
        # A real run trains on a T4 GPU; a smoke run on CPU.
        accelerator=""
        [[ "${smoke}" == true ]] || accelerator="NVIDIA_TESLA_T4"
        PIPELINE_IMAGE="$(image fish-detection-pipeline "${src}/fish-detection" Dockerfile \
            Dockerfile prepare_data.py pseudo_label.py train.py pipeline_utils.py)" \
            ACCELERATOR="${accelerator}" \
            submit "${src}/fish-detection/vertex_pipeline.py" "${flags[@]}"
        ;;
    *) echo "Unknown model '${model}': zero-shot or fish-detector" >&2; exit 2 ;;
esac
