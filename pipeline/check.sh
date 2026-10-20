#!/bin/sh
# Last pipeline step: send the sample input through the running app and save the output.
#   input:  /pipeline/sample_input/mahi_mahi.jpg + a question
#   output: /pipeline/output/predict.json, chat_first.json, chat_question.json
#   log:    /pipeline/logs/04_check.log
set -e

API="${API_URL:-http://api-service:9000}"
IMAGE=/pipeline/sample_input/mahi_mahi.jpg
OUT=/pipeline/output
LOG=/pipeline/logs/04_check.log
mkdir -p "$OUT"

log() { echo "[$(date -u '+%Y-%m-%d %H:%M:%S UTC')] $*" | tee -a "$LOG"; }
: > "$LOG"

log "Pipeline check: sending sample input through $API"

# cnn-deploy downloads the newest model at startup; wait until the API can reach it
log "Waiting for the API and the CNN server to be ready"
i=0
until curl -sf -o /dev/null -F "file=@$IMAGE;type=image/jpeg" "$API/predict"; do
    i=$((i + 1))
    if [ "$i" -ge 60 ]; then
        log "FAILED: /predict not ready after 5 minutes"
        exit 1
    fi
    sleep 5
done
log "Ready after $((i * 5)) s"

# 1. Photo -> species (api-service -> cnn-deploy -> trained CNN)
log "POST /predict with $(basename "$IMAGE") (true species: mahi_mahi)"
curl -sf -F "file=@$IMAGE;type=image/jpeg" "$API/predict" > "$OUT/predict.json"
log "Response: $(cat "$OUT/predict.json")"
SPECIES=$(sed -n 's/.*"species":"\([^"]*\)".*/\1/p' "$OUT/predict.json")

# 2. First chat answer after the photo (message null, species from step 1)
log "POST /chat (first answer for species '$SPECIES')"
curl -sf -H "Content-Type: application/json" \
    -d "{\"message\": null, \"species\": \"$SPECIES\", \"history\": []}" \
    "$API/chat" > "$OUT/chat_first.json"
log "Response: $(cat "$OUT/chat_first.json")"

# 3. A follow-up question
QUESTION="What is the bag limit for $SPECIES in the Gulf?"
log "POST /chat with question: $QUESTION"
curl -sf -H "Content-Type: application/json" \
    -d "{\"message\": \"$QUESTION\", \"species\": \"$SPECIES\", \"history\": []}" \
    "$API/chat" > "$OUT/chat_question.json"
log "Response: $(cat "$OUT/chat_question.json")"

log "PASSED: outputs written to pipeline/output/"
