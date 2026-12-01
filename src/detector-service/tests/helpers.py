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
    """Anchors with fish boxes: (xc, yc, w, h in detector-input pixels, score), plus one empty anchor."""

    def __init__(self, xc, yc, w, h, score, *more):
        anchors = [(xc, yc, w, h, score), *more]
        self.pred = np.zeros((1, 5, len(anchors) + 1), dtype=np.float32)
        for i, anchor in enumerate(anchors):
            self.pred[0, :, i] = anchor

    def run(self, *args, **kwargs):
        return [self.pred]


def fake_detector(xc=320.0, yc=320.0, w=160.0, h=96.0, score=0.9, *more):
    """A detector that sees one fish (the arguments), or more: each extra (xc, yc, w, h, score) tuple."""
    detector = Detector.__new__(Detector)  # skip __init__: no model file involved
    detector.session = FakeSession(xc, yc, w, h, score, *more)
    detector.input_name = "images"
    return detector
