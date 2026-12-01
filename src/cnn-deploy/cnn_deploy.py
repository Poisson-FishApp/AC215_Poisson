#!/usr/bin/env python
"""
Serve the fish-species CNN trained by cnn-training.

  1. Pull the model + labels from gs://<BUCKET>/<MODEL_OUTPUT_PREFIX>/<experiment>/
  2. Take an input image (CLI path or HTTP upload)
  3. If DETECTOR_MODEL is set: find the fish and crop to it (auto-crop, off by default)
  4. Preprocess it exactly like training: RGB, resize_with_pad to 224x224, /255
  5. Return the predicted species + confidence

Usage:
  python cnn_deploy.py predict path/to/fish.jpg [--top-k 3]
  python cnn_deploy.py serve [--port 8001]     # POST /predict + /detect (form field "file"), GET /health
"""

# -- IMPORTS ----------------------------------------------
import argparse
import io
import json
import os
import re
import sys
import tempfile

import numpy as np
import tensorflow as tf
from google.cloud import storage
from PIL import Image
from pillow_heif import register_heif_opener
from tensorflow import keras

register_heif_opener()  # lets PIL open iPhone HEIC photos

# -- CONFIG -----------------------------------------------
PROJECT_ID = os.environ.get("GCP_PROJECT", "ac215-poisson")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
MODEL_OUTPUT_PREFIX = os.environ.get("MODEL_OUTPUT_PREFIX", "models")  # same prefix cnn-training uploads to
MODEL_EXPERIMENT = os.environ.get("MODEL_EXPERIMENT", "latest")  # e.g. experiment_1792443476, or "latest"
MODEL_NAME = os.environ.get("MODEL_NAME", "MobileNetV2_finetuning")  # or MobileNetV2_head_only
MODEL_DIR = os.environ.get("MODEL_DIR", os.path.join(tempfile.gettempdir(), "poisson-model"))
PORT = int(os.environ.get("PORT", "8001"))

# Must match cnn-training (IMAGE_SIZE, NUM_CHANNELS, PREPROCESSING)
IMAGE_SIZE = 224
NUM_CHANNELS = 3

# Optional auto-crop: an ONNX fish detector from fish-detection (a local path, or
# a blob name in BUCKET like models/fish-detector/run_123/best.onnx). When empty
# (the default) nothing below runs and /predict behaves exactly as before.
DETECTOR_MODEL = os.environ.get("DETECTOR_MODEL", "")
DETECTOR_CONF = float(os.environ.get("DETECTOR_CONF", "0.30"))  # below this, classify the whole image
DETECTOR_MARGIN = float(os.environ.get("DETECTOR_MARGIN", "0.15"))  # grow the box; FishNet boxes are loose
DETECTOR_SIZE = 640  # must match the ONNX export imgsz


# -- MODEL ------------------------------------------------
def _find_latest_experiment(bucket):
    """
    Newest experiment_<timestamp> folder that contains <MODEL_NAME>.keras
    """
    pattern = re.compile(rf"^{re.escape(MODEL_OUTPUT_PREFIX)}/(experiment_(\d+))/{re.escape(MODEL_NAME)}\.keras$")
    found = []
    for blob in bucket.list_blobs(prefix=f"{MODEL_OUTPUT_PREFIX}/experiment_"):
        m = pattern.match(blob.name)
        if m:
            found.append((int(m.group(2)), m.group(1)))
    if not found:
        raise FileNotFoundError(
            f"No {MODEL_NAME}.keras under gs://{BUCKET}/{MODEL_OUTPUT_PREFIX}/experiment_*/. "
            "Has cnn-training uploaded a model yet? (Set MODEL_NAME=MobileNetV2_head_only for a head-only run.)"
        )
    return max(found)[1]


def download_model():
    """
    Download <MODEL_NAME>.keras and labels.json into MODEL_DIR; returns (model_path, labels_path, experiment)
    """
    bucket = storage.Client(project=PROJECT_ID).bucket(BUCKET)
    experiment = _find_latest_experiment(bucket) if MODEL_EXPERIMENT == "latest" else MODEL_EXPERIMENT

    local_dir = os.path.join(MODEL_DIR, experiment)
    os.makedirs(local_dir, exist_ok=True)
    paths = []
    for filename in [MODEL_NAME + ".keras", "labels.json"]:
        local_path = os.path.join(local_dir, filename)
        if not os.path.exists(local_path):  # cached from an earlier call
            blob_name = f"{MODEL_OUTPUT_PREFIX}/{experiment}/{filename}"
            print(f"Downloading gs://{BUCKET}/{blob_name}")
            bucket.blob(blob_name).download_to_filename(local_path)
        paths.append(local_path)
    return paths[0], paths[1], experiment


def load_labels(labels_path):
    """
    labels.json -> list of class names ordered by model output index
    """
    with open(labels_path) as f:
        labels = json.load(f)
    class_to_idx = labels.get("class_to_idx", labels)  # cnn-training saves the bare class_to_idx dict
    return [name for name, _ in sorted(class_to_idx.items(), key=lambda kv: kv[1])]


class Detector:
    """
    Single-class fish detector (the ONNX export from fish-detection). predict()
    crops to the most confident fish so the classifier sees the kind of close-up
    it was trained on. Only built when DETECTOR_MODEL is set.
    """

    def __init__(self):
        import onnxruntime  # only required when the detector is enabled

        path = DETECTOR_MODEL
        if not os.path.exists(path):  # not a local file: a blob name in BUCKET
            local = os.path.join(MODEL_DIR, "fish-detector", path.replace("/", "_"))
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
        i = int(scores.argmax())
        if scores[i] < DETECTOR_CONF:
            return None
        xc, yc, w, h = pred[:4, i]
        x1, y1 = (xc - w / 2 - pad_x) / scale, (yc - h / 2 - pad_y) / scale
        x2, y2 = (xc + w / 2 - pad_x) / scale, (yc + h / 2 - pad_y) / scale
        x1, x2 = (min(max(x, 0), width) for x in (x1, x2))
        y1, y2 = (min(max(y, 0), height) for y in (y1, y2))
        if x2 - x1 < 8 or y2 - y1 < 8:  # degenerate or off-frame box: treat as no fish
            return None
        return x1, y1, x2, y2, float(scores[i])


class Classifier:
    def __init__(self):
        model_path, labels_path, self.experiment = download_model()
        self.model = keras.models.load_model(model_path, compile=False)
        self.class_names = load_labels(labels_path)
        n_outputs = self.model.output_shape[-1]
        if n_outputs != len(self.class_names):
            raise ValueError(f"Model has {n_outputs} outputs but labels.json has {len(self.class_names)} classes")
        self.detector = Detector() if DETECTOR_MODEL else None
        print(f"Loaded {MODEL_NAME} from {self.experiment} ({len(self.class_names)} classes)")

    def crop_box(self, image):
        """
        Margin-expanded detector box on a decoded image: ([x1, y1, x2, y2], conf)
        in int original-image pixels — the exact crop predict() makes — or None
        when no fish clears DETECTOR_CONF.
        """
        box = self.detector.best_box(image.numpy())
        if not box:
            return None
        x1, y1, x2, y2, conf = box
        # Expand the box: FishNet's boxes are loose, so training crops have
        # context around the fish; a margin also forgives a slightly-off box
        dx, dy = (x2 - x1) * DETECTOR_MARGIN, (y2 - y1) * DETECTOR_MARGIN
        height, width = int(image.shape[0]), int(image.shape[1])
        x1, y1 = int(max(x1 - dx, 0)), int(max(y1 - dy, 0))
        x2, y2 = int(min(x2 + dx, width)), int(min(y2 + dy, height))
        return [x1, y1, x2, y2], conf

    def detect(self, image_bytes):
        """
        The detection step alone: the crop predict() would make, without
        classifying. Lets the frontend preview the crop and ask the user to
        confirm it before identifying.
        """
        image = _decode(image_bytes)
        result = {
            "enabled": self.detector is not None,
            "found": False,
            "width": int(image.shape[1]),
            "height": int(image.shape[0]),
        }
        if self.detector:
            found = self.crop_box(image)
            if found:
                result["found"] = True
                result["box"], result["confidence"] = found
        return result

    def predict(self, image_bytes, top_k=3, crop=True):
        image = _decode(image_bytes)
        detection = None
        if self.detector:
            detection = {"cropped": False}
            found = self.crop_box(image) if crop else None
            if found:
                (x1, y1, x2, y2), conf = found
                image = image[y1:y2, x1:x2]
                detection = {"cropped": True, "box": [x1, y1, x2, y2], "confidence": conf}
        probs = self.model.predict(_to_batch(image), verbose=0)[0]
        top = np.argsort(probs)[::-1][:top_k]
        result = {
            "species": self.class_names[top[0]],
            "confidence": float(probs[top[0]]),
            "top_k": [{"species": self.class_names[i], "confidence": float(probs[i])} for i in top],
            "model": f"{self.experiment}/{MODEL_NAME}",
        }
        if detection is not None:
            result["detection"] = detection
        return result


# -- PREPROCESSING ----------------------------------------
def _decode(image_bytes):
    """
    Raw bytes -> uint8 RGB tensor (H, W, 3)
    """
    try:
        # JPEG/PNG/GIF/BMP: same TF decoder family used in training
        return tf.io.decode_image(image_bytes, channels=NUM_CHANNELS, expand_animations=False)
    except tf.errors.InvalidArgumentError:
        # Anything else PIL can read (HEIC from iPhones, WebP, ...)
        try:
            image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        except Exception as e:
            raise ValueError(f"Could not decode image: {e}") from e
        return tf.convert_to_tensor(np.asarray(image), dtype=tf.uint8)


def _to_batch(image):
    """
    Same steps as cnn-training's load_image + normalize; returns a (1, 224, 224, 3) float batch
    in [0, 1]. The model's own first layer rescales that to MobileNetV2's [-1, 1], so nothing
    else is needed here.
    """
    image = tf.image.resize_with_pad(image, IMAGE_SIZE, IMAGE_SIZE)  # pad, don't distort
    image = image / 255
    return tf.expand_dims(image, 0)


def preprocess(image_bytes):
    return _to_batch(_decode(image_bytes))


# -- SERVER -----------------------------------------------
def create_app(classifier):
    from fastapi import FastAPI, File, HTTPException, UploadFile

    app = FastAPI(title="Poisson CNN")

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "model": f"{classifier.experiment}/{MODEL_NAME}",
            "detector": DETECTOR_MODEL or None,
        }

    @app.post("/predict")
    async def predict(file: UploadFile = File(...), top_k: int = 3, crop: bool = True):
        image = await file.read()
        if not image:
            raise HTTPException(status_code=400, detail="The uploaded file is empty")
        try:
            return classifier.predict(image, top_k=top_k, crop=crop)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.post("/detect")
    async def detect(file: UploadFile = File(...)):
        image = await file.read()
        if not image:
            raise HTTPException(status_code=400, detail="The uploaded file is empty")
        try:
            return classifier.detect(image)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    return app


# -- MAIN -------------------------------------------------
def parse_args():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="command", required=True)

    pred = sub.add_parser("predict", help="predict the species in one image file")
    pred.add_argument("image", help="path to the image")
    pred.add_argument("--top-k", type=int, default=3)

    srv = sub.add_parser("serve", help="run the HTTP prediction server")
    srv.add_argument("--host", default="0.0.0.0")
    srv.add_argument("--port", type=int, default=PORT)
    return p.parse_args()


def main():
    args = parse_args()
    classifier = Classifier()

    if args.command == "predict":
        with open(args.image, "rb") as f:
            image = f.read()
        try:
            print(json.dumps(classifier.predict(image, top_k=args.top_k), indent=2))
        except ValueError as e:
            sys.exit(str(e))
    else:
        import uvicorn

        uvicorn.run(create_app(classifier), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
