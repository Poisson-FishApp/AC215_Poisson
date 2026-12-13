#!/usr/bin/env bash
# Check the deployment tooling, in the deployment container (CI runs it there too):
#   ./docker-shell.sh ./scripts/check.sh
# Lints the shell scripts and the Pulumi programs, tests the deployment gate, and renders the Kubernetes YAML.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
mapfile -t scripts < <(find . \( -path ./.local -o -path ./.venv -o -path ./pulumi-plugins -o -path ./docker-config \) -prune -o -name '*.sh' -print | sort)
for script in "${scripts[@]}"; do
    bash -n "${script}"
done
shellcheck -x --source-path=SCRIPTDIR "${scripts[@]}"
ruff check .
ruff format --check .
# The deployment gate's tests (model_gate.py; stdlib unittest, nothing to install)
python3 -m unittest discover -s tests
kubectl kustomize k8s/gke >/dev/null
kubectl kustomize k8s/https-redirect >/dev/null
echo "k8s/gke: renders"
echo "check.sh: all checks passed"
