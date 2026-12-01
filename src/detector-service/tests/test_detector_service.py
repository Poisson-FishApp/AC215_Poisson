"""Detector tests with a stubbed ONNX session: no model download, no network.

The stub pretends the model saw one fish at a fixed box in detector-input
pixels; the tests check the service's own work around it — letterbox mapping
back to image pixels, the confidence cutoff, margin expansion, the off switch
and input validation.
"""

import io
import os
import sys

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from detector_service import Detector, create_app  # noqa: E402


def image_bytes(width=200, height=100):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (0, 120, 200)).save(buffer, "JPEG")
    return buffer.getvalue()


class FakeSession:
    """One anchor with a fish box (xc, yc, w, h in detector-input pixels) at `score`."""

    def __init__(self, xc, yc, w, h, score):
        self.pred = np.zeros((1, 5, 2), dtype=np.float32)
        self.pred[0, :, 0] = [xc, yc, w, h, score]

    def run(self, *args, **kwargs):
        return [self.pred]


def fake_detector(xc=320.0, yc=320.0, w=160.0, h=96.0, score=0.9):
    detector = Detector.__new__(Detector)  # skip __init__: no model file involved
    detector.session = FakeSession(xc, yc, w, h, score)
    detector.input_name = "images"
    return detector


def test_detect_maps_the_box_back_to_image_pixels():
    # A 200x100 image letterboxes at scale 3.2 with a 160 px top pad; the fake fish
    # at the input's center maps to (75, 35)-(125, 65), then the 15% margin expands
    # it to (67.5, 30.5)-(132.5, 69.5), truncated to ints.
    client = TestClient(create_app(fake_detector()))
    response = client.post("/detect", files={"file": ("f.jpg", image_bytes(200, 100), "image/jpeg")})
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] and body["found"]
    assert (body["width"], body["height"]) == (200, 100)
    assert body["box"] == [67, 30, 132, 69]
    assert abs(body["confidence"] - 0.9) < 1e-5


def test_below_the_confidence_cutoff_is_no_fish():
    client = TestClient(create_app(fake_detector(score=0.2)))  # < DETECTOR_CONF 0.30
    body = client.post("/detect", files={"file": ("f.jpg", image_bytes(), "image/jpeg")}).json()
    assert body["enabled"] and not body["found"]
    assert "box" not in body


def test_a_degenerate_box_is_no_fish():
    client = TestClient(create_app(fake_detector(w=10.0)))  # ~3 px wide in image pixels
    body = client.post("/detect", files={"file": ("f.jpg", image_bytes(), "image/jpeg")}).json()
    assert body["enabled"] and not body["found"]


def test_the_off_switch():
    client = TestClient(create_app(None))  # what serving with DETECTOR_ENABLED=false builds
    health = client.get("/health").json()
    assert health == {"status": "ok", "enabled": False, "model": None}
    body = client.post("/detect", files={"file": ("f.jpg", image_bytes(), "image/jpeg")}).json()
    assert body == {"enabled": False, "found": False, "width": 0, "height": 0}


def test_an_unreadable_image_is_a_400():
    client = TestClient(create_app(fake_detector()))
    response = client.post("/detect", files={"file": ("f.jpg", b"not an image", "image/jpeg")})
    assert response.status_code == 400


def test_an_empty_upload_is_a_400():
    client = TestClient(create_app(fake_detector()))
    response = client.post("/detect", files={"file": ("f.jpg", b"", "image/jpeg")})
    assert response.status_code == 400
