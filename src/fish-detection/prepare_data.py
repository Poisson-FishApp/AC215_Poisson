#!/usr/bin/env python
"""
Build a single-class YOLO dataset ("fish") from the raw FishNet labels.

FishNet boxes are species-labelled, but the detector's only job is to find *a*
fish for cnn-deploy to crop to — species stays the classifier's job. So every
species collapses to class 0, and Human / No fish / Water boxes are dropped;
frames with no fish boxes are kept as negatives (deck, hands, water).

Only frames already downloaded by image-preprocessing (data/raw/fishnet/images/)
are used, so this needs no network. Splits are by camera sequence (seq_id), like
the classifier pipeline, so near-identical frames never span train/val.

Usage:
  python prepare_data.py                      # defaults below
  python prepare_data.py --raw <fishnet dir> --out data/yolo

Output (ultralytics layout; images are symlinks, so it costs no disk):
  data/yolo/images/{train,val}/<img_id>.jpg
  data/yolo/labels/{train,val}/<img_id>.txt   # "0 xc yc w h" normalized, one per box
  data/yolo/fish.yaml
"""

import argparse
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
from PIL import Image

NON_FISH = {"Human", "No fish", "Water"}
VAL_SHARE = 10          # 1 sequence in 10 goes to val
MIN_BOX = 2             # px, either side, after clamping to the frame


def split_for(seq_id):
    """Deterministic train/val split by sequence, stable across runs/machines."""
    digest = hashlib.md5(str(seq_id).encode()).hexdigest()
    return "val" if int(digest, 16) % VAL_SHARE == 0 else "train"


def image_size(path):
    with Image.open(path) as im:  # reads the header only, not the pixels
        return path, im.size


def main(raw, out):
    labels_csv = os.path.join(raw, "foid_labels_v100.csv")
    images_dir = os.path.abspath(os.path.join(raw, "images"))
    df = pd.read_csv(labels_csv)

    on_disk = {f for f in os.listdir(images_dir) if f.endswith(".jpg")}
    df["file"] = df["img_id"] + ".jpg"
    df = df[df["file"].isin(on_disk)]
    print(f"{df['img_id'].nunique()} of the labelled frames are on disk; using those")

    df["is_fish"] = ~df["label_l1"].isin(NON_FISH)
    frames = df.groupby("img_id").agg(seq_id=("seq_id", "first"), file=("file", "first"))
    frames["split"] = frames["seq_id"].map(split_for)

    paths = [os.path.join(images_dir, f) for f in frames["file"]]
    with ThreadPoolExecutor(16) as ex:
        sizes = dict(ex.map(image_size, paths))

    for sub in ["images/train", "images/val", "labels/train", "labels/val"]:
        os.makedirs(os.path.join(out, sub), exist_ok=True)

    boxes = df[df["is_fish"]].groupby("img_id")
    stats = {"train": [0, 0, 0], "val": [0, 0, 0]}  # images, boxes, negatives
    for img_id, row in frames.iterrows():
        src = os.path.join(images_dir, row["file"])
        width, height = sizes[src]
        lines = []
        if img_id in boxes.groups:
            for b in boxes.get_group(img_id).itertuples():
                x_min, x_max = max(b.x_min, 0), min(b.x_max, width)
                y_min, y_max = max(b.y_min, 0), min(b.y_max, height)
                if x_max - x_min < MIN_BOX or y_max - y_min < MIN_BOX:
                    continue
                xc, yc = (x_min + x_max) / 2 / width, (y_min + y_max) / 2 / height
                w, h = (x_max - x_min) / width, (y_max - y_min) / height
                lines.append(f"0 {xc:.6f} {yc:.6f} {w:.6f} {h:.6f}")

        link = os.path.join(out, "images", row["split"], row["file"])
        if not os.path.lexists(link):
            os.symlink(src, link)
        with open(os.path.join(out, "labels", row["split"], img_id + ".txt"), "w") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))

        s = stats[row["split"]]
        s[0] += 1
        s[1] += len(lines)
        s[2] += not lines

    with open(os.path.join(out, "fish.yaml"), "w") as f:
        f.write(
            f"path: {os.path.abspath(out)}\n"
            "train: images/train\n"
            "val: images/val\n"
            "names:\n  0: fish\n"
        )

    for split, (n_img, n_box, n_neg) in stats.items():
        print(f"{split}: {n_img} images, {n_box} fish boxes, {n_neg} negatives (no fish)")
    print(f"Wrote {os.path.join(out, 'fish.yaml')}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--raw", default="../../image-preprocessing/data/raw/fishnet",
                   help="fishnet raw folder from the image-preprocessing pipeline")
    p.add_argument("--out", default="data/yolo")
    args = p.parse_args()
    main(args.raw, args.out)
