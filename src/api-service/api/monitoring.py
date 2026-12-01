"""Request logging: one structured log entry per request, for Cloud Logging.

Every request (except /health) is logged as one JSON line on stdout. Cloud Run sends stdout to Cloud
Logging, which reads a JSON line as a structured entry: "severity" sets the level, "message" is the
summary line, and the other keys become jsonPayload fields to filter on, e.g.
jsonPayload.path="/chat" or jsonPayload.latency_ms>5000. With the request's trace ID the entry is
grouped under Cloud Run's own log of that request.

Each entry has a request ID (also sent back as the X-Request-ID header), the method, path, status and
latency, and, for the requests that forward to another service, each call's service, status and
latency (`calls`), plus what the endpoint noted with note(): e.g. /predict's species, confidence and
model version, /chat's jurisdiction and number of sources. Never the question's text, the photo or
the caller's IP address.

Unexpected errors are logged with their stack trace as an Error Reporting event, so they're also
grouped in Cloud Error Reporting.
"""

import contextvars
import json
import logging
import os
import sys
import time
import traceback
import uuid

from fastapi import Request

PROJECT = os.environ.get("GCP_PROJECT", "")
SKIP_PATHS = {"/health"}  # Cloud Run and docker compose check it often; not worth an entry each

log = logging.getLogger("api-service.requests")

# What the current request's handler noted: one dict per request, shared by its coroutines
_current = contextvars.ContextVar("request_fields", default=None)


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with Cloud Logging's field names; extra fields come from `fields`."""

    def format(self, record):
        entry = {
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            **getattr(record, "fields", {}),
        }
        if record.exc_info:
            # Error Reporting groups entries of this type by their stack trace
            entry["stack_trace"] = "".join(traceback.format_exception(*record.exc_info))
            entry["@type"] = "type.googleapis.com/google.devtools.clouderrorreporting.v1beta1.ReportedErrorEvent"
        return json.dumps(entry, default=str)


def configure():
    """Log every logger in JSON on stdout (Cloud Run reads stdout; docker compose shows it too)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    # httpx logs every call it makes; the request entries already list them (`calls`)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def note(**fields):
    """Add fields to the current request's log entry (ignored outside a request)."""
    current = _current.get()
    if current is not None:
        current.update({key: value for key, value in fields.items() if value is not None})


def call(service, status, started):
    """Record a call to another service: its status (None: not reachable) and how long it took."""
    current = _current.get()
    if current is not None:
        current.setdefault("calls", []).append(
            {
                "service": service,
                "status": status if status is not None else "unreachable",
                "latency_ms": round((time.perf_counter() - started) * 1000),
            }
        )


def severity(status):
    if status >= 500:
        return logging.ERROR
    if status == 429:
        return logging.WARNING  # rate-limited: worth noticing if it happens a lot
    return logging.INFO


async def log_requests(request: Request, call_next):
    """Middleware: time the request, then log it with what the handler noted."""
    # Not logged: health checks, and the browser's CORS preflights (OPTIONS) before each POST
    if request.url.path in SKIP_PATHS or request.method == "OPTIONS":
        return await call_next(request)
    # An ID for this request, also returned as the X-Request-ID header: it finds the entry from a
    # response, and joins a later label (e.g. the angler's correction of a /predict) onto it
    request_id = uuid.uuid4().hex
    fields = {"request_id": request_id, "method": request.method, "path": request.url.path}
    trace = request.headers.get("x-cloud-trace-context", "").split("/")[0]
    if trace and PROJECT:
        fields["logging.googleapis.com/trace"] = f"projects/{PROJECT}/traces/{trace}"
    token = _current.set(fields)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        fields.update(status=500, latency_ms=round((time.perf_counter() - started) * 1000))
        log.exception("%s %s failed", request.method, request.url.path, extra={"fields": fields})
        raise
    finally:
        _current.reset(token)
    fields.update(status=response.status_code, latency_ms=round((time.perf_counter() - started) * 1000))
    response.headers["X-Request-ID"] = request_id
    log.log(
        severity(response.status_code),
        "%s %s %s %d ms",
        request.method,
        request.url.path,
        response.status_code,
        fields["latency_ms"],
        extra={"fields": fields},
    )
    return response
