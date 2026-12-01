"""api/feedback.py on its own: ids, the local files, and the bucket upload (HTTP stubbed)."""

import datetime
import json

import httpx
import pytest
from api import feedback

RECORD = {"predicted": "scup", "correct": "pinfish", "content_type": "image/jpeg"}


def test_ids_sort_by_time_under_a_date_folder():
    now = datetime.datetime(2026, 12, 1, 9, 5, 7, tzinfo=datetime.UTC)
    first = feedback.new_id(now)
    assert first.startswith("2026-12-01/090507-") and len(first.split("-")[-1]) == 8
    assert feedback.new_id(now) != first  # random suffix


def test_write_local_puts_the_photo_and_record_side_by_side(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", str(tmp_path))
    photo, meta = feedback.write_local("2026-12-01/090507-abcd1234", b"img", {**RECORD, "content_type": "image/png"})
    assert photo == str(tmp_path / "2026-12-01" / "090507-abcd1234.png")
    assert meta == str(tmp_path / "2026-12-01" / "090507-abcd1234.json")
    assert json.load(open(meta))["photo"] == "090507-abcd1234.png"


def test_unknown_image_types_are_saved_as_jpg(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "FEEDBACK_DIR", str(tmp_path))
    photo, _ = feedback.write_local("d/x", b"img", {**RECORD, "content_type": "image/tiff"})
    assert photo.endswith("x.jpg")


def test_upload_sends_both_objects_with_the_token(monkeypatch):
    sent = []

    class FakeClient:
        def __init__(self, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, params, content, headers):
            sent.append((url, params["name"], content, headers))
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(feedback, "FEEDBACK_BUCKET", "poisson-app")
    monkeypatch.setattr(feedback, "access_token", lambda: "tok")
    monkeypatch.setattr(feedback.httpx, "Client", FakeClient)
    feedback.upload("2026-12-01/090507-abcd1234", b"img", RECORD)
    assert [name for _, name, _, _ in sent] == [
        "feedback/2026-12-01/090507-abcd1234.jpg",
        "feedback/2026-12-01/090507-abcd1234.json",
    ]
    assert all(url.endswith("/b/poisson-app/o") and h["Authorization"] == "Bearer tok" for url, _, _, h in sent)
    assert sent[0][2] == b"img" and sent[0][3]["Content-Type"] == "image/jpeg"
    assert json.loads(sent[1][2])["correct"] == "pinfish" and sent[1][3]["Content-Type"] == "application/json"


def test_upload_raises_on_a_refused_object(monkeypatch):
    class FakeClient:
        def __init__(self, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kwargs):
            return httpx.Response(403, request=httpx.Request("POST", url))

    monkeypatch.setattr(feedback, "FEEDBACK_BUCKET", "poisson-app")
    monkeypatch.setattr(feedback, "access_token", lambda: "tok")
    monkeypatch.setattr(feedback.httpx, "Client", FakeClient)
    with pytest.raises(httpx.HTTPStatusError):
        feedback.upload("d/x", b"img", RECORD)
