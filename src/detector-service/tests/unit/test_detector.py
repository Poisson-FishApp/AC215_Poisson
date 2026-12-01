"""Detector on its own (no HTTP): letterboxing, the confidence cutoff, the margin, decoding, and where the
model file comes from. The ONNX session is stubbed (tests/helpers.py)."""

import detector_service
import numpy as np
import pytest
from detector_service import Detector, _decode
from helpers import FakeSession, fake_detector, image_bytes


def test_best_box_undoes_the_letterbox():
    # 200x100 image -> scale 3.2, 160 px top pad; a 160x96 box at the input's center is (75, 35)-(125, 65)
    image = np.zeros((100, 200, 3), dtype=np.uint8)
    x1, y1, x2, y2, conf = fake_detector().best_box(image)
    assert (x1, y1, x2, y2) == pytest.approx((75, 35, 125, 65))
    assert conf == pytest.approx(0.9)


def test_best_box_clips_to_the_image():
    image = np.zeros((640, 640, 3), dtype=np.uint8)
    x1, y1, x2, y2, _ = fake_detector(xc=620.0, yc=20.0, w=100.0, h=100.0).best_box(image)
    assert (x1, y1, x2, y2) == pytest.approx((570, 0, 640, 70))


def test_best_box_below_the_cutoff_is_none():
    assert fake_detector(score=detector_service.DETECTOR_CONF - 0.01).best_box(np.zeros((64, 64, 3), np.uint8)) is None


def test_detect_expands_the_box_by_the_margin():
    result = fake_detector().detect(image_bytes(200, 100))
    assert result["found"] and result["box"] == [67, 30, 132, 69]  # (75,35)-(125,65) grown 15%, as ints
    assert (result["width"], result["height"]) == (200, 100)


def test_detect_without_a_fish():
    assert fake_detector(score=0.1).detect(image_bytes()) == {
        "enabled": True,
        "found": False,
        "width": 200,
        "height": 100,
        "boxes": [],
    }


# Two fish side by side in a 640x640 image (scale 1, no padding), and a weaker duplicate of the first
LEFT, RIGHT = (160.0, 320.0, 120.0, 80.0, 0.9), (480.0, 320.0, 120.0, 80.0, 0.6)
LEFT_AGAIN = (170.0, 325.0, 120.0, 80.0, 0.5)  # overlaps LEFT by well over half: the same fish


def test_boxes_lists_every_fish_most_confident_first():
    image = np.zeros((640, 640, 3), dtype=np.uint8)
    boxes = fake_detector(*RIGHT, LEFT).boxes(image)
    assert [b[4] for b in boxes] == pytest.approx([0.9, 0.6])
    assert boxes[0][:4] == pytest.approx((100, 280, 220, 360))
    assert boxes[1][:4] == pytest.approx((420, 280, 540, 360))


def test_boxes_merges_duplicates_of_the_same_fish():
    image = np.zeros((640, 640, 3), dtype=np.uint8)
    boxes = fake_detector(*LEFT, LEFT_AGAIN, RIGHT).boxes(image)
    assert [b[4] for b in boxes] == pytest.approx([0.9, 0.6])  # LEFT_AGAIN folded into LEFT


def test_boxes_skips_the_ones_below_the_cutoff():
    image = np.zeros((640, 640, 3), dtype=np.uint8)
    faint = (480.0, 320.0, 120.0, 80.0, detector_service.DETECTOR_CONF - 0.01)
    assert len(fake_detector(*LEFT, faint).boxes(image)) == 1


def test_boxes_are_capped(monkeypatch):
    monkeypatch.setattr(detector_service, "DETECTOR_MAX_BOXES", 1)
    image = np.zeros((640, 640, 3), dtype=np.uint8)
    assert len(fake_detector(*LEFT, RIGHT).boxes(image)) == 1


def test_iou():
    assert detector_service._iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert detector_service._iou((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(1 / 3)
    assert detector_service._iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0


def test_detect_returns_every_fish_with_the_margin():
    result = fake_detector(*LEFT, RIGHT).detect(image_bytes(640, 640))
    assert result["found"] and len(result["boxes"]) == 2
    assert result["boxes"][0] == {"box": [82, 268, 238, 372], "confidence": pytest.approx(0.9)}
    assert result["boxes"][1]["box"] == [402, 268, 558, 372]
    assert result["box"] == result["boxes"][0]["box"]  # the first fish, as before
    assert result["confidence"] == pytest.approx(0.9)


def test_decode_gives_rgb_pixels():
    pixels = _decode(image_bytes(30, 20))
    assert pixels.shape == (20, 30, 3) and pixels.dtype == np.uint8


def test_decode_refuses_non_images():
    with pytest.raises(ValueError, match="Could not decode image"):
        _decode(b"not an image")


class FakeInferenceSession(FakeSession):
    def __init__(self, path, providers):
        super().__init__(320.0, 320.0, 160.0, 96.0, 0.9)
        self.path = path

    def get_inputs(self):
        return [type("Input", (), {"name": "images"})()]


def test_loads_a_local_model_file(tmp_path, monkeypatch):
    model = tmp_path / "best.onnx"
    model.write_bytes(b"onnx")
    monkeypatch.setattr(detector_service, "DETECTOR_MODEL", str(model))
    monkeypatch.setattr(detector_service.onnxruntime, "InferenceSession", FakeInferenceSession)
    monkeypatch.setattr(detector_service.storage, "Client", lambda **kw: pytest.fail("used the bucket"))
    detector = Detector()
    assert detector.session.path == str(model) and detector.input_name == "images"


def test_downloads_the_model_from_the_bucket_once(tmp_path, monkeypatch):
    downloads = []

    class Blob:
        def __init__(self, name):
            self.name = name

        def download_to_filename(self, path):
            downloads.append(self.name)
            with open(path, "wb") as f:
                f.write(b"onnx")

    class Client:
        def __init__(self, project):
            pass

        def bucket(self, name):
            return type("Bucket", (), {"blob": lambda self, name: Blob(name)})()

    monkeypatch.setattr(detector_service, "DETECTOR_MODEL", "models/fish-detector/run_1/best.onnx")
    monkeypatch.setattr(detector_service, "MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(detector_service.storage, "Client", Client)
    monkeypatch.setattr(detector_service.onnxruntime, "InferenceSession", FakeInferenceSession)
    Detector()
    Detector()  # the second start finds the cached file
    assert downloads == ["models/fish-detector/run_1/best.onnx"]
