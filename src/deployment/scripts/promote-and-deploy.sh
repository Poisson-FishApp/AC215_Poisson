#!/usr/bin/env bash
# Register a published model version, promote it if it passes the deployment gate, and deploy it:
#   ./scripts/promote-and-deploy.sh MODEL gs://FOLDER/     a new version (what the pipelines publish)
#   ./scripts/promote-and-deploy.sh MODEL VERSION          an already registered version
# The gate (model_gate.py; docs/model-validation.md) decides: a version below the thresholds, or worse than
# production beyond the allowances, is refused and this exits 1 with production unchanged. A promoted
# version is deployed with deploy-k8s.sh, which rolls only the pods serving that model. The Promote workflow
# (promote-model.yml) runs this when a pipeline publishes; the report also goes to .local/promote-report.md.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."

[[ $# -eq 2 ]] || { sed -n '3,4p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; exit 2; }
model="$1" target="$2"
case "${model}" in fish-detector | zero-shot) ;; *) echo "Unknown model '${model}'" >&2; exit 2 ;; esac
[[ "${target}" =~ ^(gs://[a-z0-9._-]+/[A-Za-z0-9._/-]+|[0-9]+)$ ]] || { echo "Not a gs:// folder or a version: ${target}" >&2; exit 2; }

mkdir -p .local
report=".local/promote-report.md"
production() { ./scripts/models.sh production "${model}" 2>/dev/null | cut -d' ' -f1 || true; }

before="$(production)"
# models.sh's output goes to the terminal and the report; the block exits with models.sh's status
set +e
{
    echo "### ${model}: ${target}"
    echo '```'
    status=0
    if [[ "${target}" == gs://* ]]; then
        ./scripts/models.sh register "${model}" "${target}" --promote 2>&1 || status=$?
    else
        ./scripts/models.sh promote "${model}" "${target}" 2>&1 || status=$?
    fi
    echo '```'
    exit "${status}"
} | tee "${report}"
status="${PIPESTATUS[0]}"
set -e
[[ "${status}" -eq 0 ]] || { echo "Not promoted: production stays version ${before:-unset}" | tee -a "${report}"; exit 1; }

after="$(production)"
if [[ "${after}" == "${before}" ]]; then
    echo "Production is still version ${after}: nothing to deploy" | tee -a "${report}"
    exit 0
fi
echo "Production is now version ${after} (was ${before:-unset}): deploying" | tee -a "${report}"
./scripts/deploy-k8s.sh
echo "Deployed ${model} version ${after}" | tee -a "${report}"
