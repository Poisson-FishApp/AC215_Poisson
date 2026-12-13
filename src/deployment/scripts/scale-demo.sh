#!/usr/bin/env bash
# The scaling demo, step by step, printing each command before its output (for screenshots, the video
# and the MS5 write-up):
#   1. by hand: the frontend from 2 copies to 4 and back, with `kubectl scale`
#   2. automatically: load on the API, and its HorizontalPodAutoscaler adding copies, then removing them
#   ./scripts/scale-demo.sh                          (both parts)
#   ./scripts/scale-demo.sh manual                   only part 1
#   ./scripts/scale-demo.sh auto http://<the app>    only part 2 (default address: deploy_base's IP)
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
stack="${STACK:-dev}"
output() { (cd "$1" && pulumi stack output --stack "${stack}" "$2"); }
part="${1:-all}"
page="${2:-http://$(output deploy_base gateway_ip)}"

cluster="$(output deploy_k8s cluster_name)"
zone="$(output deploy_k8s cluster_location)"
gcloud container clusters get-credentials "${cluster}" --zone "${zone}" --project "${GCP_PROJECT}" >/dev/null 2>&1
k() { kubectl --context "gke_${GCP_PROJECT}_${zone}_${cluster}" -n poisson "$@"; }
run() { printf '\n[%s] $ kubectl -n poisson %s\n' "$(date -u +%H:%M:%S)" "$*"; k "$@"; }

# Wait until a deployment has this many ready copies, showing its pods every few seconds
wait_ready() {
    local name="$1" want="$2"
    for _ in $(seq 1 60); do
        run get pods -l "app=${name}" -o wide
        [[ "$(k get deployment "${name}" -o jsonpath='{.status.readyReplicas}')" == "${want}" &&
           "$(k get pods -l "app=${name}" --no-headers | wc -l)" == "${want}" ]] && return 0
        sleep 5
    done
    echo "Timed out waiting for ${want} ready copies of ${name}" >&2
    return 1
}

if [[ "${part}" == all || "${part}" == manual ]]; then
    echo "=== 1. Scaling by hand: the web app, 2 -> 4 -> 2 copies"
    run get deployments
    run scale deployment/frontend --replicas=4
    wait_ready frontend 4
    run scale deployment/frontend --replicas=2
    wait_ready frontend 2
fi

if [[ "${part}" == all || "${part}" == auto ]]; then
    echo
    echo "=== 2. Autoscaling: load on the API (${page}), watched by its HorizontalPodAutoscaler"
    run get hpa api-service
    ./scripts/load.sh 20000 48 "${page}" >/tmp/scale-demo-load.log 2>&1 &
    load=$!
    # The HPA reads the pods' CPU every 15 s or so; show it and the pods while the load runs
    while kill -0 "${load}" 2>/dev/null; do
        run get hpa api-service
        run get pods -l app=api-service
        sleep 20
    done
    wait "${load}" || true
    echo
    cat /tmp/scale-demo-load.log
    echo
    echo "The load has stopped: about a minute later the HPA removes the extra copies (scaleDown window 60 s)."
    for _ in 1 2 3 4 5 6; do
        sleep 20
        run get hpa api-service
    done
    run get pods -l app=api-service
fi
