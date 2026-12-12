#!/usr/bin/env python
"""Evaluate zero-shot BioCLIP 2 on a test split from image-preprocessing.

The data folder holds labels.json and images/<split>/<class>/*.jpg, like cnn-training's. Only the
dataset's own classes are offered to the model, so the score is comparable with the CNN's. Each
class is described as in bioclip2.CLASSES, or else by its scientific and common name from
image-preprocessing's beta_species.csv (the iNaturalist species).

--classes all instead offers every class in classes.csv (the app's classes), as the app will. A
dataset label that isn't a class_key is matched to one by scientific name ("trout" is rainbow trout),
and images whose label matches no class are left out.

--simulate-states (with --classes all) tests bioclip2.py --state's tier weights. The photos have no
location, so each photo is placed in turn in every state, and the states are sorted
by the tier its true species has there: home (the normal case), nearby (a fish from the next state
over) or elsewhere (a rare visitor). Each pair of nearby/elsewhere weights in the grid is scored on
all three, so a weight that helps the normal case can be weighed against what it costs rare visitors.

Usage:
    uv run python evaluate.py data/dataset_v2 [--split test] [--batch-size 64]
    uv run python evaluate.py data/combined_latest_test --source inaturalist [--classes all]
    uv run python evaluate.py data/combined_latest_test --source inaturalist --classes all --simulate-states
    uv run python evaluate.py data/combined_latest_test --source inaturalist --classes all --locations

--locations scores each photo with the state it was really taken in (inat_locations.py), against
no location prior, by its species' tier there.

Writes results/<data folder name>[_<source>][_all_classes]/: summary.json, per_class.csv and predictions.csv
(and location_simulation.csv with --simulate-states).
"""

# -- IMPORTS ----------------------------------------------
import argparse
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import torch
from bioclip2 import CLASS_TABLE, CLASSES, CLASSES_CSV, DEVICE, PROMPT, model, preprocess_val, tokenizer
from model_store import MODEL_ID
from PIL import Image
from regions import TIERS, WEIGHTS, tiers
from regions import states as known_states

# -- CONFIG -----------------------------------------------
TOP_K = 3
# Confidence cutoffs for "cannot confirm": below the cutoff the app wouldn't name a species
THRESHOLDS = [0.0, 0.3, 0.5, 0.7, 0.9]
# --simulate-states: the weights tried (elsewhere never above nearby), and the cutoff its table reports
NEARBY_WEIGHTS = [1.0, 0.5, 0.2]
ELSEWHERE_WEIGHTS = [1.0, 0.2, 0.1, 0.05, 0.02, 0.01]
SIMULATION_THRESHOLD = 0.7
# Feature caches saved before the revision was pinned name the model without it; they were
# computed with this revision, so they still count
SAME_MODEL_IDS = {
    "hf-hub:imageomics/bioclip-2@2957b322090f9cb17ae72c71981c7218a28d81e0": ["hf-hub:imageomics/bioclip-2"]
}
# The CNN's classes (cnn-training's labels.json), as bioclip2.py described them before classes.csv
CNN_CLASSES = {
    "albacore": "Thunnus alalunga (albacore)",
    "bigeye_tuna": "Thunnus obesus (bigeye tuna)",
    "black_sea_sprat": "Clupeonella cultriventris (black sea sprat)",
    "blue_marlin": "Makaira nigricans (blue marlin)",
    "escolar": "Lepidocybium flavobrunneum (escolar)",
    "gilt_head_bream": "Sparus aurata (gilt-head bream)",
    "great_barracuda": "Sphyraena barracuda (great barracuda)",
    "horse_mackerel": "Trachurus trachurus (horse mackerel)",
    "mahi_mahi": "Coryphaena hippurus (mahi-mahi)",
    "non_fish": "a scene with no fish",
    "oilfish": "Ruvettus pretiosus (oilfish)",
    "opah": "Lampris guttatus (opah)",
    "red_mullet": "Mullus barbatus (red mullet)",
    "red_sea_bream": "Pagrus major (red sea bream)",
    "sea_bass": "Dicentrarchus labrax (European sea bass)",
    "shark": "a shark",
    "shortbill_spearfish": "Tetrapturus angustirostris (shortbill spearfish)",
    "shrimp": "a shrimp",
    "skipjack_tuna": "Katsuwonus pelamis (skipjack tuna)",
    "striped_marlin": "Kajikia audax (striped marlin)",
    "striped_red_mullet": "Mullus surmuletus (striped red mullet)",
    "swordfish": "Xiphias gladius (swordfish)",
    "trout": "Oncorhynchus mykiss (rainbow trout)",
    "wahoo": "Acanthocybium solandri (wahoo)",
    "yellowfin_tuna": "Thunnus albacares (yellowfin tuna)",
    "largemouth_bass": "Micropterus salmoides (largemouth bass)",
}
# The iNaturalist species list; its classes are named as image-preprocessing names them
BETA_SPECIES_CSV = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "image-preprocessing", "beta_species.csv"
)


# -- HELPERS --------------------------------------------------
def class_descriptions():
    """Descriptions of the datasets' own labels: CNN_CLASSES, then "Lepomis macrochirus (bluegill)" for
    each beta_species.csv class, then classes.csv for any other label."""
    descriptions = dict(CNN_CLASSES)
    if os.path.exists(BETA_SPECIES_CSV):
        beta = pd.read_csv(BETA_SPECIES_CSV, dtype=str).fillna("")
        for row in beta.to_dict("records"):
            # The same class name image-preprocessing gives it (datasets._inat_class)
            label = row["existing_cnn_class"] or re.sub(r"[^a-z0-9]+", "_", row["common_name"].lower()).strip("_")
            descriptions.setdefault(label, f"{row['scientific_name']} ({row['common_name'].lower()})")
    for label, description in CLASSES.items():
        descriptions.setdefault(label, description)
    return descriptions


def app_class_of(labels, descriptions):
    """{dataset label: classes.csv class_key}, by key or else by scientific name; unmatched labels are left out."""
    table = pd.read_csv(CLASSES_CSV, dtype=str, keep_default_na=False)
    by_name = {name.lower(): key for key, name in zip(table["class_key"], table["scientific_name"]) if name}
    matched = {}
    for label in labels:
        name = descriptions.get(label, "").split(" (")[0].lower()
        if label in CLASSES:
            matched[label] = label
        elif name in by_name:
            matched[label] = by_name[name]
    return matched


@torch.no_grad()
def embed_texts(names, descriptions):
    tokens = tokenizer([PROMPT.format(descriptions[name]) for name in names]).to(DEVICE)
    features = model.encode_text(tokens)
    return features / features.norm(dim=-1, keepdim=True)


def load_image(path):
    return preprocess_val(Image.open(path).convert("RGB"))


@torch.no_grad()
def image_features(split_dir, paths, batch_size, cache_path):
    """Normalized image features, one row per path (relative to split_dir, so the cache survives moving
    the data folder). They don't depend on the classes, so they're cached next to the images:
    rerunning with other classes or descriptions only re-scores, in seconds."""
    cache = {}
    if os.path.exists(cache_path):
        saved = torch.load(cache_path)
        if saved["model"] in (MODEL_ID, *SAME_MODEL_IDS.get(MODEL_ID, [])):
            cache = dict(zip(saved["paths"], saved["features"]))
    missing = [path for path in paths if path not in cache]
    if missing:
        print(f"Encoding {len(missing)} images ({len(paths) - len(missing)} cached)")
        with ThreadPoolExecutor(8) as pool:
            for start in range(0, len(missing), batch_size):
                batch_paths = missing[start : start + batch_size]
                batch = torch.stack(
                    list(pool.map(lambda path: load_image(os.path.join(split_dir, path)), batch_paths))
                ).to(DEVICE)
                features = model.encode_image(batch)
                cache.update(zip(batch_paths, (features / features.norm(dim=-1, keepdim=True)).cpu()))
                print(f"\r{min(start + batch_size, len(missing))}/{len(missing)} images", end="", flush=True)
        print()
        torch.save({"model": MODEL_ID, "paths": list(cache), "features": torch.stack(list(cache.values()))}, cache_path)
    return torch.stack([cache[path] for path in paths])


@torch.no_grad()
def class_logits(features, text_features):
    """The model's scores for each class before the softmax, one row per image."""
    return (model.logit_scale.exp() * features.to(DEVICE) @ text_features.T).cpu()


def simulate_states(logits, labels, names):
    """One row per weight pair: accuracy, and coverage/accuracy at SIMULATION_THRESHOLD, for photos
    whose species is home, nearby or elsewhere in the state they're placed in. Each photo counts once
    per tier (averaged over the states where its species has that tier)."""
    table = CLASS_TABLE.loc[names].reset_index()
    # tier_of[s, c]: class c's tier for an angler in states[s], as an index into TIERS
    state_tiers = {state: [TIERS.index(t) for t in tiers(table, state)] for state in known_states(table)}
    states = list(state_tiers)
    tier_of = torch.tensor([state_tiers[state] for state in states])
    label_idx = torch.tensor([names.index(label) for label in labels])
    label_tier = tier_of[:, label_idx]  # states x photos

    rows = []
    for nearby in NEARBY_WEIGHTS:
        for elsewhere in [w for w in ELSEWHERE_WEIGHTS if w <= nearby]:
            log_w = torch.tensor([WEIGHTS["home"], nearby, elsewhere]).log()
            correct, answered = [], []
            for s in range(len(states)):
                confidence, predicted = (logits + log_w[tier_of[s]]).softmax(dim=-1).max(dim=-1)
                correct.append(predicted == label_idx)
                answered.append(confidence >= SIMULATION_THRESHOLD)
            correct, answered = torch.stack(correct).float(), torch.stack(answered).float()
            row = {"nearby_weight": nearby, "elsewhere_weight": elsewhere}
            for t, tier in enumerate(TIERS):
                mask = (label_tier == t).float()
                n = mask.sum(dim=0)
                photos = n > 0

                def per_photo(values):  # called only within this iteration
                    return (values * mask).sum(dim=0)[photos] / n[photos]  # noqa: B023

                row[f"{tier}_photos"] = int(photos.sum())
                row[f"{tier}_accuracy"] = float(per_photo(correct).mean())
                row[f"{tier}_answered"] = float(per_photo(answered).mean())
                row[f"{tier}_answered_right"] = float(per_photo(answered * correct).sum() / per_photo(answered).sum())
            rows.append(row)
    return pd.DataFrame(rows), states


def print_simulation(simulation, states):
    print(
        f"\nLocation simulation (each photo placed in each of {len(states)} states; "
        f"answered/right at >= {SIMULATION_THRESHOLD:.0%}). Current weights: "
        f"nearby {WEIGHTS['nearby']}, elsewhere {WEIGHTS['elsewhere']}"
    )
    counts = "   ".join(f"{tier}: {simulation[f'{tier}_photos'].iloc[0]} photos" for tier in TIERS)
    print(f"  {counts}")
    header = "  nearby  elsewhere |" + "|".join(f" {tier:^27s} " for tier in TIERS)
    print(header + "\n  " + " " * 18 + "|" + "|".join(f" {'acc':>7s} {'answered':>9s} {'right':>7s}  " for _ in TIERS))
    for row in simulation.to_dict("records"):
        cells = "|".join(
            f" {row[f'{t}_accuracy']:7.1%} {row[f'{t}_answered']:9.1%} {row[f'{t}_answered_right']:7.1%}  "
            for t in TIERS
        )
        print(f"  {row['nearby_weight']:6.2f} {row['elsewhere_weight']:10.2f} |{cells}")


def located_results(logits, images, labels, names, data_dir, locations_csv):
    """Each photo taken in a US state, scored with that state's tier weights (bioclip2.py --state) and
    with no location prior. One row per located photo."""
    manifest = pd.read_csv(os.path.join(data_dir, "manifest.csv"), dtype=str)
    obs_of = dict(zip(manifest.image_path.map(os.path.basename), manifest.group_id.str.replace("obs", "", regex=False)))
    locations = pd.read_csv(locations_csv, dtype=str, keep_default_na=False)
    state_of = dict(zip(locations.obs_id, locations.state))
    photo_states = [state_of.get(obs_of.get(os.path.basename(path), ""), "") for path in images]

    table = CLASS_TABLE.loc[names].reset_index()
    label_idx = torch.tensor([names.index(label) for label in labels])
    none_conf, none_pred = logits.softmax(dim=-1).max(dim=-1)
    rows = []
    for state in sorted({s for s in photo_states if s}):
        class_tiers = tiers(table, state)
        if class_tiers is None:
            continue
        rows_here = [i for i, s in enumerate(photo_states) if s == state]
        log_w = torch.tensor([math.log(WEIGHTS[t]) for t in class_tiers])
        conf, pred = (logits[rows_here] + log_w).softmax(dim=-1).max(dim=-1)
        for j, i in enumerate(rows_here):
            rows.append(
                {
                    "image": images[i],
                    "label": labels[i],
                    "state": state,
                    "tier": class_tiers[label_idx[i]],
                    "predicted": names[pred[j]],
                    "confidence": float(conf[j]),
                    "correct": bool(pred[j] == label_idx[i]),
                    "predicted_no_prior": names[none_pred[i]],
                    "confidence_no_prior": float(none_conf[i]),
                    "correct_no_prior": bool(none_pred[i] == label_idx[i]),
                }
            )
    return pd.DataFrame(rows), sum(1 for s in photo_states if not s)


def located_summary(located):
    """Accuracy and confident (>= SIMULATION_THRESHOLD) answers, with and without the prior, by tier."""
    out = []
    for tier, group in [("all", located)] + [(t, located[located.tier == t]) for t in TIERS]:
        if group.empty:
            continue
        row = {"tier": tier, "photos": len(group), "species": group.label.nunique()}
        for suffix, name in (("_no_prior", "no prior"), ("", "state prior")):
            answered = group[f"confidence{suffix}"] >= SIMULATION_THRESHOLD
            row[f"{name} accuracy"] = group[f"correct{suffix}"].mean()
            row[f"{name} answered"] = answered.mean()
            row[f"{name} right"] = group.loc[answered, f"correct{suffix}"].mean()
        out.append(row)
    return pd.DataFrame(out)


@torch.no_grad()
def predict(features, text_features):
    """Softmax probabilities over the classes, one row per image."""
    return class_logits(features, text_features).softmax(dim=-1)


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data_dir")
    parser.add_argument("--split", default="test")
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument(
        "--source",
        help="Only images from this source dataset (inaturalist, fishnet, "
        "large-scale-fish); every class is still offered to the model",
    )
    parser.add_argument(
        "--classes",
        choices=["dataset", "all"],
        default="dataset",
        help="Offer the dataset's own classes (default, comparable with the CNN) or all of "
        "classes.csv (the app's classes)",
    )
    parser.add_argument(
        "--simulate-states",
        action="store_true",
        help="With --classes all: score bioclip2.py --state's tier weights (see above)",
    )
    parser.add_argument(
        "--locations",
        nargs="?",
        const="",
        metavar="CSV",
        help="With --classes all: score each photo with its real state's tier weights, from "
        "inat_locations.py (default <data_dir>/observation_locations.csv)",
    )
    args = parser.parse_args()
    if (args.simulate_states or args.locations is not None) and args.classes != "all":
        parser.error("--simulate-states and --locations need --classes all")
    if args.locations == "":
        args.locations = os.path.join(args.data_dir, "observation_locations.csv")
    if args.locations and not os.path.exists(args.locations):
        parser.error(f"No {args.locations}: run inat_locations.py fetch, then assign")

    with open(os.path.join(args.data_dir, "labels.json")) as f:
        class_to_idx = json.load(f)["class_to_idx"]
    labels = sorted(class_to_idx, key=class_to_idx.get)
    descriptions = class_descriptions()
    missing = [label for label in labels if label not in descriptions]
    if missing:
        raise SystemExit(
            f"No BioCLIP description in CNN_CLASSES, beta_species.csv or classes.csv for: {', '.join(missing)}"
        )
    if args.classes == "all":
        class_of = app_class_of(labels, descriptions)
        unmatched = [label for label in labels if label not in class_of]
        if unmatched:
            print(f"Left out, not in classes.csv ({len(unmatched)}): {', '.join(unmatched)}")
        names, descriptions = list(CLASSES), CLASSES
    else:
        class_of = {label: label for label in labels}
        names = labels

    split_dir = os.path.join(args.data_dir, "images", args.split)
    # image-preprocessing names every file <source>__<id>.jpg
    images = [
        (os.path.join(split_dir, label, file), class_of[label])
        for label in labels
        if label in class_of and os.path.isdir(os.path.join(split_dir, label))
        for file in sorted(os.listdir(os.path.join(split_dir, label)))
        if not file.startswith(".") and (not args.source or file.startswith(f"{args.source}__"))
    ]
    if not images:
        raise SystemExit(f"No {args.split} images{f' from {args.source}' if args.source else ''} in {split_dir}")
    print(f"{len(images)} {args.split} images, {len(names)} classes, on {DEVICE}")

    features = image_features(
        split_dir,
        [os.path.relpath(path, split_dir) for path, _ in images],
        args.batch_size,
        os.path.join(args.data_dir, f"bioclip2_features_{args.split}.pt"),
    )
    logits = class_logits(features, embed_texts(names, descriptions))
    probs = logits.softmax(dim=-1)
    top = probs.topk(TOP_K, dim=-1)
    df = pd.DataFrame(
        {
            "image": [os.path.relpath(path, split_dir) for path, _ in images],
            "label": [label for _, label in images],
            "predicted": [names[i] for i in top.indices[:, 0].tolist()],
            "confidence": top.values[:, 0].tolist(),
            "top_k": ["|".join(names[i] for i in row) for row in top.indices.tolist()],
        }
    )
    df["correct"] = df["label"] == df["predicted"]
    df["correct_top_k"] = [label in top_k.split("|") for label, top_k in zip(df["label"], df["top_k"])]

    per_class = df.groupby("label").agg(
        images=("correct", "size"),
        accuracy=("correct", "mean"),
        top_k_accuracy=("correct_top_k", "mean"),
        most_predicted=("predicted", lambda s: s.value_counts().index[0]),
    )
    per_class = per_class.sort_values("accuracy")
    confusions = df[~df["correct"]].groupby(["label", "predicted"]).size().sort_values(ascending=False).head(10)
    thresholds = [
        {
            "threshold": t,
            "coverage": float((df["confidence"] >= t).mean()),
            "accuracy": float(df.loc[df["confidence"] >= t, "correct"].mean()),
        }
        for t in THRESHOLDS
        if (df["confidence"] >= t).any()
    ]
    summary = {
        "model": MODEL_ID,
        "prompt": PROMPT,
        "data_dir": args.data_dir,
        "split": args.split,
        "source": args.source or "all",
        "images": len(df),
        "classes": len(names),
        "classes_offered": args.classes,
        "descriptions": {name: descriptions[name] for name in sorted(set(df["label"]) | set(df["predicted"]))},
        "accuracy": float(df["correct"].mean()),
        f"top_{TOP_K}_accuracy": float(df["correct_top_k"].mean()),
        "macro_accuracy": float(per_class["accuracy"].mean()),
        "thresholds": thresholds,
        "top_confusions": [{"label": label, "predicted": p, "images": int(n)} for (label, p), n in confusions.items()],
    }

    out_name = (
        os.path.basename(os.path.normpath(args.data_dir))
        + (f"_{args.source}" if args.source else "")
        + ("_all_classes" if args.classes == "all" else "")
    )
    out_dir = os.path.join("results", out_name)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    per_class.to_csv(os.path.join(out_dir, "per_class.csv"))
    df.to_csv(os.path.join(out_dir, "predictions.csv"), index=False)

    print(
        f"Accuracy: {summary['accuracy']:.1%}   top-{TOP_K}: {summary[f'top_{TOP_K}_accuracy']:.1%}   "
        f"macro (mean per class): {summary['macro_accuracy']:.1%}"
    )
    print("\nPer class:\n" + per_class.to_string(float_format="{:.1%}".format))
    print("\nMost common mistakes:\n" + confusions.to_string())
    print("\nIf the app only names a species above a confidence cutoff:")
    for row in thresholds:
        print(
            f"  >= {row['threshold']:.0%}: answers {row['coverage']:.1%} of photos, {row['accuracy']:.1%} of them right"
        )
    if args.simulate_states:
        simulation, states = simulate_states(logits, [label for _, label in images], names)
        simulation.to_csv(os.path.join(out_dir, "location_simulation.csv"), index=False)
        print_simulation(simulation, states)
    if args.locations:
        located, unlocated = located_results(
            logits, list(df["image"]), list(df["label"]), names, args.data_dir, args.locations
        )
        located.to_csv(os.path.join(out_dir, "located_predictions.csv"), index=False)
        table = located_summary(located)
        table.to_csv(os.path.join(out_dir, "located_summary.csv"), index=False)
        summary["located"] = table.to_dict("records")
        with open(os.path.join(out_dir, "summary.json"), "w") as f:
            json.dump(summary, f, indent=2)
        print(
            f"\nPhotos at their real location ({len(located)} in {located.state.nunique()} states; {unlocated} "
            f"outside the US or without coordinates left out), by the true species' tier there. "
            f"answered/right at >= {SIMULATION_THRESHOLD:.0%}:"
        )
        print(table.to_string(index=False, float_format=lambda x: f"{x:.1%}"))
        print("\nPhotos per state: " + ", ".join(f"{s} {n}" for s, n in located.state.value_counts().head(15).items()))
    print(f"\nWrote {out_dir}/")


if __name__ == "__main__":
    main()
