#!/usr/bin/env bash
# Check the deployment tooling, in the deployment container (CI runs it there too):
#   ./docker-shell.sh ./scripts/check.sh
# Lints the shell scripts and the Pulumi programs, tests the deployment gate, the retraining policy and the
# zero-shot pipeline's helpers, and renders the Kubernetes YAML.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
mapfile -t scripts < <(find . \( -path ./.local -o -path ./.venv -o -path ./pulumi-plugins -o -path ./docker-config \) -prune -o -name '*.sh' -print | sort)
for script in "${scripts[@]}"; do
    bash -n "${script}"
done
shellcheck -x --source-path=SCRIPTDIR "${scripts[@]}"
ruff check .
ruff format --check .
# The deployment gate's and the retraining policy's tests (stdlib unittest, nothing to install)
python3 -m unittest discover -s tests
# The zero-shot pipeline's helpers, which use the gate (src/ is at /src in the container, ../ outside)
zero_shot="/src/zero-shot"
[[ -d "${zero_shot}" ]] || zero_shot="../zero-shot"
python3 -m unittest discover -s "${zero_shot}/tests"
kubectl kustomize k8s/gke >/dev/null
kubectl kustomize k8s/https-redirect >/dev/null
echo "k8s/gke: renders"
echo "check.sh: all checks passed"
