"""
Dataset adapters. Each adapter knows how to download a raw dataset and how to
turn its layout into a flat list of crop records:

    {"crop_id", "source_path", "source_mask_path", "raw_label", "label",
     "group_id", "split", "bbox"}

- `label` is the canonical class name (one folder per class in the combined
  output). Classes from different datasets with the same canonical name are
  merged. Anything that isn't a fish maps to NON_FISH.
- `group_id` identifies images of the same physical fish (augmentations of one
  photo, frames of one catch event). Splits never separate a group.
- `split` is None when the pipeline should assign it, or a fixed value when
  the dataset ships its own splits.
- `bbox` is [x_min, y_min, x_max, y_max] in pixels, or None to crop to the
  mask (if any) or keep the whole image.

To add a dataset, write download/discover functions and register them in DATASETS.
"""

import io
import json
import math
import os
import random
import re
import shutil
import threading
import time
import zipfile
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests
from tqdm import tqdm

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}
NON_FISH = "non_fish"
SEED = 42

# Different names for the same species across datasets -> one canonical name
LABEL_ALIASES = {
    "hourse_mackerel": "horse_mackerel",  # folder typo in the Kaggle dataset
    "trout": "rainbow_trout",  # the Kaggle 'Trout' photos are rainbow trout
    "indo_pacific_sailfish": "sailfish",  # one species (Istiophorus platypterus) with the Atlantic sailfish
}


def normalize_label(name):
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return LABEL_ALIASES.get(slug, slug)


def _list_images(folder):
    return sorted(f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in IMAGE_EXTENSIONS)


def _numeric_stem(filename):
    return int(re.sub(r"\D", "", os.path.splitext(filename)[0]))


#############################################################################
#        A Large-Scale Fish Dataset (Ulucan et al., ASYU 2020)              #
#   https://www.kaggle.com/datasets/crowww/a-large-scale-fish-dataset       #
#############################################################################
#
# Layout:
#   Fish_Dataset/Fish_Dataset/<Class>/<Class>/00001.png ... 01000.png   (augmented, 590x445)
#   Fish_Dataset/Fish_Dataset/<Class>/<Class> GT/00001.png ...          (binary masks)
#   NA_Fish_Dataset/<Class>/*.jpg|png                                    (originals, full res)
#
# The 1000 augmented images per class are flips/rotations of the originals,
# stored in consecutive blocks: one block per original photo. With 50
# originals per class each block is 20 images; Trout has 30 originals, so its
# blocks are ceil(1000/30) = 34. Block size = ceil(n_augmented / n_originals).


def download_large_scale_fish(raw_folder):
    # kagglehub reads this at import time
    os.environ["KAGGLEHUB_CACHE"] = os.path.abspath(raw_folder)
    import kagglehub

    return kagglehub.dataset_download("crowww/a-large-scale-fish-dataset")


def discover_large_scale_fish(raw_root, source):
    aug_root = os.path.join(raw_root, "Fish_Dataset", "Fish_Dataset")
    orig_root = os.path.join(raw_root, "NA_Fish_Dataset")

    # Original folder names differ slightly ("Gilt Head Bream" vs "Gilt-Head Bream")
    originals = {
        normalize_label(c): os.path.join(orig_root, c)
        for c in os.listdir(orig_root)
        if os.path.isdir(os.path.join(orig_root, c))
    }

    records = []
    if source == "original":
        for label, folder in sorted(originals.items()):
            for f in _list_images(folder):
                stem = os.path.splitext(f)[0]
                records.append(
                    {
                        "crop_id": stem,
                        "source_path": os.path.join(folder, f),
                        "source_mask_path": None,
                        "raw_label": os.path.basename(folder),
                        "label": label,
                        # Every original is its own photo
                        "group_id": f"{label}/{stem}",
                        "split": None,
                        "bbox": None,
                    }
                )
        return records

    for cls in sorted(os.listdir(aug_root)):
        cls_dir = os.path.join(aug_root, cls)
        if not os.path.isdir(cls_dir):
            continue
        label = normalize_label(cls)
        image_dir = os.path.join(cls_dir, cls)
        mask_dir = os.path.join(cls_dir, f"{cls} GT")

        files = _list_images(image_dir)
        n_originals = len(_list_images(originals[label]))
        block_size = math.ceil(len(files) / n_originals)

        for f in files:
            mask_path = os.path.join(mask_dir, f)
            records.append(
                {
                    "crop_id": os.path.splitext(f)[0],
                    "source_path": os.path.join(image_dir, f),
                    "source_mask_path": mask_path if os.path.exists(mask_path) else None,
                    "raw_label": cls,
                    "label": label,
                    "group_id": f"{label}/{(_numeric_stem(f) - 1) // block_size:03d}",
                    "split": None,
                    "bbox": None,  # cropped to the mask
                }
            )
    return records


#############################################################################
#        Fishnet Open Images v1.0.0 (The Nature Conservancy, 2022)          #
#                  https://www.fishnet.ai/download                          #
#############################################################################
#
# Electronic-monitoring camera frames from Pacific longline tuna vessels.
# One label CSV row per bounding box, with camera/sequence/frame ids and
# official train/val/test flags. The 36 GB image zip supports HTTP range
# requests, so only the frames we keep are fetched.
#
# The official splits leak: ~3.7k sequences (catch events) have frames in
# more than one split, so val/test contain near-identical frames of fish
# seen in training. Those sequences are moved entirely into train.

FISHNET_IMAGES_URL = "https://fishnet-data.s3-us-west-1.amazonaws.com/foid_images_v100.zip"
FISHNET_LABELS_URL = "https://fishnet-data.s3-us-west-1.amazonaws.com/foid_labels_v100.zip"

FISHNET_LABELS = {
    # Not fish
    "Human": NON_FISH,
    "No fish": NON_FISH,  # whole-frame boxes of empty deck
    "Water": NON_FISH,
    # Not a species: drop
    "Unknown": None,
    "Tuna": None,
    "Marlin": None,
}
FISHNET_MIN_BOX = 32  # px, either side
FISHNET_DUPLICATE_IOU = 0.7  # same id + label + this overlap = one fish labelled twice
FISHNET_MAX_PER_CLASS = {"train": 5000, "val": 1000, "test": 1000}
# Each class should have about this share of its crops in each split (capped at
# FISHNET_MAX_PER_CLASS). A class is rebalanced when any split has less than
# FISHNET_REBALANCE_BELOW of its target.
FISHNET_SPLIT_TARGETS = {"train": 0.70, "val": 0.15, "test": 0.15}
FISHNET_REBALANCE_BELOW = 0.5
FISHNET_FETCH_WORKERS = 16
FISHNET_FETCH_RETRIES = 5
# An already-unzipped copy (images/, foid_labels_v100/) to take frames from
# before downloading. Default is Poisson/fishnet, at the repo root (this folder is src/image-preprocessing).
FISHNET_LOCAL_DIR = os.environ.get("FISHNET_LOCAL_DIR", os.path.join("..", "..", "fishnet"))


def _rebalance_splits(df):
    """
    Move whole sequences between splits so every class gets a fair share of
    val/test (and train). Rarest classes go first, and a sequence moved for one
    class is locked so a later class can't undo it.
    """
    seq_split = df.groupby("seq_id")["split"].first()  # sequences are already whole
    splits = list(FISHNET_SPLIT_TARGETS)
    locked, moved = set(), []
    for label in df["label"].value_counts().sort_values().index:
        per_seq = df[df["label"] == label].groupby("seq_id").size()
        n = per_seq.sum()
        target = {s: min(FISHNET_SPLIT_TARGETS[s] * n, FISHNET_MAX_PER_CLASS[s]) for s in splits}

        def counts():  # called only within this iteration
            return per_seq.groupby(seq_split[per_seq.index]).sum().reindex(splits, fill_value=0)  # noqa: B023

        for short in [s for s in splits if counts()[s] < FISHNET_REBALANCE_BELOW * target[s]]:
            while counts()[short] < target[short]:
                c = counts()
                # Smallest sequences first: more distinct catch events, and less overshoot
                candidates = (
                    per_seq[~per_seq.index.isin(locked)].sample(frac=1, random_state=SEED).sort_values(kind="stable")
                )
                pick = next(
                    (
                        q
                        for q, k in candidates.items()
                        if seq_split[q] != short and c[seq_split[q]] - k >= target[seq_split[q]]
                    ),
                    None,
                )
                if pick is None:
                    break
                moved.append({"seq_id": int(pick), "for": label, "from": seq_split[pick], "to": short})
                seq_split[pick] = short
                locked.add(pick)
    df["split"] = df["seq_id"].map(seq_split)
    return df, moved


def select_fishnet_boxes(labels_df):
    """Fix leaking splits, map labels, and pick a capped, sequence-diverse subset of boxes."""
    df = labels_df.copy()
    df["split"] = np.select([df["train"], df["val"], df["test"]], ["train", "val", "test"], None)

    # Put each sequence wholly in the split most of its frames were in (ties -> train),
    # so no catch event spans splits while keeping as much val/test as possible
    def majority(splits):
        counts = splits.value_counts()
        top = counts[counts == counts.max()].index
        return "train" if "train" in top else min(top, key=["val", "test"].index)

    image_split = df.groupby("img_id")["split"].agg(majority)
    seq_split = image_split.groupby(df.drop_duplicates("img_id").set_index("img_id")["seq_id"]).agg(majority)
    new_split = df["seq_id"].map(seq_split)
    images = df.drop_duplicates("img_id")
    moves = images["split"] + " -> " + new_split[images.index]
    stats = {
        "leaked_sequences_reassigned": int(df.groupby("seq_id")["split"].nunique().gt(1).sum()),
        "images_with_conflicting_box_splits": int(df.groupby("img_id")["split"].nunique().gt(1).sum()),
        "images_moved": moves[images["split"] != new_split[images.index]].value_counts().to_dict(),
    }
    df["split"] = new_split

    # bbox_id isn't unique within an image: ~14k (img_id, bbox_id) pairs hold two
    # boxes. Most are different objects; same-label pairs that mostly overlap are
    # one fish annotated twice, so keep only the first of those.
    df = df.sort_values(["img_id", "bbox_id"], kind="stable")
    key = ["img_id", "bbox_id", "label_l1"]
    first = df.groupby(key)[["x_min", "y_min", "x_max", "y_max"]].transform("first")
    inter = (np.minimum(df["x_max"], first["x_max"]) - np.maximum(df["x_min"], first["x_min"])).clip(lower=0) * (
        np.minimum(df["y_max"], first["y_max"]) - np.maximum(df["y_min"], first["y_min"])
    ).clip(lower=0)
    area = (df["x_max"] - df["x_min"]) * (df["y_max"] - df["y_min"])
    first_area = (first["x_max"] - first["x_min"]) * (first["y_max"] - first["y_min"])
    repeat = (df.groupby(key).cumcount() > 0) & (inter / (area + first_area - inter) >= FISHNET_DUPLICATE_IOU)
    stats["duplicate_annotations_dropped"] = int(repeat.sum())
    df = df[~repeat]

    # One crop per remaining box; number the boxes that share a bbox_id
    n = df.groupby(["img_id", "bbox_id"]).cumcount()
    df["crop_id"] = df["img_id"] + "_" + df["bbox_id"].astype(str) + np.where(n > 0, "_" + n.astype(str), "")

    df["label"] = df["label_l1"].map(lambda name: FISHNET_LABELS.get(name, normalize_label(name)))
    stats["boxes_dropped_by_label"] = df[df["label"].isna()]["label_l1"].value_counts().to_dict()
    df = df[df["label"].notna()]

    small = ((df["x_max"] - df["x_min"]) < FISHNET_MIN_BOX) | ((df["y_max"] - df["y_min"]) < FISHNET_MIN_BOX)
    stats["boxes_dropped_too_small"] = int(small.sum())
    df = df[~small]

    df, moved = _rebalance_splits(df)
    stats["sequences_moved_to_rebalance"] = len(moved)
    stats["rebalance_moves"] = (
        pd.DataFrame(moved).groupby(["for", "from", "to"]).size().reset_index(name="sequences").to_dict("records")
        if moved
        else []
    )

    # Round-robin over sequences: the 1st box of every sequence, then the 2nd, ...
    # so the cap keeps many catch events instead of many frames of a few
    df = df.sample(frac=1, random_state=SEED)
    df["_rank"] = df.groupby(["split", "label", "seq_id"]).cumcount()
    df = df.sort_values("_rank", kind="stable")
    df = pd.concat([g.head(FISHNET_MAX_PER_CLASS[split]) for (split, _), g in df.groupby(["split", "label"])])
    return df.drop(columns="_rank").sort_values(["img_id", "bbox_id"]), stats


def _fetch_zip_members(url, members, out_dir):
    """Extract selected members from a remote zip using HTTP range requests."""
    local = threading.local()

    def session():
        if not hasattr(local, "s"):
            local.s = requests.Session()
        return local.s

    def fetch(info):
        dst = os.path.join(out_dir, os.path.basename(info.filename))
        if os.path.exists(dst) and os.path.getsize(dst) == info.file_size:
            return
        # Local header is 30 bytes + name + extra; extra length can differ from
        # the central directory, so over-fetch and parse it
        start = info.header_offset
        end = start + 30 + len(info.filename.encode()) + 1024 + info.compress_size
        for attempt in range(FISHNET_FETCH_RETRIES):
            try:
                r = session().get(url, headers={"Range": f"bytes={start}-{end}"}, timeout=120)
                r.raise_for_status()
                buf = r.content
                break
            except requests.RequestException:
                # S3 occasionally drops connections under load
                if attempt == FISHNET_FETCH_RETRIES - 1:
                    raise
                local.s = requests.Session()
                time.sleep(2**attempt)
        name_len = int.from_bytes(buf[26:28], "little")
        extra_len = int.from_bytes(buf[28:30], "little")
        data_start = 30 + name_len + extra_len
        data = buf[data_start : data_start + info.compress_size]
        if info.compress_type == zipfile.ZIP_DEFLATED:
            data = zlib.decompress(data, -15)
        if zlib.crc32(data) != info.CRC:
            raise OSError(f"CRC mismatch for {info.filename}")
        tmp = dst + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dst)

    os.makedirs(out_dir, exist_ok=True)
    errors = []
    with ThreadPoolExecutor(FISHNET_FETCH_WORKERS) as ex:
        futures = {ex.submit(fetch, m): m for m in members}
        for fut in tqdm(futures, desc="Fetching images"):
            try:
                fut.result()
            except Exception as e:
                errors.append((futures[fut].filename, repr(e)))
    return errors


def download_fishnet(raw_folder):
    from remotezip import RemoteZip

    root = os.path.join(raw_folder, "fishnet")
    os.makedirs(root, exist_ok=True)

    labels_csv = os.path.join(root, "foid_labels_v100.csv")
    local_labels = os.path.join(FISHNET_LOCAL_DIR, "foid_labels_v100", "foid_labels_v100.csv")
    if not os.path.exists(labels_csv) and os.path.exists(local_labels):
        print(f"Copying labels from {local_labels}")
        shutil.copy2(local_labels, labels_csv)
    if not os.path.exists(labels_csv):
        print("Downloading labels...")
        r = requests.get(FISHNET_LABELS_URL, timeout=300)
        r.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            with open(labels_csv, "wb") as f:
                f.write(z.read("foid_labels_v100.csv"))

    selected, stats = select_fishnet_boxes(pd.read_csv(labels_csv))
    selected.to_csv(os.path.join(root, "selected_boxes.csv"), index=False)
    print(f"Selected {len(selected)} boxes from {selected['img_id'].nunique()} images")

    image_dir = os.path.join(root, "images")
    os.makedirs(image_dir, exist_ok=True)
    wanted = {f"{i}.jpg" for i in selected["img_id"].unique()}
    missing = {f for f in wanted if not os.path.exists(os.path.join(image_dir, f))}

    # Hard-link frames from a local copy (no extra disk), fall back to copying
    local_images = os.path.join(FISHNET_LOCAL_DIR, "images")
    linked = 0
    if missing and os.path.isdir(local_images):
        for f in tqdm(sorted(missing), desc=f"Linking from {local_images}"):
            src = os.path.join(local_images, f)
            if not os.path.exists(src):
                continue
            dst = os.path.join(image_dir, f)
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
            missing.discard(f)
            linked += 1
    stats["images_from_local_copy"] = linked

    errors = []
    if missing:
        print(f"Downloading {len(missing)} images not found locally...")
        with RemoteZip(FISHNET_IMAGES_URL) as z:
            members = [i for i in z.infolist() if os.path.basename(i.filename) in missing]
        errors = _fetch_zip_members(FISHNET_IMAGES_URL, members, image_dir)
    stats["fetch_errors"] = errors
    with open(os.path.join(root, "selection_report.json"), "w") as f:
        json.dump(stats, f, indent=2)
    if errors:
        print(f"{len(errors)} images failed to download; re-run --download to retry")
    return root


def discover_fishnet(raw_root, source):
    df = pd.read_csv(os.path.join(raw_root, "selected_boxes.csv"))
    image_dir = os.path.join(raw_root, "images")
    return [
        {
            "crop_id": r.crop_id,
            "source_path": os.path.join(image_dir, f"{r.img_id}.jpg"),
            "source_mask_path": None,
            "raw_label": r.label_l1,
            "label": r.label,
            "group_id": f"seq{r.seq_id}",
            "split": r.split,
            "bbox": [r.x_min, r.y_min, r.x_max, r.y_max],
        }
        for r in df.itertuples()
    ]


#############################################################################
#       iNaturalist (research-grade observations, open-data photos)         #
#   https://api.inaturalist.org / registry.opendata.aws/inaturalist-open-data
#############################################################################
#
# Species come from beta_species.csv (the beta app's regulation species list),
# tiers 1 and 2 only. Observation metadata is paged from the iNaturalist API
# (one request per second, per their guidelines); photo bytes come from the
# inaturalist-open-data S3 bucket, which only mirrors CC0/CC-BY/CC-BY-NC
# photos, so results are filtered to those licenses.
#
# Every regulated shark species maps to the existing generic `shark` class,
# fetched round-robin so no one shark species dominates it. Splits and caps
# are fixed here (like fishnet): 70/15/15 by observation, capped per class at
# INAT_MAX_PER_CLASS. Normally one photo per observation is kept - later
# photos are often habitat or bait shots - but species with few observations
# keep up to INAT_MAX_PHOTOS_SCARCE, and the observation is the group so
# splits never separate photos of the same fish.

INAT_SPECIES_CSV = os.environ.get(
    "INAT_SPECIES_CSV",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "beta_species.csv"),
)
INAT_TIERS = {"1", "2"}
INAT_API = "https://api.inaturalist.org/v1/observations"
INAT_LICENSES = "cc0,cc-by,cc-by-nc"
INAT_PER_PAGE = 200
INAT_REQUEST_INTERVAL = 1.0
INAT_MAX_PER_CLASS = {"train": 5000, "val": 1000, "test": 1000}
INAT_SPLIT_TARGETS = {"train": 0.70, "val": 0.15, "test": 0.15}
INAT_FEW_OBS = 1500  # below this many API results, keep extra photos per observation
INAT_MAX_PHOTOS_SCARCE = 3
INAT_FETCH_WORKERS = 16
INAT_FETCH_RETRIES = 5
INAT_SEED = SEED


def _inat_class(row):
    if row["existing_cnn_class"] in ("shark", "thresher_shark"):
        return "shark"
    return row["existing_cnn_class"] or normalize_label(row["common_name"])


def _inat_species_rows():
    df = pd.read_csv(INAT_SPECIES_CSV, dtype=str).fillna("")
    df = df[df["tier"].isin(INAT_TIERS)].copy()
    df["label"] = df.apply(_inat_class, axis=1)
    # Classes that merge several species (sharks) share the class budget evenly
    cap_total = sum(INAT_MAX_PER_CLASS.values())
    per_label = df["label"].value_counts()
    df["target"] = df["label"].map(lambda label: math.ceil(cap_total / per_label[label]))
    return df.to_dict("records")


def _inat_fetch_metadata(species_rows):
    """One API walk per species; returns one record per kept photo."""
    session = requests.Session()
    session.headers["User-Agent"] = "poisson-preprocessing (fish ID training data)"
    records, stats = [], {}
    for row in species_rows:
        kept, last_id, total, photos_per_obs = 0, 0, None, 1
        while kept < row["target"]:
            params = {
                "taxon_id": row["inat_taxon_id"],
                "quality_grade": "research",
                "photos": "true",
                "photo_license": INAT_LICENSES,
                "order_by": "id",
                "order": "asc",
                "id_above": last_id,
                "per_page": INAT_PER_PAGE,
            }
            for attempt in range(INAT_FETCH_RETRIES):
                try:
                    r = session.get(INAT_API, params=params, timeout=60)
                    r.raise_for_status()
                    data = r.json()
                    break
                except requests.RequestException:
                    if attempt == INAT_FETCH_RETRIES - 1:
                        raise
                    time.sleep(5 * 2**attempt)
            if total is None:
                total = data["total_results"]
                photos_per_obs = 1 if total >= INAT_FEW_OBS else INAT_MAX_PHOTOS_SCARCE
            if not data["results"]:
                break
            for obs in data["results"]:
                last_id = obs["id"]
                for p in obs["photos"][:photos_per_obs]:
                    url = p.get("url") or ""
                    # Photos not mirrored to the open-data bucket are not openly licensed
                    if "inaturalist-open-data" not in url:
                        continue
                    records.append(
                        {
                            "photo_id": p["id"],
                            "file": f"{p['id']}.{os.path.splitext(url.split('?')[0])[1].lstrip('.') or 'jpg'}",
                            "url": url.replace("/square.", "/medium."),
                            "obs_id": obs["id"],
                            "license": p.get("license_code"),
                            "observer": (obs.get("user") or {}).get("login"),
                            "scientific_name": row["scientific_name"],
                            "label": row["label"],
                        }
                    )
                    kept += 1
                    if kept >= row["target"]:
                        break
                if kept >= row["target"]:
                    break
            time.sleep(INAT_REQUEST_INTERVAL)
        stats[row["scientific_name"]] = {"api_results": total, "photos_kept": kept, "photos_per_obs": photos_per_obs}
        print(f"  {row['scientific_name']}: kept {kept} photos of {total} research-grade results")
    return records, stats


def _inat_select(records):
    """Fix splits by observation and cap each class at INAT_MAX_PER_CLASS."""
    rng = random.Random(INAT_SEED)
    # The same photo can hang off several observations (users re-attach images);
    # keep its first occurrence so crop ids stay unique
    seen = set()
    records = [r for r in records if not (r["photo_id"] in seen or seen.add(r["photo_id"]))]
    by_label = defaultdict(lambda: defaultdict(dict))  # label -> species -> obs_id -> [photos]
    for r in records:
        by_label[r["label"]][r["scientific_name"]].setdefault(r["obs_id"], []).append(r)

    selected, stats = [], {}
    for label, species in sorted(by_label.items()):
        # Round-robin over species so merged classes stay balanced
        queues = []
        for obs_by_id in species.values():
            obs_list = list(obs_by_id.values())
            rng.shuffle(obs_list)
            queues.append(obs_list)
        interleaved = []
        for i in range(max(len(q) for q in queues)):
            interleaved += [q[i] for q in queues if i < len(q)]

        n_photos = sum(len(o) for o in interleaved)
        targets = {s: min(INAT_MAX_PER_CLASS[s], round(INAT_SPLIT_TARGETS[s] * n_photos)) for s in ("test", "val")}
        targets["train"] = INAT_MAX_PER_CLASS["train"]
        if len(interleaved) < 7:  # too few observations to split
            targets = {"test": 0, "val": 0, "train": INAT_MAX_PER_CLASS["train"]}

        counts = {"test": 0, "val": 0, "train": 0}
        for obs in interleaved:
            split = next((s for s in ("test", "val", "train") if counts[s] < targets[s]), None)
            if split is None:
                break
            counts[split] += len(obs)
            for r in obs:
                selected.append({**r, "split": split})
        stats[label] = counts
    return pd.DataFrame(selected), stats


def _inat_download_photos(df, image_dir):
    os.makedirs(image_dir, exist_ok=True)
    jobs = [
        (r.url, os.path.join(image_dir, r.file))
        for r in df.itertuples()
        if not os.path.exists(os.path.join(image_dir, r.file))
    ]
    local = threading.local()

    def fetch(job):
        url, dst = job
        if not hasattr(local, "s"):
            local.s = requests.Session()
        for attempt in range(INAT_FETCH_RETRIES):
            try:
                r = local.s.get(url, timeout=120)
                r.raise_for_status()
                tmp = dst + ".part"
                with open(tmp, "wb") as f:
                    f.write(r.content)
                os.replace(tmp, dst)
                return
            except requests.RequestException:
                if attempt == INAT_FETCH_RETRIES - 1:
                    raise
                time.sleep(2**attempt)

    errors = []
    with ThreadPoolExecutor(INAT_FETCH_WORKERS) as ex:
        futures = {ex.submit(fetch, j): j for j in jobs}
        for fut in tqdm(futures, desc="Fetching photos"):
            try:
                fut.result()
            except Exception as e:
                errors.append((futures[fut][0], repr(e)))
    return errors


def download_inaturalist(raw_folder):
    root = os.path.join(raw_folder, "inaturalist")
    os.makedirs(root, exist_ok=True)
    selected_csv = os.path.join(root, "selected_photos.csv")

    # Selection is ~20 min of rate-limited API paging; cached until the file is deleted
    if not os.path.exists(selected_csv):
        print(f"Selecting photos for species in {INAT_SPECIES_CSV}...")
        records, fetch_stats = _inat_fetch_metadata(_inat_species_rows())
        selected, split_stats = _inat_select(records)
        selected.to_csv(selected_csv, index=False)
        with open(os.path.join(root, "selection_report.json"), "w") as f:
            json.dump({"species": fetch_stats, "class_splits": split_stats}, f, indent=2)

    df = pd.read_csv(selected_csv)
    print(
        f"Selected {len(df)} photos from {df['obs_id'].nunique()} observations, "
        f"{df['scientific_name'].nunique()} species, {df['label'].nunique()} classes"
    )
    errors = _inat_download_photos(df, os.path.join(root, "images"))
    if errors:
        with open(os.path.join(root, "fetch_errors.json"), "w") as f:
            json.dump(errors, f, indent=2)
        print(f"{len(errors)} photos failed to download; re-run --download to retry")
    return root


def discover_inaturalist(raw_root, source):
    # drop_duplicates guards selections made before photo ids were deduped
    df = pd.read_csv(os.path.join(raw_root, "selected_photos.csv")).drop_duplicates("photo_id")
    image_dir = os.path.join(raw_root, "images")
    return [
        {
            "crop_id": str(r.photo_id),
            "source_path": os.path.join(image_dir, r.file),
            "source_mask_path": None,
            "raw_label": r.scientific_name,
            "label": r.label,
            "group_id": f"obs{r.obs_id}",
            "split": r.split,
            "bbox": None,  # angler/in-situ photos; whole image is the example
        }
        for r in df.itertuples()
        if os.path.exists(os.path.join(image_dir, r.file))
    ]


DATASETS = {
    "large-scale-fish": {
        "download": download_large_scale_fish,
        "discover": discover_large_scale_fish,
        "sources": ["augmented", "original"],
        # Augmented copies have masks, so a color fingerprint of the fish
        # can find duplicate photos hiding under different filenames
        "fingerprint": True,
    },
    "fishnet": {
        "download": download_fishnet,
        "discover": discover_fishnet,
        "sources": ["v100"],
        "fingerprint": False,
    },
    "inaturalist": {
        "download": download_inaturalist,
        "discover": discover_inaturalist,
        "sources": ["beta"],
        "fingerprint": False,
    },
}
