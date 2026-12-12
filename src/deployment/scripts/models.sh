#!/usr/bin/env bash
# Model versions in the Vertex AI Model Registry. The files stay where training publishes them, in
# gs://poisson-app/models/...; the registry records each version (its folder, the serving image in
# Artifact Registry, its scores) and which one is in production. deploy-k8s.sh deploys the version
# with the "production" alias, so promoting another version and redeploying is how a model changes
# (or rolls back).
#
#   ./scripts/models.sh list [MODEL]                        every version, newest last, and its aliases
#   ./scripts/models.sh register MODEL gs://FOLDER/ [--promote] [--description TEXT]
#                                                           a new version (once per folder)
#   ./scripts/models.sh promote MODEL VERSION               move "production" to VERSION
#   ./scripts/models.sh production MODEL                    "<version> <folder>" of the production version
#
# MODEL is fish-detector (served by detector-service) or zero-shot (zero-shot-deploy and
# location-service). Never overwrite or delete a registered folder: publish new files to a new folder.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."

project="${GCP_PROJECT:?Set GCP_PROJECT (the deployment container does)}"
region="${GCP_REGION:-us-central1}"
stack="${STACK:-dev}"
alias_name="production"
api="https://${region}-aiplatform.googleapis.com/v1/projects/${project}/locations/${region}/models"

die() {
    echo "$*" >&2
    exit 1
}

usage() {
    sed -n '8,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

# model_info MODEL: what serves it, the file its folder must have, and what it is
model_info() {
    case "$1" in
        fish-detector)
            service=detector-service port=8004 predict_route=/detect required_file=best.onnx
            model_description="Single-class fish detector (ONNX export from src/fish-detection), served by detector-service"
            ;;
        zero-shot)
            service=zero-shot-deploy port=8002 predict_route=/predict required_file=release.json
            model_description="Zero-shot fish classifier release (BioCLIP 2 text features and classes, from src/zero-shot), served by zero-shot-deploy"
            ;;
        *) die "Unknown model '$1': fish-detector or zero-shot" ;;
    esac
}

# rest METHOD URL [BODY]: a Vertex AI REST call as the logged-in account; prints the JSON response
rest() {
    local args=(-sS --fail-with-body -X "$1" -H "Authorization: Bearer $(gcloud auth print-access-token)")
    [[ $# -ge 3 ]] && args+=(-H "Content-Type: application/json" -d "$3")
    curl "${args[@]}" "$2"
}

# exists URL: whether the GET finds it (404: no)
exists() {
    local code
    code="$(curl -sS -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $(gcloud auth print-access-token)" "$1")"
    case "${code}" in
        200) return 0 ;;
        404) return 1 ;;
        *) die "GET $1 answered HTTP ${code}: is the Vertex AI API on, and may this account read models (roles/aiplatform.user)?" ;;
    esac
}

# versions MODEL: one line per version, oldest first: <version> <aliases> <created> <folder>
versions() {
    rest GET "${api}/$1:listVersions?pageSize=100" | jq -r '
        (.models // [])
        | sort_by(.versionId | tonumber)[]
        | [.versionId, ((.versionAliases // []) | join(",") | if . == "" then "-" else . end),
           .versionCreateTime, .artifactUri] | @tsv'
}

# version_of MODEL FOLDER: the version registered for FOLDER, if any
version_of() {
    local folder="${2%/}"
    versions "$1" | awk -F'\t' -v folder="${folder}" '{ uri = $4; sub(/\/$/, "", uri) } uri == folder { v = $1 } END { print v }'
}

# production_version MODEL: the version with the production alias, if any
production_version() {
    versions "$1" | awk -F'\t' -v a="${alias_name}" '{ n = split($2, s, ","); for (i = 1; i <= n; i++) if (s[i] == a) print $1 }'
}

# describe MODEL FOLDER: the version's description, from the scores published next to the model
describe() {
    case "$1" in
        fish-detector)
            gcloud storage cat "$2metrics.json" 2>/dev/null | jq -r '
                "mAP50 \(.mAP50 * 1000 | round / 1000), mAP50-95 \(.mAP50_95 * 1000 | round / 1000), "
                + "precision \(.precision * 1000 | round / 1000), recall \(.recall * 1000 | round / 1000); "
                + "\(.model // "?"), \(.epochs // "?") epochs, imgsz \(.imgsz // "?")"' 2>/dev/null || true
            ;;
        zero-shot)
            gcloud storage cat "$2release.json" 2>/dev/null | jq -r '
                "\(.classes) classes, BioCLIP 2 @\(.bioclip.revision[0:7]), commit \(.git_commit[0:7]), "
                + "data \(.data.tag // "?"), threshold \(.confidence_threshold)"
                + (if .scores.accuracy then ", accuracy \(.scores.accuracy * 1000 | round / 1000)" else "" end)' \
                2>/dev/null || true
            ;;
    esac
}

# serving_image SERVICE: its image in Artifact Registry, pinned by digest (from deploy_images)
serving_image() {
    local ref name
    if [[ -n "${IMAGE:-}" ]]; then
        echo "${IMAGE}"
        return
    fi
    ref="$(cd deploy_images && pulumi stack output --stack "${stack}" "${1//-/_}_ref")" \
        || die "No image for $1 in the deploy_images stack: run deploy_images first, or set IMAGE"
    name="${ref%@*}"                  # registry/repo/service:tag
    echo "${name%:*}@${ref#*@}"       # registry/repo/service@sha256:...
}

cmd_list() {
    local model models=("$@")
    [[ ${#models[@]} -gt 0 ]] || models=(fish-detector zero-shot)
    for model in "${models[@]}"; do
        model_info "${model}"
        echo "== ${model}"
        if exists "${api}/${model}"; then
            printf 'VERSION\tALIASES\tCREATED\tFOLDER\n'
            versions "${model}"
        else
            echo "(not registered yet)"
        fi
    done
}

cmd_promote() {
    [[ $# -eq 2 ]] || usage
    local model="$1" version="$2" current
    model_info "${model}"
    exists "${api}/${model}@${version}" || die "${model} has no version ${version} (./scripts/models.sh list ${model})"
    current="$(production_version "${model}")"
    if [[ "${current}" == "${version}" ]]; then
        echo "${model} version ${version} is already ${alias_name}"
        return
    fi
    # An alias names one version: take it off the current one first
    if [[ -n "${current}" ]]; then
        rest POST "${api}/${model}@${current}:mergeVersionAliases" "{\"versionAliases\": [\"-${alias_name}\"]}" >/dev/null
    fi
    rest POST "${api}/${model}@${version}:mergeVersionAliases" "{\"versionAliases\": [\"${alias_name}\"]}" >/dev/null
    echo "${model}: ${alias_name} is now version ${version}${current:+ (was ${current})}. Deploy it: ./scripts/deploy-k8s.sh"
}

cmd_register() {
    [[ $# -ge 2 ]] || usage
    local model="$1" folder="${2%/}/" promote=false description="" version image parent=()
    shift 2
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --promote) promote=true ;;
            --description) description="${2:?--description needs a value}"; shift ;;
            *) usage ;;
        esac
        shift
    done
    model_info "${model}"
    [[ "${folder}" == gs://* ]] || die "The folder must be a gs:// path, e.g. gs://poisson-app/models/fish-detector/run_1794104166/"
    gcloud storage ls "${folder}${required_file}" >/dev/null 2>&1 \
        || die "No ${folder}${required_file}: is the folder complete? (${model} needs ${required_file})"

    if exists "${api}/${model}"; then
        version="$(version_of "${model}" "${folder}")"
        if [[ -n "${version}" ]]; then
            echo "${folder} is already ${model} version ${version}"
        else
            parent=(--parent-model "projects/${project}/locations/${region}/models/${model}")
        fi
    else
        parent=(--model-id "${model}" --description "${model_description}")
    fi

    if [[ -z "${version:-}" ]]; then
        image="$(serving_image "${service}")"
        [[ -n "${description}" ]] || description="$(describe "${model}" "${folder}")"
        [[ -n "${description}" ]] || description="Registered from ${folder}"
        echo "Registering ${folder} as a new ${model} version (serving image ${image})"
        gcloud ai models upload --project "${project}" --region "${region}" \
            --display-name "${model}" \
            --artifact-uri "${folder}" \
            --container-image-uri "${image}" \
            --container-ports "${port}" \
            --container-health-route /health \
            --container-predict-route "${predict_route}" \
            --version-description "${description}" \
            "${parent[@]}"
        version="$(version_of "${model}" "${folder}")"
        [[ -n "${version}" ]] || die "Uploaded, but no ${model} version points at ${folder}: check ./scripts/models.sh list ${model}"
        echo "Registered ${model} version ${version}: ${description}"
    fi

    if [[ "${promote}" == true ]]; then
        cmd_promote "${model}" "${version}"
    elif [[ "$(production_version "${model}")" != "${version}" ]]; then
        echo "Not in production yet. When it should be: ./scripts/models.sh promote ${model} ${version}"
    fi
}

cmd_production() {
    [[ $# -eq 1 ]] || usage
    local model="$1"
    model_info "${model}"
    if ! exists "${api}/${model}@${alias_name}"; then
        die "${model} has no '${alias_name}' version in the Vertex AI Model Registry. Register one first:
  ./scripts/models.sh register ${model} gs://poisson-app/models/... --promote"
    fi
    rest GET "${api}/${model}@${alias_name}" | jq -r '"\(.versionId) \(.artifactUri)"'
}

[[ $# -ge 1 ]] || usage
command="$1"
shift
case "${command}" in
    list) cmd_list "$@" ;;
    register) cmd_register "$@" ;;
    promote) cmd_promote "$@" ;;
    production) cmd_production "$@" ;;
    *) usage ;;
esac
