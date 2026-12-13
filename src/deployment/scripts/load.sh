#!/usr/bin/env bash
# Keep the API busy, to watch the autoscaler (kubectl -n poisson get hpa -w): requests for Florida's
# species list, which the API fetches from location-service and gzips. They never call Gemini or the
# fish identifier, so they cost nothing, and the CPU they take in the API is what the HPA sees.
#   ./scripts/load.sh 3000 16 http://<the app's address>
set -euo pipefail
requests="${1:?How many requests?}"
parallel="${2:-16}"
page="${3:?Give the address of the app, e.g. http://34.0.0.1}"
results=$(mktemp)
trap 'rm -f "${results}"' EXIT

echo "Sending ${requests} species-list requests to ${page}, ${parallel} at a time..."
start=${SECONDS}
seq "${requests}" | xargs -P "${parallel}" -I{} \
    curl -s -o /dev/null -m 60 -H 'Accept-Encoding: gzip' -w '%{http_code} %{time_total}\n' \
    "${page}/api/species?jurisdiction=Florida" >"${results}" || true # failures are counted below
seconds=$((SECONDS - start))

ok=$(awk '$1 == 200' "${results}" | wc -l)
failed=$((requests - ok))
p95=$(awk '$1 == 200 { print $2 }' "${results}" | sort -n | awk '{ t[NR] = $1 } END { print NR ? t[int(NR * 0.95 + 0.5)] : "-" }')
echo "${ok} of ${requests} OK in ${seconds} s, 95% within ${p95} s"
if ((failed > 0)); then
    echo "Failed:"
    awk '$1 != 200 { print "  HTTP " $1 }' "${results}" | sort | uniq -c
fi
((failed == 0))
