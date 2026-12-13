"""Limits on /chat, the endpoint that spends Gemini calls, since the API is public.

Sizes: anything bigger than a real chat is refused (422) before it reaches rag-service. The
frontend sends at most MAX_HISTORY_TURNS earlier messages and caps the chat box at
MAX_QUESTION_CHARS, so normal use never hits them. rag-service has the same limits.

Rate: each client (IP address) gets CHAT_RATE_LIMIT questions per minute; more answers 429 with
Retry-After. Kept in memory, so the limit applies per instance (Cloud Run or the HPA may run a few) and resets
when one restarts. It stops runaway scripts and casual abuse; the hard ceilings on cost are
rag-service's max instances and the Vertex AI quota.
"""

import math
import os
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

MAX_QUESTION_CHARS = 1000  # a real question is well under 300
MAX_SPECIES_CHARS = 100
MAX_RAG_KEYS = 20  # a class has a few (its own key and its groups')
MAX_KEY_CHARS = 100
MAX_HISTORY_TURNS = 20  # rag-service only uses the last 6 (rag_config.HISTORY_TURNS)
MAX_TURN_CHARS = 8000  # the bot's own answers come back in the history, and can be long
MAX_NOTE_CHARS = 500  # a /feedback note, or a catch log note
MAX_LOG_PHOTO_CHARS = 350_000  # a log entry's thumbnail data URL (~250 KB): the frontend makes ~20-40 KB
MAX_FEEDBACK_IMAGE_BYTES = 12 * 1024 * 1024  # a phone photo is a few MB; a crop much less

CHAT_RATE_LIMIT = int(os.environ.get("CHAT_RATE_LIMIT", "10"))  # questions per client per minute; 0: off
WINDOW = 60.0  # seconds
# Which X-Forwarded-For entry is the client, counted from the end: the proxies in front each append
# one. Cloud Run's front end appends the client's address: 1 (the last). Google's external load
# balancer (the GKE Gateway) appends the client's, then its own: 2 (k8s/base/api-service.yaml).
TRUSTED_PROXY_HOPS = max(1, int(os.environ.get("TRUSTED_PROXY_HOPS", "1")))

_recent = defaultdict(deque)  # client -> times of its questions in the last WINDOW


def client_ip(request: Request, hops=None):
    """The caller's IP address. The proxy in front appends it to X-Forwarded-For, after whatever the
    client sent itself, so it's the entry the client can't fake: the last on Cloud Run, the second to
    last behind Google's load balancer (TRUSTED_PROXY_HOPS)."""
    hops = hops or TRUSTED_PROXY_HOPS
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        entries = [entry.strip() for entry in forwarded.split(",") if entry.strip()]
        if entries:
            return entries[-min(hops, len(entries))]
    return request.client.host if request.client else "unknown"


def check_chat_rate(request: Request):
    """Count one question from this client, or refuse it (429) if it's over the limit."""
    if CHAT_RATE_LIMIT <= 0:
        return
    now = time.monotonic()
    if len(_recent) > 10_000:  # forget clients with nothing in the window, so memory stays small
        for key in [k for k, times in _recent.items() if not times or now - times[-1] > WINDOW]:
            del _recent[key]
    times = _recent[client_ip(request)]
    while times and now - times[0] > WINDOW:
        times.popleft()
    if len(times) >= CHAT_RATE_LIMIT:
        retry_after = max(1, math.ceil(WINDOW - (now - times[0])))
        raise HTTPException(
            status_code=429,
            detail="Too many questions; please wait a minute and try again",
            headers={"Retry-After": str(retry_after)},
        )
    times.append(now)
