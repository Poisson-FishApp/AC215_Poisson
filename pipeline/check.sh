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

# The fish identifier (zero-shot-deploy, or cnn-deploy with CLASSIFIER=cnn) downloads its model at
# startup; wait until the API can reach it
log "Waiting for the API and the fish identifier to be ready"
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

# 1. Photo + where it was caught -> species (api-service -> zero-shot-deploy, BioCLIP 2; or the CNN)
JURISDICTION="Federal - Gulf"
log "POST /predict with $(basename "$IMAGE") caught in '$JURISDICTION' (true species: mahi-mahi, Coryphaena hippurus)"
curl -sf -F "file=@$IMAGE;type=image/jpeg" -F "jurisdiction=$JURISDICTION" "$API/predict" > "$OUT/predict.json"
log "Response: $(cat "$OUT/predict.json")"
# The first "species" in the response is the prediction (zero-shot's top_k lists more after it)
SPECIES=$(grep -o '"species":"[^"]*"' "$OUT/predict.json" | head -n 1 | cut -d '"' -f 4)

# 2. First chat answer after the photo (message null, species from step 1, the location)
log "POST /chat (first answer for species '$SPECIES')"
curl -sf -H "Content-Type: application/json" \
    -d "{\"message\": null, \"species\": \"$SPECIES\", \"history\": [], \"location\": {\"jurisdiction\": \"$JURISDICTION\", \"kind\": \"federal\", \"nearest_state\": \"Florida\"}}" \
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
