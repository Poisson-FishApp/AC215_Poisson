#!/usr/bin/env python
"""
Find the fish in a photo (the auto-crop preview), for the app's confirm-crop step.

  1. Pull the ONNX fish detector (trained by fish-detection) from gs://<BUCKET>/<DETECTOR_MODEL>
  2. Take an input image (CLI path or HTTP upload)
  3. Return the margin-expanded boxes of the fish it found (most confident first), in
     original-image pixels

The frontend shows the first box as a crop preview the angler can adjust; if they confirm, it
crops client-side and sends the crop to the classifier. The other boxes are the other fish in the
photo, offered one at a time. This service never classifies.

DETECTOR_ENABLED=false is the off switch: the model isn't downloaded and /detect
answers {"enabled": false, ...}, which makes the app skip the crop step entirely.

Usage:
  python detector_service.py detect path/to/fish.jpg
  python detector_service.py serve [--port 8004]   # POST /detect (form field "file"), GET /health
"""

# -- IMPORTS ----------------------------------------------
import argparse
import io
import json
import os
import sys
import tempfile

import numpy as np
import onnxruntime
from google.cloud import storage
from PIL import Image
from pillow_heif import register_heif_opener

register_heif_opener()  # lets PIL open iPhone HEIC photos

# -- CONFIG -----------------------------------------------
PROJECT_ID = os.environ.get("GCP_PROJECT", "ac215-poisson")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
MODEL_DIR = os.environ.get("MODEL_DIR", os.path.join(tempfile.gettempdir(), "poisson-detector"))
PORT = int(os.environ.get("PORT", "8004"))

# The off switch: "false" serves {"enabled": false} without loading anything
ENABLED = os.environ.get("DETECTOR_ENABLED", "true").lower() not in ("false", "0", "no", "")
# A blob name in BUCKET (or a local path): the ONNX export from fish-detection
DETECTOR_MODEL = os.environ.get("DETECTOR_MODEL", "models/fish-detector/run_1794104166/best.onnx")
DETECTOR_CONF = float(os.environ.get("DETECTOR_CONF", "0.30"))  # below this, report no fish
DETECTOR_MARGIN = float(os.environ.get("DETECTOR_MARGIN", "0.15"))  # grow the box; training boxes are loose
DETECTOR_MAX_BOXES = int(os.environ.get("DETECTOR_MAX_BOXES", "5"))  # at most this many fish per photo
DETECTOR_NMS_IOU = float(os.environ.get("DETECTOR_NMS_IOU", "0.5"))  # boxes overlapping more are the same fish
DETECTOR_SIZE = 640  # must match the ONNX export imgsz


# -- DETECTOR ---------------------------------------------
class Detector:
    """
    Single-class fish detector (the ONNX export from fish-detection), on CPU.
    Same preprocessing and box logic as cnn-deploy's built-in copy.
    """

    def __init__(self):
        path = DETECTOR_MODEL
        if not os.path.exists(path):  # not a local file: a blob name in BUCKET
            local = os.path.join(MODEL_DIR, path.replace("/", "_"))
            if not os.path.exists(local):
                os.makedirs(os.path.dirname(local), exist_ok=True)
                print(f"Downloading gs://{BUCKET}/{path}")
                storage.Client(project=PROJECT_ID).bucket(BUCKET).blob(path).download_to_filename(local)
            path = local
        self.session = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        print(f"Loaded fish detector {DETECTOR_MODEL}")

    def best_box(self, image):
        """
        uint8 RGB array (H, W, 3) -> (x1, y1, x2, y2, confidence) of the most
        confident fish in original-image pixels, or None if none clears DETECTOR_CONF.
        """
        boxes = self.boxes(image)
        return boxes[0] if boxes else None

    def boxes(self, image):
        """
        uint8 RGB array (H, W, 3) -> [(x1, y1, x2, y2, confidence), ...] of the fish in the photo,
        most confident first, in original-image pixels: every box over DETECTOR_CONF, with the
        duplicates the model proposes for the same fish merged (NMS), at most DETECTOR_MAX_BOXES.
        """
        height, width = image.shape[:2]
        scale = min(DETECTOR_SIZE / height, DETECTOR_SIZE / width)
        new_w, new_h = round(width * scale), round(height * scale)
        resized = np.asarray(Image.fromarray(image).resize((new_w, new_h)), dtype=np.float32)
        canvas = np.full((DETECTOR_SIZE, DETECTOR_SIZE, 3), 114, dtype=np.float32)
        pad_x, pad_y = (DETECTOR_SIZE - new_w) // 2, (DETECTOR_SIZE - new_h) // 2
        canvas[pad_y : pad_y + new_h, pad_x : pad_x + new_w] = resized
        batch = (canvas / 255).transpose(2, 0, 1)[None]

        # (1, 4 + classes, anchors): xywh in detector-input pixels, then class scores
        pred = self.session.run(None, {self.input_name: batch})[0][0]
        scores = pred[4:].max(axis=0)
        found = []
        for i in np.argsort(-scores):  # most confident first
            if scores[i] < DETECTOR_CONF:
                break
            xc, yc, w, h = pred[:4, i]
            x1, y1 = (xc - w / 2 - pad_x) / scale, (yc - h / 2 - pad_y) / scale
            x2, y2 = (xc + w / 2 - pad_x) / scale, (yc + h / 2 - pad_y) / scale
            x1, x2 = (min(max(x, 0), width) for x in (x1, x2))
            y1, y2 = (min(max(y, 0), height) for y in (y1, y2))
            if x2 - x1 < 8 or y2 - y1 < 8:  # degenerate or off-frame box: not a fish
                continue
            box = (x1, y1, x2, y2)
            # The model proposes several boxes for one fish: keep the most confident (NMS)
            if any(_iou(box, kept[:4]) > DETECTOR_NMS_IOU for kept in found):
                continue
            found.append((x1, y1, x2, y2, float(scores[i])))
            if len(found) == DETECTOR_MAX_BOXES:
                break
        return found

    def detect(self, image_bytes):
        """
        Raw image bytes -> {"enabled", "found", "width", "height", "box", "confidence", "boxes"}.
        box / confidence: the most confident fish; boxes: every fish, most confident first, as
        {"box", "confidence"}. Boxes are margin-expanded, in pixels of the image as decoded here
        (EXIF rotation ignored, matching the frontend's imageOrientation: 'none').
        """
        image = _decode(image_bytes)
        height, width = image.shape[:2]
        result = {"enabled": True, "found": False, "width": width, "height": height, "boxes": []}
        for x1, y1, x2, y2, conf in self.boxes(image):
            # Expand the box: training boxes are loose, so detector crops include
            # context around the fish; a margin also forgives a slightly-off box
            dx, dy = (x2 - x1) * DETECTOR_MARGIN, (y2 - y1) * DETECTOR_MARGIN
            box = [int(max(x1 - dx, 0)), int(max(y1 - dy, 0)), int(min(x2 + dx, width)), int(min(y2 + dy, height))]
            result["boxes"].append({"box": box, "confidence": conf})
        if result["boxes"]:
            result["found"] = True
            result["box"] = result["boxes"][0]["box"]
            result["confidence"] = result["boxes"][0]["confidence"]
        return result


def _iou(a, b):
    """Intersection over union of two (x1, y1, x2, y2) boxes."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _decode(image_bytes):
    """
    Raw bytes -> uint8 RGB array (H, W, 3). PIL doesn't apply EXIF rotation,
    so the box refers to the stored pixels — same convention as cnn-deploy
    and the frontend's client-side crop.
    """
    try:
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    except Exception as e:
        raise ValueError(f"Could not decode image: {e}") from e
    return np.asarray(image)


# -- SERVER -----------------------------------------------
def create_app(detector):
    from fastapi import FastAPI, File, HTTPException, UploadFile

    app = FastAPI(title="Poisson fish detector")

    @app.get("/health")
    def health():
        return {"status": "ok", "enabled": detector is not None, "model": DETECTOR_MODEL if detector else None}

    @app.post("/detect")
    async def detect(file: UploadFile = File(...)):
        image = await file.read()
        if not image:
            raise HTTPException(status_code=400, detail="The uploaded file is empty")
        if detector is None:
            return {"enabled": False, "found": False, "width": 0, "height": 0, "boxes": []}
        try:
            return detector.detect(image)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    return app


# -- MAIN -------------------------------------------------
def parse_args():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="command", required=True)

    det = sub.add_parser("detect", help="find the fish in one image file")
    det.add_argument("image", help="path to the image")

    srv = sub.add_parser("serve", help="run the HTTP detection server")
    srv.add_argument("--host", default="0.0.0.0")
    srv.add_argument("--port", type=int, default=PORT)
    return p.parse_args()


def main():
    args = parse_args()
    detector = Detector() if ENABLED else None
    if detector is None:
        print("Detector disabled (DETECTOR_ENABLED=false): /detect will answer enabled=false")

    if args.command == "detect":
        if detector is None:
            sys.exit("Detector disabled (DETECTOR_ENABLED=false)")
        with open(args.image, "rb") as f:
            image = f.read()
        try:
            print(json.dumps(detector.detect(image), indent=2))
        except ValueError as e:
            sys.exit(str(e))
    else:
        import uvicorn

        uvicorn.run(create_app(detector), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
