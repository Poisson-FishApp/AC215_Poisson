# Fish Detection (auto-crop)

Trains a tiny single-class detector ("fish") so `cnn-deploy` can crop a user's
photo to just the fish before classifying it. The classifier was trained on
crops and close-ups, so handing it a tight crop instead of a whole scene (boat
deck, person holding the fish) matches its training distribution and improves
species accuracy.

**This is opt-in end to end.** Nothing in `cnn-training` changes, and
`cnn-deploy` behaves exactly as before unless its `DETECTOR_MODEL` env var is
set. Turning the feature on is a config change; turning it off again is too.

## How it works

1. `prepare_data.py` converts the raw FishNet labels (already downloaded by
   `image-preprocessing` into `data/raw/fishnet/`) into a YOLO dataset:
   every species collapses to one `fish` class, Human / No fish / Water boxes
   are dropped, and frames without fish stay in as negatives. Splits are by
   camera sequence, so near-identical frames never span train/val. Images are
   symlinked, so this costs no extra disk.
2. `train.py` fine-tunes a pretrained nano YOLO (`yolo11n.pt`, ~2.6M params) on
   those boxes, reports mAP on the val split, and exports ONNX. The ONNX model
   runs in `cnn-deploy` on CPU via onnxruntime — no torch in the serving image.
3. In `cnn-deploy`, when `DETECTOR_MODEL` is set, `/predict` finds the most
   confident fish, expands the box by `DETECTOR_MARGIN` (FishNet boxes are
   loose, so training crops include context), crops, and classifies the crop.
   If no detection clears `DETECTOR_CONF`, it classifies the whole image —
   identical to today's behavior. The response gains a `detection` field with
   the box so the frontend can show what was cropped.

## Usage

```sh
cd src/fish-detection

# 1. Build the YOLO dataset (needs image-preprocessing's raw fishnet data)
uv run python prepare_data.py

# 2. Smoke test (a few minutes; --device mps on a Mac, 0 on CUDA)
uv run python train.py --epochs 1 --fraction 0.02

# 3. Real training (GPU strongly recommended; ~1-2 h on a T4/Colab)
uv run python train.py --epochs 50 --upload
```

`--upload` pushes `best.pt`, `best.onnx` and `metrics.json` to
`gs://poisson-app/models/fish-detector/run_<ts>/` and prints the
`DETECTOR_MODEL` value. The upload is inert: nothing loads these weights until
`cnn-deploy` is started with that env var.

## Enabling in cnn-deploy

```sh
DETECTOR_MODEL=models/fish-detector/run_<ts>/best.onnx  # blob in the bucket (or a local path)
DETECTOR_CONF=0.30     # below this, fall back to classifying the whole image
DETECTOR_MARGIN=0.15   # box expansion on each side
```

## Evaluating before merge

- Detector quality: `train.py` prints precision/recall/mAP50 on held-out
  FishNet sequences (also saved to `metrics.json`).
- End-to-end: compare `/predict` top-1 on the same test photos with
  `DETECTOR_MODEL` unset vs set. User-style photos (handheld, fish + person)
  are the interesting cases; FishNet raw frames give a labelled sanity check.

## Known limitation

All training frames are overhead longline-deck footage. If the detector
underperforms on handheld user photos, pseudo-label a few thousand iNaturalist
photos (`image-preprocessing/data/raw/inaturalist/images/`) with a large
zero-shot detector once, add them to the YOLO dataset, and retrain.
