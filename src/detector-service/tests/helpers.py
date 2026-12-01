"""Test helpers: a stand-in for the ONNX session, so no model download or network is needed."""

import io

import numpy as np
from detector_service import Detector
from PIL import Image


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
