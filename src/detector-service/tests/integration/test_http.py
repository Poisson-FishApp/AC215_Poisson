"""detector-service over HTTP, with a stubbed ONNX session (tests/helpers.py): no model download, no network.

The stub pretends the model saw one fish at a fixed box in detector-input pixels; the tests check the
service's own work around it through the FastAPI app: letterbox mapping back to image pixels, the
confidence cutoff, the off switch and input validation.
"""

from detector_service import create_app
from fastapi.testclient import TestClient
from helpers import fake_detector, image_bytes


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
    assert body == {"enabled": False, "found": False, "width": 0, "height": 0, "boxes": []}


def test_several_fish_come_back_as_boxes():
    detector = fake_detector(160.0, 320.0, 120.0, 80.0, 0.9, (480.0, 320.0, 120.0, 80.0, 0.6))
    client = TestClient(create_app(detector))
    body = client.post("/detect", files={"file": ("f.jpg", image_bytes(640, 640), "image/jpeg")}).json()
    assert body["found"] and [round(b["confidence"], 2) for b in body["boxes"]] == [0.9, 0.6]
    assert body["box"] == body["boxes"][0]["box"]


def test_an_unreadable_image_is_a_400():
    client = TestClient(create_app(fake_detector()))
    response = client.post("/detect", files={"file": ("f.jpg", b"not an image", "image/jpeg")})
    assert response.status_code == 400


def test_an_empty_upload_is_a_400():
    client = TestClient(create_app(fake_detector()))
    response = client.post("/detect", files={"file": ("f.jpg", b"", "image/jpeg")})
    assert response.status_code == 400
