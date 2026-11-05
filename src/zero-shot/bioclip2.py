#!/usr/bin/env python
"""Zero-shot fish species classification with BioCLIP 2.

Usage:
    uv run python bioclip2.py path/to/fish.jpg [--top-k 3]
"""

# -- IMPORTS ----------------------------------------------
import argparse
import open_clip
import torch
from PIL import Image

# -- CONFIG -----------------------------------------------
DEVICE = "mps" if torch.backends.mps.is_available() else "cpu"
MODEL_ID = 'hf-hub:imageomics/bioclip-2'
PROMPT = "a photo of {}."

model, preprocess_train, preprocess_val = open_clip.create_model_and_transforms(MODEL_ID)
tokenizer = open_clip.get_tokenizer(MODEL_ID)
model = model.to(DEVICE).eval()         # .eval() --> prediction mode

# Keys match cnn-training's labels.json; values are what the model reads.
CLASSES = {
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
    # Not in the CNN's classes: zero-shot covers it with no training data.
    "largemouth_bass": "Micropterus salmoides (largemouth bass)",
}

# -- HELPERS --------------------------------------------------
# @torch.no_grad() --> tell pytorch not to track gradients (they are only needed for training)
## convert prompt into a vector and normalize
@torch.no_grad()
def embed_classes():
    tokens = tokenizer([PROMPT.format(desc) for desc in CLASSES.values()]).to(DEVICE)
    text_features = model.encode_text(tokens)
    return text_features / text_features.norm(dim=-1, keepdim=True)

@torch.no_grad()
def classify(image_path, text_features, top_k=3):
    image = preprocess_val(Image.open(image_path).convert("RGB")).unsqueeze(0).to(DEVICE) # load color images
    image_features = model.encode_image(image)
    image_features = image_features / image_features.norm(dim=-1, keepdim=True)
    logits = model.logit_scale.exp() * image_features @ text_features.T # compare image embeddings w class embeddings (cosine similarities)
    probs = logits.softmax(dim=-1).squeeze(0).cpu()
    top = probs.topk(top_k)
    names = list(CLASSES)
    return [(names[i], float(p)) for p, i in zip(top.values, top.indices)]

# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()

    text_features = embed_classes()
    for species, confidence in classify(args.image, text_features, args.top_k):
        print(f"{species:22s} {confidence:.1%}")


if __name__ == "__main__":
    main()