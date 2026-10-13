import os
import argparse
import hashlib
import json
import random
import shutil
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from PIL import Image, ImageOps
from tqdm import tqdm

from datasets import DATASETS, normalize_label

# Setup
DATA_FOLDER = "data"
RAW_FOLDER = os.path.join(DATA_FOLDER, "raw")
PROCESSED_FOLDER = os.path.join(DATA_FOLDER, "processed")
GCS_BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME", "")
MAX_SIZE = 512          # longest side after resizing; final crop/resize happens in training
JPEG_QUALITY = 95
SPLITS = {"train": 0.70, "val": 0.15, "test": 0.15}
SEED = 42
NEAR_DUPLICATE_SIMILARITY = 0.995  # color-signature cosine; different fish score ~0.8-0.95


def output_dir(dataset, source):
    return os.path.join(PROCESSED_FOLDER, dataset, source)


def raw_path_file(dataset):
    return os.path.join(RAW_FOLDER, f"{dataset}.json")


def download(dataset):
    """Download the raw dataset from Kaggle (cached; re-running is a no-op)."""
    # kagglehub reads this at import time
    os.environ["KAGGLEHUB_CACHE"] = os.path.abspath(RAW_FOLDER)
    import kagglehub

    os.makedirs(RAW_FOLDER, exist_ok=True)
    handle = DATASETS[dataset]["kaggle_handle"]
    print(f"Downloading {handle}...")
    path = kagglehub.dataset_download(handle)

    with open(raw_path_file(dataset), "w") as f:
        json.dump({"handle": handle, "path": path}, f, indent=2)
    print("Raw data at:", path)


def assign_splits(df):
    """Split by group within each label so near-duplicates stay together."""
    rng = random.Random(SEED)
    group_split = {}
    for _, label_df in df.groupby("label"):
        groups = sorted(label_df["group_id"].unique())
        rng.shuffle(groups)
        n = len(groups)
        n_val = max(1, round(n * SPLITS["val"])) if n >= 3 else 0
        n_test = max(1, round(n * SPLITS["test"])) if n >= 3 else 0
        for i, g in enumerate(groups):
            if i < n_test:
                group_split[g] = "test"
            elif i < n_test + n_val:
                group_split[g] = "val"
            else:
                group_split[g] = "train"
    return df["group_id"].map(group_split)


def inspect_image(path):
    """Return image metadata, or an error string if the file is unreadable."""
    try:
        with open(path, "rb") as f:
            md5 = hashlib.md5(f.read()).hexdigest()
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            fmt = im.format
            im = ImageOps.exif_transpose(im)
            return {"width": im.width, "height": im.height, "format": fmt, "md5": md5, "error": None}
    except Exception as e:
        return {"width": None, "height": None, "format": None, "md5": None, "error": f"{type(e).__name__}: {e}"}


def color_signature(args):
    """Flip- and rotation-invariant color histogram of the fish pixels."""
    image_path, mask_path = args
    im = np.asarray(Image.open(image_path).convert("RGB").resize((160, 120)))
    if mask_path:
        keep = np.asarray(Image.open(mask_path).convert("L").resize((160, 120))) > 127
    else:
        keep = im.max(axis=2) > 16   # ignore black rotation padding
    px = im[keep] // 32
    h = np.bincount(px[:, 0] * 64 + px[:, 1] * 8 + px[:, 2], minlength=512).astype(float)
    return np.sqrt(h / max(h.sum(), 1))


def nearest_neighbours(df, signatures):
    """Most similar other image within the same label, and its similarity."""
    nn = np.zeros(len(df), dtype=int)
    sim = np.zeros(len(df))
    for _, idx in df.groupby("label").indices.items():
        S = signatures[idx] @ signatures[idx].T
        np.fill_diagonal(S, -1)
        best = S.argmax(axis=1)
        nn[idx] = idx[best]
        sim[idx] = S[np.arange(len(idx)), best]
    return nn, sim


def near_duplicate_pairs(df, signatures):
    """All same-label image pairs from different groups that look like the same photo."""
    pairs = []
    for _, idx in df.groupby("label").indices.items():
        S = np.triu(signatures[idx] @ signatures[idx].T, k=1)
        for i, j in zip(*np.nonzero(S >= NEAR_DUPLICATE_SIMILARITY)):
            a, b = idx[i], idx[j]
            if df["group_id"].iat[a] != df["group_id"].iat[b]:
                pairs.append((a, b))
    return pairs


def compute_signatures(jobs, desc):
    with ProcessPoolExecutor() as ex:
        return np.array(list(tqdm(ex.map(color_signature, jobs, chunksize=64), total=len(jobs), desc=desc)))


def merge_near_duplicate_groups(df):
    """
    Merge groups that contain the same underlying photo. The source dataset
    ships some photos twice (e.g. two gilt-head bream blocks are augmentations
    of one image), which exact-hash dedup can't catch.
    """
    jobs = [(r.source_path, r.source_mask_path if isinstance(r.source_mask_path, str) else None)
            for r in df.itertuples()]
    H = compute_signatures(jobs, "Fingerprinting")

    groups = df["group_id"].values
    sizes = df["group_id"].value_counts()
    links = pd.Series(
        [tuple(sorted((groups[a], groups[b]))) for a, b in near_duplicate_pairs(df, H)],
        dtype=object,
    ).value_counts()

    parent = {}
    def find(g):
        while parent.get(g, g) != g:
            g = parent[g]
        return g
    merged = []
    for (a, b), n in links.items():
        # Require several matches so one coincidental lookalike doesn't merge groups
        if n >= min(3, sizes[a], sizes[b]) and find(a) != find(b):
            parent[find(b)] = find(a)
            merged.append([a, b])

    df["group_id"] = df["group_id"].map(find)
    return merged


def manifest(dataset, source):
    """Inventory raw files, validate them, and assign labels, groups and splits."""
    with open(raw_path_file(dataset)) as f:
        raw_root = json.load(f)["path"]

    records = DATASETS[dataset]["discover"](raw_root, source)
    df = pd.DataFrame(records).rename(columns={"mask_path": "source_mask_path"})
    df["label"] = df["raw_label"].map(normalize_label)
    print(f"Found {len(df)} images across {df['label'].nunique()} labels")

    with ProcessPoolExecutor() as ex:
        meta = list(tqdm(ex.map(inspect_image, df["source_path"], chunksize=64), total=len(df), desc="Validating"))
    df = pd.concat([df, pd.DataFrame(meta)], axis=1)

    bad = df[df["error"].notna()]
    dupes = df[df["md5"].notna() & df.duplicated("md5", keep="first")]
    df = df[df["error"].isna()]
    df = df.drop_duplicates("md5", keep="first").drop(columns=["error"]).reset_index(drop=True)

    merged_groups = merge_near_duplicate_groups(df)
    print(f"Merged {len(merged_groups)} near-duplicate group pairs: {merged_groups}")

    labels = sorted(df["label"].unique())
    df["label_id"] = df["label"].map({l: i for i, l in enumerate(labels)})
    df["split"] = assign_splits(df)

    stem = df["source_path"].map(lambda p: os.path.splitext(os.path.basename(p))[0])
    df["image_path"] = "images/" + df["split"] + "/" + df["label"] + "/" + stem + ".jpg"
    df["mask_path"] = np.where(
        df["source_mask_path"].notna(),
        "masks/" + df["split"] + "/" + df["label"] + "/" + stem + ".png",
        None,
    )

    out = output_dir(dataset, source)
    os.makedirs(out, exist_ok=True)
    columns = ["image_path", "mask_path", "label", "label_id", "split", "group_id",
               "width", "height", "format", "md5", "source_path", "source_mask_path"]
    df[columns].to_csv(os.path.join(out, "manifest.csv"), index=False)
    with open(os.path.join(out, "labels.json"), "w") as f:
        json.dump({"labels": labels, "raw_labels": sorted(df["raw_label"].unique())}, f, indent=2)

    report = {
        "dataset": dataset,
        "source": source,
        "images": int(len(df)),
        "unreadable": bad[["source_path", "error"]].to_dict("records"),
        "exact_duplicates_dropped": dupes["source_path"].tolist(),
        "near_duplicate_groups_merged": merged_groups,
        "split_fractions": SPLITS,
        "seed": SEED,
        "counts": df.pivot_table(index="label", columns="split", values="image_path", aggfunc="count", fill_value=0).to_dict("index"),
        "groups": df.pivot_table(index="label", columns="split", values="group_id", aggfunc="nunique", fill_value=0).to_dict("index"),
    }
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=2)

    print(f"Dropped {len(bad)} unreadable and {len(dupes)} duplicate files")
    print(pd.DataFrame(report["counts"]).T.assign(groups=lambda d: [sum(report["groups"][l].values()) for l in d.index]))
    print("Manifest written to", os.path.join(out, "manifest.csv"))


def _resize(im, resample):
    scale = MAX_SIZE / max(im.size)
    if scale < 1:
        im = im.resize((round(im.width * scale), round(im.height * scale)), resample)
    return im


def process_one(args):
    src, src_mask, dst, dst_mask = args
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im = _resize(im, Image.Resampling.LANCZOS)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        im.save(dst, "JPEG", quality=JPEG_QUALITY)
    if dst_mask:
        with Image.open(src_mask) as m:
            m = _resize(m.convert("L"), Image.Resampling.NEAREST)
            m = m.point(lambda v: 255 if v > 127 else 0)
            os.makedirs(os.path.dirname(dst_mask), exist_ok=True)
            m.save(dst_mask, "PNG")


def process(dataset, source):
    """Resize, convert to RGB JPEG, and write images/<split>/<label>/ (ImageFolder layout)."""
    out = output_dir(dataset, source)
    df = pd.read_csv(os.path.join(out, "manifest.csv"))
    # Start clean so images from a previous split don't linger in the wrong folder
    for sub in ("images", "masks"):
        shutil.rmtree(os.path.join(out, sub), ignore_errors=True)
    jobs = [
        (r.source_path,
         r.source_mask_path if isinstance(r.mask_path, str) else None,
         os.path.join(out, r.image_path),
         os.path.join(out, r.mask_path) if isinstance(r.mask_path, str) else None)
        for r in df.itertuples()
    ]
    with ProcessPoolExecutor() as ex:
        list(tqdm(ex.map(process_one, jobs, chunksize=32), total=len(jobs), desc="Processing"))
    print(f"Wrote {len(jobs)} images to {out}/images")


def audit(dataset, source):
    """Leakage check on the processed images."""
    out = output_dir(dataset, source)
    df = pd.read_csv(os.path.join(out, "manifest.csv"))
    jobs = [(os.path.join(out, r.image_path), os.path.join(out, r.mask_path) if isinstance(r.mask_path, str) else None)
            for r in df.itertuples()]
    H = compute_signatures(jobs, "Auditing")

    # Near-identical images in different splits = leakage
    df["cross_split_near_duplicates"] = 0
    for a, b in near_duplicate_pairs(df, H):
        if df["split"].iat[a] != df["split"].iat[b]:
            df.loc[[a, b], "cross_split_near_duplicates"] += 1
    columns = ["cross_split_near_duplicates"]

    # Only meaningful when groups hold several augmentations: each image's closest
    # match should be another augmentation of the same photo
    if df.groupby("group_id").size().median() > 1:
        nn, _ = nearest_neighbours(df, H)
        df["nn_in_other_group"] = df["group_id"].values != df["group_id"].values[nn]
        columns.append("nn_in_other_group")

    summary = df.groupby("label").agg(
        cross_split_near_duplicates=("cross_split_near_duplicates", lambda c: int((c > 0).sum())),
        **({"nn_in_other_group": ("nn_in_other_group", "mean")} if "nn_in_other_group" in columns else {}),
    ).round(4)
    print(summary)
    print("\ncross_split_near_duplicates: images with a near-identical image in another split (should be 0)")
    if "nn_in_other_group" in columns:
        print("nn_in_other_group: share of images whose closest match is outside their group (should be ~0)")
    with open(os.path.join(out, "audit.json"), "w") as f:
        json.dump(summary.to_dict("index"), f, indent=2)


def upload(dataset, source):
    """Upload processed data to gs://$GCS_BUCKET_NAME/<dataset>/<source>/."""
    if not GCS_BUCKET_NAME:
        print("GCS_BUCKET_NAME not set, skipping upload")
        return
    from google.cloud import storage
    from google.cloud.storage import transfer_manager

    out = output_dir(dataset, source)
    files = [os.path.relpath(os.path.join(d, f), out) for d, _, fs in os.walk(out) for f in fs]
    bucket = storage.Client().bucket(GCS_BUCKET_NAME)
    prefix = f"{dataset}/{source}/"
    print(f"Uploading {len(files)} files to gs://{GCS_BUCKET_NAME}/{prefix}")
    results = transfer_manager.upload_many_from_filenames(
        bucket, files, source_directory=out, blob_name_prefix=prefix, max_workers=16
    )
    errors = [(f, r) for f, r in zip(files, results) if isinstance(r, Exception)]
    for f, r in errors[:10]:
        print(f"Failed: {f}: {r}")
    print(f"Uploaded {len(files) - len(errors)}/{len(files)} files")


def pipeline(dataset, source):
    print("Starting image preprocessing pipeline...")
    download(dataset)
    manifest(dataset, source)
    process(dataset, source)
    audit(dataset, source)
    upload(dataset, source)
    print("Image preprocessing pipeline completed.")


def main(args=None):
    print("CLI Arguments:", args)

    if args.pipeline:
        pipeline(args.dataset, args.source)
        return

    if args.download:
        download(args.dataset)

    if args.manifest:
        manifest(args.dataset, args.source)

    if args.process:
        process(args.dataset, args.source)

    if args.audit:
        audit(args.dataset, args.source)

    if args.upload:
        upload(args.dataset, args.source)


if __name__ == "__main__":
    # Generate the inputs arguments parser
    # if you type into the terminal '--help', it will provide the description
    parser = argparse.ArgumentParser(description="CLI")

    parser.add_argument(
        "--dataset",
        default="large-scale-fish",
        choices=sorted(DATASETS),
        help="Dataset to process",
    )
    parser.add_argument(
        "--source",
        default="augmented",
        choices=["augmented", "original"],
        help="augmented: 1000/class pre-augmented PNGs with masks; original: un-augmented full-res photos",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download raw data from Kaggle",
    )
    parser.add_argument(
        "--manifest",
        action="store_true",
        help="Validate images and build manifest with labels, groups, and splits",
    )
    parser.add_argument(
        "--process",
        action="store_true",
        help="Resize and write images/masks into split folders",
    )
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Check for near-duplicate leakage across groups/splits",
    )
    parser.add_argument(
        "--upload",
        action="store_true",
        help="Upload processed data to GCS",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="Run the entire pipeline: download, manifest, process, audit, and upload",
    )
    args = parser.parse_args()

    main(args)
