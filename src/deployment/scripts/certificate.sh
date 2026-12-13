#!/usr/bin/env bash
# The HTTPS certificates' status (deploy_base's Google-managed certificates, all in the poisson-certmap):
#   ./scripts/certificate.sh          their state now: PROVISIONING, then ACTIVE once Google has issued them
#   ./scripts/certificate.sh wait     check every minute until all are ACTIVE (up to an hour)
# poisson.lol is checked through its DNS (the CNAME records in deploy_base's dns_records output);
# the DuckDNS name through the load balancer, once the Gateway serves it on port 443.
set -euo pipefail

for attempt in $(seq 1 60); do
    report="$(gcloud certificate-manager certificates list --project "${GCP_PROJECT}" \
        --format="csv[no-heading](name,managed.domains.list(separator=' '),managed.state,managed.authorizationAttemptInfo[].state.list(separator=' '),managed.authorizationAttemptInfo[].failureReason.list(separator=' '))")"
    [[ -n "${report}" ]] || { echo "No certificates: deploy_base has no app:domain (HTTP only)" >&2; exit 1; }
    pending=0
    while IFS=, read -r name domains state authorizations failures; do
        echo "[$(date -u +%H:%M:%S)] ${name} (${domains}): ${state:-?} (authorization: ${authorizations:-?}${failures:+, ${failures}})"
        [[ "${state}" == ACTIVE ]] || pending=1
    done <<<"${report}"
    if ((pending == 0)); then
        echo "HTTPS is ready on every name."
        exit 0
    fi
    [[ "${1:-}" == wait ]] || exit 0
    ((attempt < 60)) && sleep 60
done
echo "Still not ACTIVE after an hour: check each name's DNS records (deploy_base's dns_records output)" >&2
exit 1
