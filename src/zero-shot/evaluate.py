#!/usr/bin/env python
"""Evaluate zero-shot BioCLIP 2 on a test split from image-preprocessing.

The data folder holds labels.json and images/<split>/<class>/*.jpg, like cnn-training's. Only the
dataset's own classes are offered to the model, so the score is comparable with the CNN's. Each
class is described as in bioclip2.CLASSES, or else by its scientific and common name from
image-preprocessing's beta_species.csv (the iNaturalist species).

Usage:
    uv run python evaluate.py data/dataset_v2 [--split test] [--batch-size 64]
    uv run python evaluate.py data/combined_latest_test --source inaturalist

Writes results/<data folder name>[_<source>]/: summary.json, per_class.csv and predictions.csv.
"""

# -- IMPORTS ----------------------------------------------
import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import torch
from PIL import Image

from bioclip2 import CLASSES, DEVICE, MODEL_ID, PROMPT, model, preprocess_val, tokenizer

# -- CONFIG -----------------------------------------------
TOP_K = 3
# Confidence cutoffs for "cannot confirm": below the cutoff the app wouldn't name a species
THRESHOLDS = [0.0, 0.3, 0.5, 0.7, 0.9]
# The iNaturalist species list; its classes are named as image-preprocessing names them
BETA_SPECIES_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "image-preprocessing",
                                "beta_species.csv")


# -- HELPERS --------------------------------------------------
def class_descriptions():
    """bioclip2.CLASSES plus "Lepomis macrochirus (bluegill)" for each beta_species.csv class it lacks."""
    descriptions = dict(CLASSES)
    if os.path.exists(BETA_SPECIES_CSV):
        beta = pd.read_csv(BETA_SPECIES_CSV, dtype=str).fillna("")
        for row in beta.to_dict("records"):
            # The same class name image-preprocessing gives it (datasets._inat_class)
            label = row["existing_cnn_class"] or re.sub(r"[^a-z0-9]+", "_", row["common_name"].lower()).strip("_")
            descriptions.setdefault(label, f"{row['scientific_name']} ({row['common_name'].lower()})")
    return descriptions


@torch.no_grad()
def embed_texts(names, descriptions):
    tokens = tokenizer([PROMPT.format(descriptions[name]) for name in names]).to(DEVICE)
    features = model.encode_text(tokens)
    return features / features.norm(dim=-1, keepdim=True)


def load_image(path):
    return preprocess_val(Image.open(path).convert("RGB"))


@torch.no_grad()
def predict(paths, text_features, batch_size):
    """Softmax probabilities over the classes, one row per image."""
    probs = []
    with ThreadPoolExecutor(8) as pool:
        for start in range(0, len(paths), batch_size):
            batch = torch.stack(list(pool.map(load_image, paths[start:start + batch_size]))).to(DEVICE)
            features = model.encode_image(batch)
            features = features / features.norm(dim=-1, keepdim=True)
            probs.append((model.logit_scale.exp() * features @ text_features.T).softmax(dim=-1).cpu())
            print(f"\r{min(start + batch_size, len(paths))}/{len(paths)} images", end="", flush=True)
    print()
    return torch.cat(probs)


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data_dir")
    parser.add_argument("--split", default="test")
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--source", help="Only images from this source dataset (inaturalist, fishnet, "
                                         "large-scale-fish); every class is still offered to the model")
    args = parser.parse_args()

    with open(os.path.join(args.data_dir, "labels.json")) as f:
        class_to_idx = json.load(f)["class_to_idx"]
    names = sorted(class_to_idx, key=class_to_idx.get)
    descriptions = class_descriptions()
    missing = [name for name in names if name not in descriptions]
    if missing:
        raise SystemExit(f"No BioCLIP description in bioclip2.CLASSES or beta_species.csv for: {', '.join(missing)}")

    split_dir = os.path.join(args.data_dir, "images", args.split)
    # image-preprocessing names every file <source>__<id>.jpg
    images = [(os.path.join(split_dir, name, file), name)
              for name in names if os.path.isdir(os.path.join(split_dir, name))
              for file in sorted(os.listdir(os.path.join(split_dir, name)))
              if not file.startswith(".") and (not args.source or file.startswith(f"{args.source}__"))]
    if not images:
        raise SystemExit(f"No {args.split} images{f' from {args.source}' if args.source else ''} in {split_dir}")
    print(f"{len(images)} {args.split} images, {len(names)} classes, on {DEVICE}")

    probs = predict([path for path, _ in images], embed_texts(names, descriptions), args.batch_size)
    top = probs.topk(TOP_K, dim=-1)
    df = pd.DataFrame({
        "image": [os.path.relpath(path, split_dir) for path, _ in images],
        "label": [label for _, label in images],
        "predicted": [names[i] for i in top.indices[:, 0].tolist()],
        "confidence": top.values[:, 0].tolist(),
        "top_k": ["|".join(names[i] for i in row) for row in top.indices.tolist()],
    })
    df["correct"] = df["label"] == df["predicted"]
    df["correct_top_k"] = [label in top_k.split("|") for label, top_k in zip(df["label"], df["top_k"])]

    per_class = df.groupby("label").agg(images=("correct", "size"), accuracy=("correct", "mean"),
                                        top_k_accuracy=("correct_top_k", "mean"),
                                        most_predicted=("predicted", lambda s: s.value_counts().index[0]))
    per_class = per_class.sort_values("accuracy")
    confusions = (df[~df["correct"]].groupby(["label", "predicted"]).size()
                  .sort_values(ascending=False).head(10))
    thresholds = [{"threshold": t, "coverage": float((df["confidence"] >= t).mean()),
                   "accuracy": float(df.loc[df["confidence"] >= t, "correct"].mean())}
                  for t in THRESHOLDS if (df["confidence"] >= t).any()]
    summary = {
        "model": MODEL_ID, "prompt": PROMPT, "data_dir": args.data_dir, "split": args.split,
        "source": args.source or "all", "images": len(df), "classes": len(names),
        "descriptions": {name: descriptions[name] for name in names},
        "accuracy": float(df["correct"].mean()), f"top_{TOP_K}_accuracy": float(df["correct_top_k"].mean()),
        "macro_accuracy": float(per_class["accuracy"].mean()),
        "thresholds": thresholds,
        "top_confusions": [{"label": l, "predicted": p, "images": int(n)} for (l, p), n in confusions.items()],
    }

    out_name = os.path.basename(os.path.normpath(args.data_dir)) + (f"_{args.source}" if args.source else "")
    out_dir = os.path.join("results", out_name)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    per_class.to_csv(os.path.join(out_dir, "per_class.csv"))
    df.to_csv(os.path.join(out_dir, "predictions.csv"), index=False)

    print(f"Accuracy: {summary['accuracy']:.1%}   top-{TOP_K}: {summary[f'top_{TOP_K}_accuracy']:.1%}   "
          f"macro (mean per class): {summary['macro_accuracy']:.1%}")
    print("\nPer class:\n" + per_class.to_string(float_format="{:.1%}".format))
    print("\nMost common mistakes:\n" + confusions.to_string())
    print("\nIf the app only names a species above a confidence cutoff:")
    for row in thresholds:
        print(f"  >= {row['threshold']:.0%}: answers {row['coverage']:.1%} of photos, {row['accuracy']:.1%} of them right")
    print(f"\nWrote {out_dir}/")


if __name__ == "__main__":
    main()
