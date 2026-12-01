#!/usr/bin/env python
"""
Serve the zero-shot fish classifier (BioCLIP 2) built by src/zero-shot.

  1. Pull a release from gs://<BUCKET>/<RELEASE_PREFIX>/<release>/ (classes.csv, text_features.pt,
     release.json), and the BioCLIP 2 weights it names from gs://<BUCKET>/models/bioclip-2/<revision>/
  2. Take an input image (CLI path or HTTP upload) and, optionally, the angler's state
  3. Preprocess it with BioCLIP 2's own transform and compare it with every class
  4. Weigh each class by how likely it is in the state (home / nearby / elsewhere) and return the
     predicted species, its confidence, whether it's confident enough to name, and its RAG keys

Usage:
  python zero_shot_deploy.py predict path/to/fish.jpg [--top-k 3] [--state Florida]
  python zero_shot_deploy.py serve [--port 8002]     # POST /predict (form field "file"), GET /health
"""

# -- IMPORTS ----------------------------------------------
import argparse
import csv
import io
import json
import math
import os
import re
import sys
import tempfile

import open_clip
import torch
from google.cloud import storage
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()  # lets PIL open iPhone HEIC photos

# -- CONFIG -----------------------------------------------
PROJECT_ID = os.environ.get("GCP_PROJECT", "ac215-poisson")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
RELEASE_PREFIX = os.environ.get("RELEASE_PREFIX", "models/zero-shot")  # where zero-shot's cli.py --publish uploads
MODEL_RELEASE = os.environ.get("MODEL_RELEASE", "latest")  # e.g. release_1794000000, or "latest"
MODEL_DIR = os.environ.get("MODEL_DIR", os.path.join(tempfile.gettempdir(), "poisson-zero-shot"))
PORT = int(os.environ.get("PORT", "8002"))
# Below this confidence the app answers "cannot confirm"; default: the release's (0.7)
CONFIDENCE_THRESHOLD = os.environ.get("CONFIDENCE_THRESHOLD")
# An NVIDIA GPU (the GCP VM), the Mac's GPU (outside Docker), or the CPU
DEVICE = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"

RELEASE_FILES = ["classes.csv", "text_features.pt", "release.json"]
BIOCLIP_FILES = ["open_clip_config.json", "open_clip_model.safetensors"]


# -- MODEL ------------------------------------------------
_bucket = None


def get_bucket():
    """
    The bucket, connected on first use (a pinned release that's already cached needs no connection)
    """
    global _bucket
    if _bucket is None:
        _bucket = storage.Client(project=PROJECT_ID).bucket(BUCKET)
    return _bucket


def _find_latest_release():
    """
    Newest release_<timestamp> folder that has release.json (uploaded last, so the release is complete)
    """
    pattern = re.compile(rf"^{re.escape(RELEASE_PREFIX)}/(release_(\d+))/release\.json$")
    found = []
    for blob in get_bucket().list_blobs(prefix=f"{RELEASE_PREFIX}/release_"):
        m = pattern.match(blob.name)
        if m:
            found.append((int(m.group(2)), m.group(1)))
    if not found:
        raise FileNotFoundError(
            f"No release under gs://{BUCKET}/{RELEASE_PREFIX}/release_*/. "
            "Has zero-shot's `cli.py --publish` uploaded one yet?"
        )
    return max(found)[1]


def _download(prefix, filenames, local_dir):
    """
    Download gs://<BUCKET>/<prefix>/<filename> into local_dir, skipping files already there
    """
    os.makedirs(local_dir, exist_ok=True)
    for filename in filenames:
        local_path = os.path.join(local_dir, filename)
        if not os.path.exists(local_path):  # cached from an earlier start
            blob_name = f"{prefix}/{filename}"
            print(f"Downloading gs://{BUCKET}/{blob_name}")
            tmp = local_path + ".part"
            get_bucket().blob(blob_name).download_to_filename(tmp, timeout=3600)
            os.replace(tmp, local_path)
    return local_dir


def download_model():
    """
    Download the release and the BioCLIP 2 weights it was built with; returns (release_dir, weights_dir, info)
    """
    release = _find_latest_release() if MODEL_RELEASE == "latest" else MODEL_RELEASE
    release_dir = _download(f"{RELEASE_PREFIX}/{release}", RELEASE_FILES, os.path.join(MODEL_DIR, "releases", release))
    with open(os.path.join(release_dir, "release.json")) as f:
        info = json.load(f)
    bioclip = info["bioclip"]
    weights_dir = _download(
        bioclip["gcs_prefix"], BIOCLIP_FILES, os.path.join(MODEL_DIR, "bioclip-2", bioclip["revision"])
    )
    return release_dir, weights_dir, info


def split(value):
    return [part for part in value.split("|") if part]


class Classifier:
    def __init__(self):
        release_dir, weights_dir, self.info = download_model()
        self.release = self.info["release"]
        self.model_name = f"{self.release}/bioclip-2@{self.info['bioclip']['revision'][:7]}"
        model, _, self.preprocess = open_clip.create_model_and_transforms(f"local-dir:{weights_dir}")
        self.model = model.to(DEVICE).eval()
        with open(os.path.join(release_dir, "classes.csv"), newline="", encoding="utf-8") as f:
            self.classes = list(csv.DictReader(f))
        self.text_features = torch.load(os.path.join(release_dir, "text_features.pt"), weights_only=True).to(DEVICE)
        if self.text_features.shape[0] != len(self.classes):
            raise ValueError(
                f"text_features.pt has {self.text_features.shape[0]} rows but classes.csv has "
                f"{len(self.classes)} classes"
            )
        self.threshold = float(CONFIDENCE_THRESHOLD or self.info["confidence_threshold"])
        self.weights = self.info["weights"]
        self.states = sorted({state for c in self.classes for state in split(c["home_states"])})
        self._log_weights = {}
        print(f"Loaded {self.model_name} ({len(self.classes)} classes, {len(self.states)} states) on {DEVICE}")

    def tiers(self, state):
        """
        Each class's tier for an angler in state (as in zero-shot's regions.py)
        """
        if state not in self.states:
            raise ValueError(f"Unknown state {state!r}: use the full name, e.g. 'New York' or 'District of Columbia'")
        return [
            "home"
            if state in split(c["home_states"])
            else "nearby"
            if state in split(c["nearby_states"])
            else "elsewhere"
            for c in self.classes
        ]

    def log_weights(self, state):
        if state not in self._log_weights:
            weights = [math.log(self.weights[tier]) for tier in self.tiers(state)]
            self._log_weights[state] = torch.tensor(weights, device=DEVICE)
        return self._log_weights[state]

    @torch.no_grad()
    def predict(self, image_bytes, top_k=3, state=None):
        tiers = self.tiers(state) if state else None
        image = self.preprocess(decode(image_bytes)).unsqueeze(0).to(DEVICE)
        features = self.model.encode_image(image)
        features = features / features.norm(dim=-1, keepdim=True)
        logits = (self.model.logit_scale.exp() * features @ self.text_features.T)[0]
        if state:
            # = multiplying each class's probability by its tier's weight, then renormalising
            logits = logits + self.log_weights(state)
        probs = logits.softmax(dim=-1).cpu()
        top = probs.topk(min(top_k, len(self.classes)))

        def answer(i):
            c = self.classes[i]
            return {
                "species": c["class_key"],
                "common_name": c["common_name"],
                "scientific_name": c["scientific_name"],
                "confidence": float(probs[i]),
                "tier": tiers[i] if tiers else None,
            }

        best = int(top.indices[0])
        return {
            **answer(best),
            # Confident enough to name a species; below the threshold the app answers "cannot confirm"
            "confirmed": self.classes[best]["class_key"] != "non_fish" and float(probs[best]) >= self.threshold,
            "rag_keys": split(self.classes[best]["rag_keys"]),
            "state": state,
            "top_k": [answer(int(i)) for i in top.indices],
            "model": self.model_name,
        }


# -- PREPROCESSING ----------------------------------------
def decode(image_bytes):
    """
    Raw bytes -> RGB PIL image, upright (phone photos are often stored sideways with an EXIF
    rotation; image-preprocessing applies it too). BioCLIP's own transform then resizes and normalises.
    """
    try:
        image = Image.open(io.BytesIO(image_bytes))
        return ImageOps.exif_transpose(image).convert("RGB")
    except Exception as e:
        raise ValueError(f"Could not decode image: {e}") from e


# -- SERVER -----------------------------------------------
def create_app(classifier):
    from fastapi import FastAPI, File, HTTPException, UploadFile

    app = FastAPI(title="Poisson zero-shot")

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "model": classifier.model_name,
            "classes": len(classifier.classes),
            "device": DEVICE,
            "confidence_threshold": classifier.threshold,
        }

    @app.post("/predict")
    async def predict(file: UploadFile = File(...), top_k: int = 3, state: str | None = None):
        image = await file.read()
        if not image:
            raise HTTPException(status_code=400, detail="The uploaded file is empty")
        try:
            return classifier.predict(image, top_k=top_k, state=state)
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
    pred.add_argument("--state", help='the angler\'s state, by full name ("New York")')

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
            print(json.dumps(classifier.predict(image, top_k=args.top_k, state=args.state), indent=2))
        except ValueError as e:
            sys.exit(str(e))
    else:
        import uvicorn

        uvicorn.run(create_app(classifier), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
