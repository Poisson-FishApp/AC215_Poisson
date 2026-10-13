"""
Dataset adapters. Each adapter knows where a raw dataset comes from and how to
turn its folder layout into a flat list of records:

    {"source_path", "mask_path", "raw_label", "group_id"}

`group_id` identifies images derived from the same physical photo. Splits are
made on groups, never on individual images, so augmented copies of one fish
can't land in both train and test.

To add a dataset, write a discover function and register it in DATASETS.
"""

import math
import os
import re

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}


def _list_images(folder):
    return sorted(
        f for f in os.listdir(folder)
        if os.path.splitext(f)[1].lower() in IMAGE_EXTENSIONS
    )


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


def discover_large_scale_fish(raw_root, source="augmented"):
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
                records.append({
                    "source_path": os.path.join(folder, f),
                    "mask_path": None,
                    "raw_label": os.path.basename(folder),
                    # Every original is its own photo
                    "group_id": f"{label}/{os.path.splitext(f)[0]}",
                })
        return records

    if source != "augmented":
        raise ValueError(f"Unknown source '{source}', expected 'augmented' or 'original'")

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
            records.append({
                "source_path": os.path.join(image_dir, f),
                "mask_path": mask_path if os.path.exists(mask_path) else None,
                "raw_label": cls,
                "group_id": f"{label}/{(_numeric_stem(f) - 1) // block_size:03d}",
            })
    return records


# Fix spelling/punctuation differences between folders and the README
LABEL_FIXES = {
    "hourse_mackerel": "horse_mackerel",
}


def normalize_label(name):
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return LABEL_FIXES.get(slug, slug)


DATASETS = {
    "large-scale-fish": {
        "kaggle_handle": "crowww/a-large-scale-fish-dataset",
        "discover": discover_large_scale_fish,
    },
}
