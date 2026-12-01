"""Keep the angler's species corrections (POST /feedback) as labelled examples.

Each correction is a photo and a JSON record with the same id, under FEEDBACK_DIR
(default: feedback/ in the temp directory; on Cloud Run that's in memory and gone with the instance)
and, when FEEDBACK_BUCKET is set, under gs://<FEEDBACK_BUCKET>/<FEEDBACK_PREFIX>/<date>/<id>.* as
well, uploaded with the service account's token (no extra client library). The upload is best
effort: a failure is logged and the request still succeeds, since the correction is also in the
request log (monitoring.py).

Over time this is the human-labelled test set the classifier and detector never had: photos as
anglers take them, each with the species they say it is, to score a release against.
"""

import asyncio
import datetime
import json
import logging
import os
import tempfile
import uuid

import httpx

FEEDBACK_DIR = os.environ.get("FEEDBACK_DIR", os.path.join(tempfile.gettempdir(), "poisson-feedback"))
FEEDBACK_BUCKET = os.environ.get("FEEDBACK_BUCKET", "")  # e.g. poisson-app; empty: local only
FEEDBACK_PREFIX = os.environ.get("FEEDBACK_PREFIX", "feedback")

GCS_UPLOAD = "https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o"
GCS_SCOPE = "https://www.googleapis.com/auth/devstorage.read_write"

log = logging.getLogger("poisson.feedback")

EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/heic": "heic"}


def new_id(now=None):
    """<date>/<time>-<random>: sorts by time, and the date folder keeps a bucket listing manageable."""
    now = now or datetime.datetime.now(datetime.UTC)
    return f"{now:%Y-%m-%d}/{now:%H%M%S}-{uuid.uuid4().hex[:8]}"


def write_local(feedback_id, image, record):
    """The photo and record under FEEDBACK_DIR; returns the two paths."""
    extension = EXTENSIONS.get(record.get("content_type"), "jpg")
    base = os.path.join(FEEDBACK_DIR, *feedback_id.split("/"))
    os.makedirs(os.path.dirname(base), exist_ok=True)
    photo, meta = f"{base}.{extension}", f"{base}.json"
    with open(photo, "wb") as f:
        f.write(image)
    with open(meta, "w", encoding="utf-8") as f:
        json.dump({**record, "id": feedback_id, "photo": os.path.basename(photo)}, f, indent=2)
    return photo, meta


def access_token():
    """A token for the bucket from the service account (Cloud Run) or the mounted key (compose)."""
    import google.auth
    import google.auth.transport.requests

    credentials, _ = google.auth.default(scopes=[GCS_SCOPE])
    credentials.refresh(google.auth.transport.requests.Request())
    return credentials.token


def upload(feedback_id, image, record):
    """The same two objects in the bucket."""
    extension = EXTENSIONS.get(record.get("content_type"), "jpg")
    headers = {"Authorization": f"Bearer {access_token()}"}
    objects = [
        (f"{FEEDBACK_PREFIX}/{feedback_id}.{extension}", image, record.get("content_type") or "image/jpeg"),
        (
            f"{FEEDBACK_PREFIX}/{feedback_id}.json",
            json.dumps({**record, "id": feedback_id}).encode(),
            "application/json",
        ),
    ]
    with httpx.Client(timeout=30.0) as client:
        for name, data, content_type in objects:
            response = client.post(
                GCS_UPLOAD.format(bucket=FEEDBACK_BUCKET),
                params={"uploadType": "media", "name": name},
                content=data,
                headers={**headers, "Content-Type": content_type},
            )
            response.raise_for_status()


async def store(image, record):
    """Save a correction; returns (id, stored). stored is False when even the local write failed."""
    feedback_id = new_id()
    stored = True
    try:
        await asyncio.to_thread(write_local, feedback_id, image, record)
    except OSError as error:
        log.warning("feedback %s: could not write to %s: %s", feedback_id, FEEDBACK_DIR, error)
        stored = False
    if FEEDBACK_BUCKET:
        try:
            await asyncio.to_thread(upload, feedback_id, image, record)
        except Exception as error:  # the correction is in the request log either way
            log.warning("feedback %s: upload to gs://%s failed: %s", feedback_id, FEEDBACK_BUCKET, error)
            if not stored:
                return feedback_id, False
    return feedback_id, stored
