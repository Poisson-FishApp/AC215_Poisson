"""A release of the zero-shot classifier: everything zero-shot-deploy needs to answer a photo, without
the pipeline. cli.py --publish builds one in releases/ and uploads it to

    gs://<GCS_BUCKET>/models/zero-shot/release_<timestamp>/
        classes.csv        the classes: rag_keys, home and nearby states, ...
        text_features.pt   BioCLIP 2's embedding of each class's description, in classes.csv order,
                           so the server never encodes text
        release.json       the BioCLIP revision (the server loads those weights), prompt, tier weights,
                           confidence cutoff, git commit, data versions and test scores
        jurisdictions.geojson  the states and federal regions (jurisdictions.py), for location-service,
                           so the angler's jurisdiction matches the pools the classes came from

A release is only built from committed files (classes.csv, regions.py and the .dvc files), so its
git commit says exactly how it was made.
"""

# -- IMPORTS ----------------------------------------------
import json
import os
import re
import shutil
import subprocess
import time

import model_store
import torch
from bioclip2 import CLASS_TABLE, CLASSES, CLASSES_CSV, PROMPT, embed_classes
from regions import TIERS, WEIGHTS

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
RELEASES_DIR = os.path.join(HERE, "releases")
GCS_PREFIX = "models/zero-shot"
# Below this the app answers "cannot confirm": at 70%, 95.8% of the answers given on the iNaturalist
# test photos were right (44.6% of photos answered), with no location prior
CONFIDENCE_THRESHOLD = 0.7
COMMITTED = ["classes.csv", "regions.py", "geo.dvc", "fishbase.dvc", "gbif.dvc"]
RESULTS_DIR = os.path.join(HERE, "results", "combined_latest_test_inaturalist_all_classes")
JURISDICTIONS = os.path.join(HERE, "geo", "jurisdictions.geojson")


# -- HELPERS --------------------------------------------------
def git(*args):
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()


def data_versions():
    """Each DVC-tracked folder's hash (from its .dvc file), and the newest zero_shot_data tag."""
    versions = {}
    for name in ("geo", "fishbase", "gbif"):
        with open(os.path.join(HERE, f"{name}.dvc"), encoding="utf-8") as f:
            versions[name] = re.search(r"md5: (\S+)", f.read()).group(1)
    try:
        versions["tag"] = git("describe", "--tags", "--abbrev=0", "--match", "zero_shot_data_v*")
    except subprocess.CalledProcessError:
        versions["tag"] = None
    return versions


def scores():
    """evaluate.py's scores, if they were computed with these classes and this model."""
    path = os.path.join(RESULTS_DIR, "summary.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        summary = json.load(f)
    if summary.get("model") != model_store.MODEL_ID or summary.get("classes") != len(CLASSES):
        print("Not including test scores: results/ is from other classes or another model (rerun --evaluate)")
        return None
    return {
        key: summary[key]
        for key in (
            "data_dir",
            "source",
            "images",
            "accuracy",
            "top_3_accuracy",
            "macro_accuracy",
            "thresholds",
            "located",
        )
        if key in summary
    }


def build():
    """Write a release into releases/release_<timestamp>/ and return its folder."""
    dirty = git("status", "--porcelain", "--", *COMMITTED)
    if dirty:
        raise SystemExit(f"Commit these first, so the release's git commit says how it was made:\n{dirty}")
    name = f"release_{int(time.time())}"
    out = os.path.join(RELEASES_DIR, name)
    if not os.path.exists(JURISDICTIONS):
        raise SystemExit(f"No {JURISDICTIONS}: run `python cli.py --jurisdictions` first")
    os.makedirs(out)
    shutil.copy(CLASSES_CSV, os.path.join(out, "classes.csv"))
    shutil.copy(JURISDICTIONS, os.path.join(out, "jurisdictions.geojson"))
    features = embed_classes().float().cpu()
    torch.save(features, os.path.join(out, "text_features.pt"))
    info = {
        "release": name,
        "created": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "bioclip": {
            "repo": model_store.BIOCLIP_REPO,
            "revision": model_store.BIOCLIP_REVISION,
            "gcs_prefix": model_store.GCS_PREFIX,
        },
        "prompt": PROMPT,
        "classes": len(CLASSES),
        "text_features": list(features.shape),
        "tiers": TIERS,
        "weights": WEIGHTS,
        "confidence_threshold": CONFIDENCE_THRESHOLD,
        "git_commit": git("rev-parse", "HEAD"),
        "data": data_versions(),
        "scores": scores(),
    }
    assert list(CLASSES) == list(CLASS_TABLE.index)
    with open(os.path.join(out, "release.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    print(
        f"Built {out}: {info['classes']} classes, features {info['text_features']}, "
        f"commit {info['git_commit'][:7]}, data {info['data']['tag']}"
    )
    return out


def upload(out):
    """Upload a built release; release.json goes last, so a release only counts once it's complete.
    Returns the release's folder, gs://<bucket>/models/zero-shot/<release>/."""
    store = model_store.bucket()
    name = os.path.basename(out)
    for filename in ("classes.csv", "text_features.pt", "jurisdictions.geojson", "release.json"):
        blob_name = f"{GCS_PREFIX}/{name}/{filename}"
        print(f"Uploading {filename} -> gs://{model_store.GCS_BUCKET}/{blob_name}")
        store.blob(blob_name).upload_from_filename(os.path.join(out, filename), timeout=600)
    print(
        f"Published {name}. To version it in the Vertex AI Model Registry (src/deployment, in its container):\n"
        f"  ./scripts/models.sh register zero-shot gs://{model_store.GCS_BUCKET}/{GCS_PREFIX}/{name}/ [--promote]\n"
        f"Locally, zero-shot-deploy serves it as MODEL_RELEASE={name}, or as 'latest'."
    )
    return f"gs://{model_store.GCS_BUCKET}/{GCS_PREFIX}/{name}/"


def publish():
    return upload(build())
