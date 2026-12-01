import argparse
import base64
import hashlib
import json
import os
import random
import shutil
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

import numpy as np
import pandas as pd
from datasets import DATASETS
from PIL import Image, ImageOps
from tqdm import tqdm

# Setup
DATA_FOLDER = "data"
RAW_FOLDER = os.path.join(DATA_FOLDER, "raw")
PROCESSED_FOLDER = os.path.join(DATA_FOLDER, "processed")
COMBINED_FOLDER = os.path.join(PROCESSED_FOLDER, "combined")
GCS_BUCKET_NAME = os.environ.get("GCS_BUCKET_NAME", "")
MAX_SIZE = 512  # longest side after resizing; final crop/resize happens in training
CROP_PADDING = 0.10  # padding around each box, as a fraction of box width/height
JPEG_QUALITY = 95
SPLITS = {"train": 0.70, "val": 0.15, "test": 0.15}
SEED = 42
NEAR_DUPLICATE_SIMILARITY = 0.995  # color-signature cosine; different fish score ~0.8-0.95

# What goes into the combined training set, and the smallest class worth keeping
COMBINE_SOURCES = {"large-scale-fish": "augmented", "fishnet": "v100", "inaturalist": "beta"}
MIN_TRAIN_PER_CLASS = 100
MIN_EVAL_GROUPS = 5  # warn when a class's val/test comes from fewer photos/catch events


def output_dir(dataset, source):
    return os.path.join(PROCESSED_FOLDER, dataset, source)


def raw_path_file(dataset):
    return os.path.join(RAW_FOLDER, f"{dataset}.json")


def download(dataset):
    """Download the raw dataset (cached; re-running only fetches what's missing)."""
    os.makedirs(RAW_FOLDER, exist_ok=True)
    print(f"Downloading {dataset}...")
    # Relative, so the path still works if the folder is mounted elsewhere
    path = os.path.relpath(DATASETS[dataset]["download"](RAW_FOLDER))
    with open(raw_path_file(dataset), "w") as f:
        json.dump({"path": path}, f, indent=2)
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
            return {
                "source_path": path,
                "width": im.width,
                "height": im.height,
                "format": fmt,
                "md5": md5,
                "error": None,
            }
    except Exception as e:
        return {
            "source_path": path,
            "width": None,
            "height": None,
            "format": None,
            "md5": None,
            "error": f"{type(e).__name__}: {e}",
        }


def color_signature(args):
    """Flip- and rotation-invariant color histogram of the fish pixels."""
    image_path, mask_path = args
    im = np.asarray(Image.open(image_path).convert("RGB").resize((160, 120)))
    if mask_path:
        keep = np.asarray(Image.open(mask_path).convert("L").resize((160, 120))) > 127
    else:
        keep = im.max(axis=2) > 16  # ignore black rotation padding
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
    Merge groups that contain the same underlying photo. The Kaggle dataset
    ships some photos twice (e.g. two gilt-head bream blocks are augmentations
    of one image), which exact-hash dedup can't catch.
    """
    jobs = [
        (r.source_path, r.source_mask_path if isinstance(r.source_mask_path, str) else None) for r in df.itertuples()
    ]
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
    """Inventory raw files, validate them, and assign labels, groups and splits (one row per crop)."""
    with open(raw_path_file(dataset)) as f:
        raw_root = json.load(f)["path"]

    df = pd.DataFrame(DATASETS[dataset]["discover"](raw_root, source))
    bbox = df["bbox"].apply(lambda b: b if isinstance(b, list) else [np.nan] * 4)
    df[["bbox_x_min", "bbox_y_min", "bbox_x_max", "bbox_y_max"]] = pd.DataFrame(bbox.tolist(), index=df.index)
    df = df.drop(columns="bbox")
    print(f"Found {len(df)} crops from {df['source_path'].nunique()} images across {df['label'].nunique()} labels")

    paths = df["source_path"].unique()
    with ProcessPoolExecutor() as ex:
        meta = pd.DataFrame(tqdm(ex.map(inspect_image, paths, chunksize=64), total=len(paths), desc="Validating"))
    df = df.merge(meta, on="source_path", how="left")

    bad = meta[meta["error"].notna()]
    # The same file under two names: keep the first path, drop the other's crops
    first_path = meta.dropna(subset=["md5"]).drop_duplicates("md5").set_index("md5")["source_path"]
    dupes = meta[meta["md5"].notna() & ~meta["source_path"].isin(first_path)]
    df = df[df["error"].isna() & df["source_path"].isin(first_path)].drop(columns=["error"]).reset_index(drop=True)

    merged_groups = []
    if DATASETS[dataset]["fingerprint"]:
        merged_groups = merge_near_duplicate_groups(df)
        print(f"Merged {len(merged_groups)} near-duplicate group pairs: {merged_groups}")

    # Keep the dataset's own splits where it has them; split the rest by group
    unassigned = df["split"].isna()
    if unassigned.any():
        df.loc[unassigned, "split"] = assign_splits(df[unassigned])
    spanning = df.groupby("group_id")["split"].nunique().gt(1).sum()
    if spanning:
        print(f"WARNING: {spanning} groups span more than one split")

    labels = sorted(df["label"].unique())
    df["label_id"] = df["label"].map({label: i for i, label in enumerate(labels)})
    df["image_path"] = "images/" + df["split"] + "/" + df["label"] + "/" + df["crop_id"] + ".jpg"
    # Two crops with one name would overwrite each other in --process
    clashes = df.loc[df["image_path"].duplicated(), "image_path"]
    if len(clashes):
        raise SystemExit(f"{len(clashes)} crops share an output path, e.g. {clashes.iloc[0]}; crop_id must be unique")
    df["mask_path"] = np.where(
        df["source_mask_path"].notna(),
        "masks/" + df["split"] + "/" + df["label"] + "/" + df["crop_id"] + ".png",
        None,
    )

    out = output_dir(dataset, source)
    os.makedirs(out, exist_ok=True)
    columns = [
        "image_path",
        "mask_path",
        "label",
        "label_id",
        "split",
        "group_id",
        "raw_label",
        "bbox_x_min",
        "bbox_y_min",
        "bbox_x_max",
        "bbox_y_max",
        "width",
        "height",
        "format",
        "md5",
        "source_path",
        "source_mask_path",
    ]
    df[columns].to_csv(os.path.join(out, "manifest.csv"), index=False)
    with open(os.path.join(out, "labels.json"), "w") as f:
        json.dump({"labels": labels, "raw_labels": sorted(df["raw_label"].unique())}, f, indent=2)

    report = {
        "dataset": dataset,
        "source": source,
        "crops": int(len(df)),
        "images": int(df["source_path"].nunique()),
        "unreadable": bad[["source_path", "error"]].to_dict("records"),
        "exact_duplicates_dropped": dupes["source_path"].tolist(),
        "near_duplicate_groups_merged": merged_groups,
        "groups_spanning_splits": int(spanning),
        "split_fractions": SPLITS,
        "seed": SEED,
        "counts": df.pivot_table(
            index="label", columns="split", values="image_path", aggfunc="count", fill_value=0
        ).to_dict("index"),
        "groups": df.pivot_table(
            index="label", columns="split", values="group_id", aggfunc="nunique", fill_value=0
        ).to_dict("index"),
    }
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(report, f, indent=2)

    print(f"Dropped {len(bad)} unreadable and {len(dupes)} duplicate files")
    print(
        pd.DataFrame(report["counts"]).T.assign(
            groups=lambda d: [sum(report["groups"][label].values()) for label in d.index]
        )
    )
    print("Manifest written to", os.path.join(out, "manifest.csv"))


def _resize(im, resample):
    scale = MAX_SIZE / max(im.size)
    if scale < 1:
        im = im.resize((round(im.width * scale), round(im.height * scale)), resample)
    return im


def _padded_box(box, width, height):
    x0, y0, x1, y1 = box
    pad_x, pad_y = (x1 - x0) * CROP_PADDING, (y1 - y0) * CROP_PADDING
    return (
        max(0, int(x0 - pad_x)),
        max(0, int(y0 - pad_y)),
        min(width, int(np.ceil(x1 + pad_x))),
        min(height, int(np.ceil(y1 + pad_y))),
    )


def process_one(args):
    src, src_mask, bbox, dst, dst_mask = args
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        mask = None
        if src_mask:
            with Image.open(src_mask) as m:
                mask = m.convert("L").point(lambda v: 255 if v > 127 else 0)
        # Crop to the labelled box, else to the mask, else keep the whole image
        box = bbox or (mask.getbbox() if mask else None)
        if box:
            box = _padded_box(box, im.width, im.height)
            im = im.crop(box)
            mask = mask.crop(box) if mask else None
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        _resize(im, Image.Resampling.LANCZOS).save(dst, "JPEG", quality=JPEG_QUALITY)
    if dst_mask:
        os.makedirs(os.path.dirname(dst_mask), exist_ok=True)
        _resize(mask, Image.Resampling.NEAREST).save(dst_mask, "PNG")


def process(dataset, source):
    """Crop, resize, convert to RGB JPEG, and write images/<split>/<label>/ (ImageFolder layout)."""
    out = output_dir(dataset, source)
    df = pd.read_csv(os.path.join(out, "manifest.csv"))
    # Start clean so images from a previous split don't linger in the wrong folder
    for sub in ("images", "masks"):
        shutil.rmtree(os.path.join(out, sub), ignore_errors=True)
    box_cols = ["bbox_x_min", "bbox_y_min", "bbox_x_max", "bbox_y_max"]
    jobs = [
        (
            r.source_path,
            r.source_mask_path if isinstance(r.mask_path, str) else None,
            None if pd.isna(r.bbox_x_min) else tuple(float(getattr(r, c)) for c in box_cols),
            os.path.join(out, r.image_path),
            os.path.join(out, r.mask_path) if isinstance(r.mask_path, str) else None,
        )
        for r in df.itertuples()
    ]
    with ProcessPoolExecutor() as ex:
        list(tqdm(ex.map(process_one, jobs, chunksize=32), total=len(jobs), desc="Processing"))
    print(f"Wrote {len(jobs)} crops to {out}/images")


def audit(dataset, source):
    """Leakage check on the processed crops."""
    out = output_dir(dataset, source)
    df = pd.read_csv(os.path.join(out, "manifest.csv"))

    # Exact check: a group (one photo / one catch event) must sit in a single split
    spanning = df.groupby("group_id")["split"].nunique().gt(1)
    df["group_spans_splits"] = df["group_id"].map(spanning)
    agg = {"group_spans_splits": ("group_spans_splits", "sum")}

    # Fingerprint check, where crops have masks to isolate the fish
    if DATASETS[dataset]["fingerprint"]:
        jobs = [
            (os.path.join(out, r.image_path), os.path.join(out, r.mask_path) if isinstance(r.mask_path, str) else None)
            for r in df.itertuples()
        ]
        H = compute_signatures(jobs, "Auditing")
        df["cross_split_near_duplicates"] = 0
        for a, b in near_duplicate_pairs(df, H):
            if df["split"].iat[a] != df["split"].iat[b]:
                df.loc[[a, b], "cross_split_near_duplicates"] += 1
        agg["cross_split_near_duplicates"] = ("cross_split_near_duplicates", lambda c: int((c > 0).sum()))
        # Only meaningful when groups hold several augmentations: each image's
        # closest match should be another augmentation of the same photo
        if df.groupby("group_id").size().median() > 1:
            nn, _ = nearest_neighbours(df, H)
            df["nn_in_other_group"] = df["group_id"].values != df["group_id"].values[nn]
            agg["nn_in_other_group"] = ("nn_in_other_group", "mean")

    summary = df.groupby("label").agg(**agg).round(4)
    print(summary)
    print("\ngroup_spans_splits: crops whose photo/catch event appears in more than one split (should be 0)")
    if "cross_split_near_duplicates" in agg:
        print("cross_split_near_duplicates: crops with a near-identical crop in another split (should be 0)")
    if "nn_in_other_group" in agg:
        print("nn_in_other_group: share of crops whose closest match is outside their group (should be ~0)")
    with open(os.path.join(out, "audit.json"), "w") as f:
        json.dump(summary.to_dict("index"), f, indent=2, default=int)


def combine():
    """Merge processed datasets into one ImageFolder tree: combined/images/<split>/<label>/."""
    frames = []
    for dataset, source in COMBINE_SOURCES.items():
        path = os.path.join(output_dir(dataset, source), "manifest.csv")
        if not os.path.exists(path):
            print(f"Skipping {dataset}/{source}: not processed yet")
            continue
        df = pd.read_csv(path)
        df["dataset"] = dataset
        df["src_crop"] = os.path.join(output_dir(dataset, source), "") + df["image_path"]
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)

    train_counts = df[df["split"] == "train"]["label"].value_counts()
    small = sorted(set(df["label"]) - set(train_counts[train_counts >= MIN_TRAIN_PER_CLASS].index))
    if small:
        print(f"Dropping classes with < {MIN_TRAIN_PER_CLASS} train crops: {small}")
    df = df[~df["label"].isin(small)].reset_index(drop=True)

    # Same order torchvision's ImageFolder uses (sorted folder names)
    labels = sorted(df["label"].unique())
    df["label_id"] = df["label"].map({label: i for i, label in enumerate(labels)})
    name = df["dataset"] + "__" + df["image_path"].map(os.path.basename)
    df["image_path"] = "images/" + df["split"] + "/" + df["label"] + "/" + name

    shutil.rmtree(os.path.join(COMBINED_FOLDER, "images"), ignore_errors=True)
    for src, dst in tqdm(zip(df["src_crop"], df["image_path"]), total=len(df), desc="Combining"):
        dst = os.path.join(COMBINED_FOLDER, dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.link(src, dst)  # no extra disk space
        except OSError:
            shutil.copy2(src, dst)

    columns = ["image_path", "label", "label_id", "split", "dataset", "group_id", "raw_label", "source_path"]
    df[columns].to_csv(os.path.join(COMBINED_FOLDER, "manifest.csv"), index=False)
    counts = df.pivot_table(index="label", columns="split", values="image_path", aggfunc="count", fill_value=0)
    groups = df.groupby(["label", "split"])["group_id"].nunique().unstack(fill_value=0)
    for s in ("val", "test"):
        counts[f"{s}_groups"] = groups.get(s, 0)
    counts["datasets"] = df.groupby("label")["dataset"].agg(lambda s: ",".join(sorted(set(s))))
    # Many crops from one catch event are close to one test example
    thin = counts[(counts[["val_groups", "test_groups"]] < MIN_EVAL_GROUPS).any(axis=1)].index.tolist()
    with open(os.path.join(COMBINED_FOLDER, "labels.json"), "w") as f:
        json.dump(
            {
                "class_to_idx": {label: i for i, label in enumerate(labels)},
                "counts": counts.to_dict("index"),
                "dropped_small_classes": small,
                "thin_eval_classes": thin,
            },
            f,
            indent=2,
            default=int,
        )
    print(counts.to_string())
    if thin:
        print(
            f"WARNING: val or test for {thin} comes from fewer than {MIN_EVAL_GROUPS} photos/catch events; "
            "treat their per-class scores as rough"
        )
    print(f"{len(df)} crops, {len(labels)} classes written to {COMBINED_FOLDER}")


def upload(rel_path):
    """Upload data/processed/<rel_path>/ to gs://$GCS_BUCKET_NAME/<rel_path>/."""
    if not GCS_BUCKET_NAME:
        print("GCS_BUCKET_NAME not set, skipping upload")
        return
    from google.api_core.exceptions import NotFound
    from google.cloud import storage
    from google.cloud.storage import transfer_manager
    from google.cloud.storage.retry import DEFAULT_RETRY

    out = os.path.join(PROCESSED_FOLDER, rel_path)
    files = [os.path.relpath(os.path.join(d, f), out) for d, _, fs in os.walk(out) for f in fs]
    client = storage.Client()
    bucket = client.bucket(GCS_BUCKET_NAME)
    prefix = f"{rel_path}/"

    # Skip files the bucket already has with identical content
    remote = {b.name[len(prefix) :]: b.md5_hash for b in bucket.list_blobs(prefix=prefix)}

    def local_md5(rel):
        with open(os.path.join(out, rel), "rb") as f:
            return base64.b64encode(hashlib.md5(f.read()).digest()).decode()

    changed = [f for f in files if remote.get(f) != local_md5(f)]
    print(f"Uploading {len(changed)} new/changed of {len(files)} files to gs://{GCS_BUCKET_NAME}/{prefix}")
    results = transfer_manager.upload_many_from_filenames(
        bucket, changed, source_directory=out, blob_name_prefix=prefix, max_workers=16
    )
    errors = [(f, r) for f, r in zip(changed, results) if isinstance(r, Exception)]
    for f, r in errors[:10]:
        print(f"Failed: {f}: {r}")
    print(f"Uploaded {len(changed) - len(errors)}/{len(changed)} files")
    if errors:
        print("Not removing stale files until every upload succeeds; re-run --upload")
        return

    # Mirror the local folder: files from older runs (e.g. a crop that moved from
    # train/ to val/) would otherwise linger and leak into whichever split reads them.
    # Past versions are kept by DVC in dvc_store/, which this doesn't touch.
    stale = sorted(set(remote) - set(files))

    def delete(name):
        try:
            # Single deletes retry transient GCS errors (503s) on their own
            bucket.blob(prefix + name).delete(retry=DEFAULT_RETRY)
        except NotFound:
            pass  # already gone, e.g. from an earlier interrupted run

    with ThreadPoolExecutor(16) as ex:
        list(tqdm(ex.map(delete, stale), total=len(stale), desc="Removing stale files"))
    print(f"Removed {len(stale)} stale files from gs://{GCS_BUCKET_NAME}/{prefix}")


def targets(args):
    """(dataset, source) pairs the per-dataset steps should run on."""
    if args.dataset == "all":
        return list(COMBINE_SOURCES.items())
    sources = DATASETS[args.dataset]["sources"]
    source = args.source or sources[0]
    if source not in sources:
        raise SystemExit(f"--source for {args.dataset} must be one of {sources}")
    return [(args.dataset, source)]


def pipeline(args):
    print("Starting image preprocessing pipeline...")
    for dataset, source in targets(args):
        download(dataset)
        manifest(dataset, source)
        process(dataset, source)
        audit(dataset, source)
    if args.dataset == "all":
        combine()
        upload("combined")
    else:
        upload("/".join(targets(args)[0]))
    print("Image preprocessing pipeline completed.")


def main(args=None):
    print("CLI Arguments:", args)

    if args.pipeline:
        pipeline(args)
        return

    for dataset, source in targets(args):
        if args.download:
            download(dataset)

        if args.manifest:
            manifest(dataset, source)

        if args.process:
            process(dataset, source)

        if args.audit:
            audit(dataset, source)

    if args.combine:
        combine()

    if args.upload:
        upload("combined" if args.dataset == "all" else "/".join(targets(args)[0]))


if __name__ == "__main__":
    # Generate the inputs arguments parser
    # if you type into the terminal '--help', it will provide the description
    parser = argparse.ArgumentParser(description="CLI")

    parser.add_argument(
        "--dataset",
        default="all",
        choices=sorted(DATASETS) + ["all"],
        help="Dataset to process; 'all' runs every dataset in COMBINE_SOURCES",
    )
    parser.add_argument(
        "--source",
        default=None,
        help="Dataset variant, e.g. large-scale-fish: augmented|original (default: first listed)",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download raw data",
    )
    parser.add_argument(
        "--manifest",
        action="store_true",
        help="Validate images and build manifest with labels, groups, and splits",
    )
    parser.add_argument(
        "--process",
        action="store_true",
        help="Crop, resize, and write images/masks into split folders",
    )
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Check for leakage across groups/splits",
    )
    parser.add_argument(
        "--combine",
        action="store_true",
        help="Merge processed datasets into one folder per class",
    )
    parser.add_argument(
        "--upload",
        action="store_true",
        help="Upload processed data to GCS (combined/ when --dataset all)",
    )
    parser.add_argument(
        "--pipeline",
        action="store_true",
        help="Run everything: download, manifest, process, audit, (combine,) and upload",
    )
    args = parser.parse_args()

    main(args)
