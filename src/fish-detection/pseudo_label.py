#!/usr/bin/env python
"""
Pseudo-label angler-style photos with YOLO-World so the fish detector learns
more than deck-camera footage.

FishNet gave us real boxes but only one photo style (fixed overhead deck
cameras), so the detector misses fish in handheld catch photos. iNaturalist
gave us tens of thousands of exactly those photos, but without boxes.
YOLO-World detects from a text prompt ("fish") zero-shot and is accurate
enough on angler photos to generate boxes for them; we keep only confident
ones and drop photos it isn't sure about.

  python pseudo_label.py --images data/inat --out data/yolo

Appends inat_<name>.jpg/.txt to the YOLO dataset prepare_data.py built, with
the same hash-based train/val split. Run prepare_data.py first.
"""

import argparse
import glob
import hashlib
import os
import shutil

from PIL import Image

VAL_SHARE = 10  # % of photos to validate on, split by photo id hash

# Fish that fill the whole frame (common in catch photos) often score low; a
# gray border shrinks them into the canvas, where YOLO-World finds them again.
PAD_SHARE = 0.25


def detect(model, image, conf):
    """PIL image -> list of (x1, y1, x2, y2) fish boxes above conf, image pixels."""
    result = model.predict(image, conf=conf, imgsz=640, verbose=False)[0]
    return [tuple(float(v) for v in box) for box in result.boxes.xyxy]


def label(model, path, conf):
    """Boxes for one photo: direct, then retried on a padded canvas; [] = unsure."""
    image = Image.open(path).convert("RGB")
    boxes = detect(model, image, conf)
    if boxes:
        return boxes, image.size
    width, height = image.size
    pad_x, pad_y = round(width * PAD_SHARE), round(height * PAD_SHARE)
    canvas = Image.new("RGB", (width + 2 * pad_x, height + 2 * pad_y), (114, 114, 114))
    canvas.paste(image, (pad_x, pad_y))
    boxes = [
        (
            min(max(x1 - pad_x, 0), width),
            min(max(y1 - pad_y, 0), height),
            min(max(x2 - pad_x, 0), width),
            min(max(y2 - pad_y, 0), height),
        )
        for x1, y1, x2, y2 in detect(model, canvas, conf)
    ]
    return [b for b in boxes if b[2] - b[0] >= 2 and b[3] - b[1] >= 2], image.size


def main(args):
    from ultralytics import YOLOWorld

    model = YOLOWorld(args.model)
    model.set_classes(["fish"])

    paths = sorted(glob.glob(os.path.join(args.images, "**", "*.jpg"), recursive=True))
    seen = set()  # the same photo can sit under several species folders
    kept = skipped = 0
    for path in paths:
        name = os.path.splitext(os.path.basename(path))[0]
        if name in seen:
            continue
        seen.add(name)

        boxes, (width, height) = label(model, path, args.conf)
        if not boxes:
            skipped += 1  # no confident fish: leave the photo out entirely
            continue

        split = "val" if int(hashlib.md5(name.encode()).hexdigest(), 16) % 100 < VAL_SHARE else "train"
        image_out = os.path.join(args.out, "images", split, f"inat_{name}.jpg")
        label_out = os.path.join(args.out, "labels", split, f"inat_{name}.txt")
        os.makedirs(os.path.dirname(image_out), exist_ok=True)
        os.makedirs(os.path.dirname(label_out), exist_ok=True)
        shutil.copyfile(path, image_out)
        with open(label_out, "w") as f:
            for x1, y1, x2, y2 in boxes:
                cx, cy = (x1 + x2) / 2 / width, (y1 + y2) / 2 / height
                w, h = (x2 - x1) / width, (y2 - y1) / height
                f.write(f"0 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}\n")
        kept += 1
        if kept % 1000 == 0:
            print(f"{kept} labeled, {skipped} skipped")

    print(f"Done: {kept} photos labeled, {skipped} skipped (no confident fish)")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--images", required=True, help="folder of angler-style photos (searched recursively)")
    p.add_argument("--out", default="data/yolo", help="YOLO dataset from prepare_data.py to append to")
    p.add_argument("--model", default="yolov8x-worldv2.pt", help="open-vocabulary labeler checkpoint")
    p.add_argument("--conf", type=float, default=0.35, help="min box confidence to keep a pseudo-label")
    main(p.parse_args())
