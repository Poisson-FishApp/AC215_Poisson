"""Where the BioCLIP 2 weights live: a pinned Hugging Face revision, copied once into the bucket.

The pipeline and the app read the weights from the bucket, so a new Hugging Face release changes
nothing until it is copied in on purpose (cli.py --upload-model with a new BIOCLIP_REVISION). Locally
they are kept in MODEL_DIR (models/bioclip-2/<revision>/, not in git). Nothing here imports torch, so
cli.py can move the weights without loading the model.

    gs://<GCS_BUCKET>/models/bioclip-2/<revision>/open_clip_config.json
                                                  open_clip_model.safetensors
"""

# -- IMPORTS ----------------------------------------------
import base64
import hashlib
import os

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
BIOCLIP_REPO = "imageomics/bioclip-2"
# The revision every result so far was computed with (the snapshot downloaded in October 2026)
BIOCLIP_REVISION = os.environ.get("BIOCLIP_REVISION", "2957b322090f9cb17ae72c71981c7218a28d81e0")
BIOCLIP_FILES = ["open_clip_config.json", "open_clip_model.safetensors"]
# What the model is called in feature caches and results
MODEL_ID = f"hf-hub:{BIOCLIP_REPO}@{BIOCLIP_REVISION}"
MODEL_DIR = os.environ.get("MODEL_DIR", os.path.join(HERE, "models", "bioclip-2", BIOCLIP_REVISION))
GCS_BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
GCS_PREFIX = f"models/bioclip-2/{BIOCLIP_REVISION}"


# -- HELPERS --------------------------------------------------
def have_model(model_dir=MODEL_DIR):
    return all(os.path.exists(os.path.join(model_dir, name)) for name in BIOCLIP_FILES)


def model_name(model_dir=MODEL_DIR):
    """The open_clip name of the local copy (stops with what to run if it isn't there)."""
    if not have_model(model_dir):
        raise SystemExit(
            f"No BioCLIP 2 weights in {model_dir}. Get them from the bucket with "
            f"`python cli.py --fetch-model` (or copy them there with --upload-model)."
        )
    return f"local-dir:{model_dir}"


def bucket():
    from google.cloud import storage

    return storage.Client(project=os.environ.get("GCP_PROJECT")).bucket(GCS_BUCKET)


def file_md5(path):
    md5 = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            md5.update(chunk)
    return base64.b64encode(md5.digest()).decode()  # the form GCS reports


def fetch_model(model_dir=MODEL_DIR):
    """Download the pinned weights from the bucket into model_dir (nothing if already there)."""
    if have_model(model_dir):
        print(f"BioCLIP 2 {BIOCLIP_REVISION[:7]} already in {model_dir}")
        return
    os.makedirs(model_dir, exist_ok=True)
    store = bucket()
    for name in BIOCLIP_FILES:
        blob = store.blob(f"{GCS_PREFIX}/{name}")
        if not blob.exists():
            raise SystemExit(f"No gs://{GCS_BUCKET}/{blob.name}: copy the weights there with --upload-model")
        print(f"Downloading gs://{GCS_BUCKET}/{blob.name}")
        tmp = os.path.join(model_dir, name + ".part")
        blob.download_to_filename(tmp, timeout=3600)
        os.replace(tmp, os.path.join(model_dir, name))


def upload_model(model_dir=MODEL_DIR):
    """Copy the pinned revision from Hugging Face into model_dir, then into the bucket. A file the
    bucket already has (same MD5) isn't sent again."""
    from huggingface_hub import hf_hub_download

    os.makedirs(model_dir, exist_ok=True)
    for name in BIOCLIP_FILES:
        if not os.path.exists(os.path.join(model_dir, name)):
            print(f"Getting {BIOCLIP_REPO}/{name} at {BIOCLIP_REVISION[:7]} from Hugging Face")
            hf_hub_download(BIOCLIP_REPO, name, revision=BIOCLIP_REVISION, local_dir=model_dir)
    store = bucket()
    for name in BIOCLIP_FILES:
        path = os.path.join(model_dir, name)
        blob = store.blob(f"{GCS_PREFIX}/{name}")
        if blob.exists():
            blob.reload()
            if blob.md5_hash == file_md5(path):
                print(f"gs://{GCS_BUCKET}/{blob.name} is already up to date")
                continue
        print(f"Uploading {path} -> gs://{GCS_BUCKET}/{blob.name}")
        blob.upload_from_filename(path, timeout=3600)
