"""Shared helpers for the Vertex AI pipeline components (vertex_pipeline.py):
fast folder transfer to and from GCS, and fetching FishNet frames straight from
the public dataset zip (it supports HTTP range requests, so only the selected
frames are downloaded — the same trick image-preprocessing uses).
"""

import hashlib
import io
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor

FISHNET_IMAGES_URL = "https://fishnet-data.s3-us-west-1.amazonaws.com/foid_images_v100.zip"
FISHNET_LABELS_URL = "https://fishnet-data.s3-us-west-1.amazonaws.com/foid_labels_v100.zip"
FETCH_RETRIES = 3


def split_uri(uri):
    if not uri.startswith("gs://"):
        raise ValueError(f"not a GCS uri: {uri}")
    bucket, _, prefix = uri[len("gs://") :].partition("/")
    return bucket, prefix.rstrip("/")


def _check(results, names):
    failed = [n for n, r in zip(names, results) if isinstance(r, Exception)]
    if failed:
        raise RuntimeError(f"{len(failed)} transfers failed, first: {failed[0]}")


def download_prefix(uri, local_dir, limit=0, suffix="", workers=16):
    """Download gs://bucket/prefix/** into local_dir, keeping relative paths.
    limit > 0 caps to the first N blobs (sorted by name, so it's deterministic
    and Vertex's step caching works). Returns the number of files."""
    from google.cloud import storage
    from google.cloud.storage import transfer_manager

    bucket_name, prefix = split_uri(uri)
    bucket = storage.Client().bucket(bucket_name)
    names = sorted(
        b.name for b in bucket.list_blobs(prefix=prefix + "/") if not b.name.endswith("/") and b.name.endswith(suffix)
    )
    if limit:
        names = names[:limit]
    relative = [n[len(prefix) + 1 :] for n in names]
    results = transfer_manager.download_many_to_path(
        bucket,
        relative,
        destination_directory=local_dir,
        blob_name_prefix=prefix + "/",
        max_workers=workers,
        worker_type=transfer_manager.THREAD,
        raise_exception=False,
    )
    _check(results, relative)
    return len(names)


def upload_dir(local_dir, uri, workers=16):
    """Upload every file under local_dir (following symlinks) to uri, keeping
    relative paths."""
    from google.cloud import storage
    from google.cloud.storage import transfer_manager

    bucket_name, prefix = split_uri(uri)
    bucket = storage.Client().bucket(bucket_name)
    names = []
    for root, _, files in os.walk(local_dir, followlinks=True):
        for f in files:
            names.append(os.path.relpath(os.path.join(root, f), local_dir))
    results = transfer_manager.upload_many_from_filenames(
        bucket,
        names,
        source_directory=local_dir,
        blob_name_prefix=prefix + "/",
        max_workers=workers,
        worker_type=transfer_manager.THREAD,
        raise_exception=False,
    )
    _check(results, names)
    return len(names)


def _fetch_members(url, members, out_dir):
    """Fetch zip members (flattened to their basename) with per-worker connections."""
    from remotezip import RemoteZip

    def fetch(chunk):
        for attempt in range(FETCH_RETRIES):
            try:
                with RemoteZip(url) as z:
                    for m in chunk:
                        with z.open(m) as src, open(os.path.join(out_dir, os.path.basename(m.filename)), "wb") as dst:
                            dst.write(src.read())
                return
            except Exception:
                if attempt == FETCH_RETRIES - 1:
                    raise

    chunks = [members[i::16] for i in range(16) if members[i::16]]
    with ThreadPoolExecutor(len(chunks)) as ex:
        for _ in ex.map(fetch, chunks):
            pass


def fetch_fishnet(raw_dir, frame_limit=0):
    """Download the FishNet labels CSV and (a capped subset of) the frames it
    labels into raw_dir, the layout prepare_data.py expects. The cap keeps whole
    camera sequences (chosen by a stable hash), so prepare_data's
    sequence-based train/val split still holds. Returns the frame count."""
    import pandas as pd
    import requests
    from remotezip import RemoteZip

    os.makedirs(os.path.join(raw_dir, "images"), exist_ok=True)
    labels_csv = os.path.join(raw_dir, "foid_labels_v100.csv")
    if not os.path.exists(labels_csv):
        r = requests.get(FISHNET_LABELS_URL, timeout=300)
        r.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            name = next(n for n in z.namelist() if n.endswith(".csv"))
            with open(labels_csv, "wb") as f:
                f.write(z.read(name))

    df = pd.read_csv(labels_csv)
    frames = df.groupby("img_id")["seq_id"].first()
    if frame_limit:
        wanted = set()
        order = sorted(
            frames.groupby(frames).groups.items(), key=lambda kv: hashlib.md5(str(kv[0]).encode()).hexdigest()
        )
        for _, img_ids in order:
            wanted.update(img_ids)
            if len(wanted) >= frame_limit:
                break
    else:
        wanted = set(frames.index)

    files = {f"{img_id}.jpg" for img_id in wanted}
    missing = {f for f in files if not os.path.exists(os.path.join(raw_dir, "images", f))}
    if missing:
        with RemoteZip(FISHNET_IMAGES_URL) as z:
            members = [m for m in z.infolist() if os.path.basename(m.filename) in missing]
        print(f"Fetching {len(members)} FishNet frames from the public zip...")
        _fetch_members(FISHNET_IMAGES_URL, members, os.path.join(raw_dir, "images"))
    return len(files)
