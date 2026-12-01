"""POST /feedback: the angler's species correction is validated, logged and stored (api/feedback.py)."""

import json
import os

import pytest
from api import feedback
from api.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


@pytest.fixture(autouse=True)
def local_only(monkeypatch, tmp_path):
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", str(tmp_path))
    monkeypatch.setattr(feedback, "FEEDBACK_BUCKET", "")
    return tmp_path


def send(**fields):
    data = {
        "predicted": "scup",
        "correct": "pinfish",
        "confidence": "0.81",
        "jurisdiction": "Florida",
        "model": "release_1/bioclip-2@abcdef0",
        **fields,
    }
    return client.post("/feedback", data=data, files={"file": ("crop.jpg", b"jpeg bytes", "image/jpeg")})


def test_feedback_is_stored_with_the_photo(local_only):
    response = send(note="  Caught it off a pier  ")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stored"] is True
    date, name = body["id"].split("/")
    photo, meta = local_only / date / f"{name}.jpg", local_only / date / f"{name}.json"
    assert photo.read_bytes() == b"jpeg bytes"
    record = json.loads(meta.read_text())
    assert record["predicted"] == "scup" and record["correct"] == "pinfish"
    assert record["confidence"] == 0.81 and record["jurisdiction"] == "Florida"
    assert record["model"] == "release_1/bioclip-2@abcdef0"
    assert record["note"] == "Caught it off a pier"
    assert record["id"] == body["id"] and record["photo"] == f"{name}.jpg"


def test_only_the_correction_is_required(local_only):
    response = client.post(
        "/feedback", data={"correct": "pinfish"}, files={"file": ("f.png", b"png bytes", "image/png")}
    )
    assert response.status_code == 200
    date, name = response.json()["id"].split("/")
    assert (local_only / date / f"{name}.png").exists()
    record = json.loads((local_only / date / f"{name}.json").read_text())
    assert record["predicted"] is None and record["confidence"] is None and record["note"] is None


def test_feedback_refuses_bad_input():
    assert send(correct="").status_code == 422
    assert send(correct="x" * 101).status_code == 422
    assert send(confidence="1.5").status_code == 422
    assert (
        client.post(
            "/feedback", data={"correct": "pinfish"}, files={"file": ("notes.txt", b"hello", "text/plain")}
        ).status_code
        == 400
    )
    assert (
        client.post("/feedback", data={"correct": "pinfish"}, files={"file": ("f.jpg", b"", "image/jpeg")}).status_code
        == 400
    )
    assert client.post("/feedback").status_code == 422


def test_a_huge_photo_is_refused(monkeypatch):
    from api import limits

    monkeypatch.setattr(limits, "MAX_FEEDBACK_IMAGE_BYTES", 5)
    assert send().status_code == 422


def test_feedback_is_uploaded_when_a_bucket_is_set(monkeypatch):
    uploads = []
    monkeypatch.setattr(feedback, "FEEDBACK_BUCKET", "poisson-app")
    monkeypatch.setattr(
        feedback, "upload", lambda feedback_id, image, record: uploads.append((feedback_id, record["correct"]))
    )
    body = send().json()
    assert body["stored"] is True and uploads == [(body["id"], "pinfish")]


def test_a_failed_upload_still_succeeds(monkeypatch, local_only):
    def boom(feedback_id, image, record):
        raise RuntimeError("no permission on the bucket")

    monkeypatch.setattr(feedback, "FEEDBACK_BUCKET", "poisson-app")
    monkeypatch.setattr(feedback, "upload", boom)
    body = send().json()
    assert body["stored"] is True  # the local copy
    assert any(name.endswith(".json") for _, _, files in os.walk(local_only) for name in files)


def test_nothing_storable_is_reported(monkeypatch):
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", "/dev/null/nowhere")  # can't create folders under a file
    body = send().json()
    assert body["stored"] is False and "/" in body["id"]


def test_feedback_is_rate_limited(monkeypatch):
    from api import limits

    monkeypatch.setattr(limits, "CHAT_RATE_LIMIT", 2)
    assert send().status_code == 200
    assert send().status_code == 200
    response = send()
    assert response.status_code == 429 and "Retry-After" in response.headers
