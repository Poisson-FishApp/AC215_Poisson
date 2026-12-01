#!/usr/bin/env python
"""Zero-shot fish species classification with BioCLIP 2.

The classes are those in classes.csv (from build_classes.py and gbif_pools.py): the species the RAG
knows about, keyed by the same class_key, and the species GBIF records near anglers. The top
answer's rag_keys go to `python cli.py --chat --species ...`.

With --state, classes unlikely in the angler's state count for less (regions.py): home (recorded or
regulated in the state) at full weight, the neighbours' species at --nearby-weight, the rest at
--elsewhere-weight. Nothing is removed, so a clear photo of a rare visitor can still win.

Usage:
    uv run python bioclip2.py path/to/fish.jpg [--top-k 3] [--state Texas]
"""

# -- IMPORTS ----------------------------------------------
import argparse
import os

import open_clip
import pandas as pd
import torch
from model_store import model_name
from PIL import Image
from regions import WEIGHTS, log_weights, split, states, tiers

# -- CONFIG -----------------------------------------------
# An NVIDIA GPU (the GCP VM), the Mac's GPU (uv run, not Docker), or the CPU
DEVICE = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
PROMPT = "a photo of {}."
CLASSES_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "classes.csv")

# The pinned weights from the bucket (model_store.py), not whatever Hugging Face has today
model, preprocess_train, preprocess_val = open_clip.create_model_and_transforms(model_name())
tokenizer = open_clip.get_tokenizer(model_name())
model = model.to(DEVICE).eval()  # .eval() --> prediction mode

# class_key -> what the model reads ("Sciaenops ocellatus"), and the rest of each row
CLASS_TABLE = pd.read_csv(CLASSES_CSV, dtype=str, keep_default_na=False).set_index("class_key")
CLASSES = CLASS_TABLE["description"].to_dict()


# -- HELPERS --------------------------------------------------
# @torch.no_grad() --> tell pytorch not to track gradients (they are only needed for training)
## convert prompt into a vector and normalize
@torch.no_grad()
def embed_classes():
    tokens = tokenizer([PROMPT.format(desc) for desc in CLASSES.values()]).to(DEVICE)
    text_features = model.encode_text(tokens)
    return text_features / text_features.norm(dim=-1, keepdim=True)


def class_tiers(state):
    """Each class's tier for an angler in state, or None (no location prior) for an unknown state."""
    return tiers(CLASS_TABLE.reset_index(), state)


@torch.no_grad()
def classify(image_path, text_features, top_k=3, tier_of=None, weights=WEIGHTS):
    image = preprocess_val(Image.open(image_path).convert("RGB")).unsqueeze(0).to(DEVICE)  # load color images
    image_features = model.encode_image(image)
    image_features = image_features / image_features.norm(dim=-1, keepdim=True)
    logits = (
        model.logit_scale.exp() * image_features @ text_features.T
    )  # compare image embeddings w class embeddings (cosine similarities)
    if tier_of is not None:
        # = multiplying each class's probability by its tier's weight, then renormalising
        logits = logits + torch.tensor(log_weights(tier_of, weights), device=DEVICE)
    probs = logits.softmax(dim=-1).squeeze(0).cpu()
    top = probs.topk(top_k)
    names = list(CLASSES)
    return [(names[i], float(p)) for p, i in zip(top.values, top.indices)]


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--state", help='The angler\'s state, by name ("New York")')
    parser.add_argument("--nearby-weight", type=float, default=WEIGHTS["nearby"])
    parser.add_argument("--elsewhere-weight", type=float, default=WEIGHTS["elsewhere"])
    args = parser.parse_args()

    tier_of = None
    if args.state:
        tier_of = class_tiers(args.state)
        if tier_of is None:
            print(
                f"No location data for {args.state!r}: classifying without a location prior.\n"
                f"States: {', '.join(states(CLASS_TABLE))}\n"
            )
    weights = {"home": 1.0, "nearby": args.nearby_weight, "elsewhere": args.elsewhere_weight}
    tier_by_class = dict(zip(CLASSES, tier_of)) if tier_of else {}

    text_features = embed_classes()
    top = classify(args.image, text_features, args.top_k, tier_of, weights)
    for species, confidence in top:
        print(
            f"{species:32s} {CLASS_TABLE.at[species, 'common_name']:32s} {confidence:6.1%}  "
            f"{tier_by_class.get(species, '')}"
        )

    best = top[0][0]
    if tier_by_class.get(best, "home") != "home":
        home = split(CLASS_TABLE.at[best, "home_states"])
        regulated = split(CLASS_TABLE.at[best, "states"])
        print(f"\nNot usually found in {args.state}; usually found in: {', '.join(home) or 'no state'}")
        print(f"Regulated in: {', '.join(regulated) or 'no state we have documents for'}")
    rag_keys = CLASS_TABLE.at[best, "rag_keys"]
    print(f"\nRAG species: {rag_keys.replace('|', ' ') or '(none)'}")


if __name__ == "__main__":
    main()
