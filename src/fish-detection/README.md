# Fish Detection (auto-crop)

Trains a tiny single-class detector ("fish") that finds the fish in a user's
photo so the app can crop the scene (boat deck, person holding the fish) down
to just the fish before classifying it. In the app this powers the confirm-crop
step: after a photo is uploaded, the frontend calls `/detect`, shows the
proposed crop, and — if the angler accepts — sends the cropped photo to the
classifier instead of the full one.

**This is opt-in end to end.** The detector only loads when the serving
container's `DETECTOR_MODEL` env var is set; `/detect` reports
`enabled: false` otherwise and the app falls back to classifying the full
photo. Turning the feature on is a config change; turning it off again is too.

## How it works

1. `prepare_data.py` converts the raw FishNet labels (already downloaded by
   `image-preprocessing` into `data/raw/fishnet/`) into a YOLO dataset:
   every species collapses to one `fish` class, Human / No fish / Water boxes
   are dropped, and frames without fish stay in as negatives. Splits are by
   camera sequence, so near-identical frames never span train/val. Images are
   symlinked, so this costs no extra disk.
2. `pseudo_label.py` adds angler-style photos. FishNet is all overhead
   longline-deck footage, and a detector trained on it alone failed on
   handheld catch photos (confidence ~0.00–0.16: it cropped pockets and hands,
   or cut the fish). iNaturalist photos are exactly that style but have no
   bounding boxes, so a large zero-shot open-vocabulary detector (YOLO-World,
   prompted with "fish") labels them once, offline. Detections at
   confidence ≥ 0.35 become training boxes; photos where it finds nothing are
   dropped rather than kept as negatives (the fish is usually there, just
   missed). Photos the fish fills edge to edge get a second pass on a padded
   canvas so the box isn't clipped.
3. `train.py` fine-tunes a pretrained nano YOLO (`yolo11n.pt`, ~2.6M params)
   on the combined dataset (~36k FishNet frames + ~25k pseudo-labeled
   iNaturalist photos), reports mAP on the mixed val split, and exports ONNX.
   The ONNX model is served on CPU via onnxruntime — no torch in the serving
   image.
4. At serving time, `/detect` returns the most confident fish box, expanded by
   `DETECTOR_MARGIN` (FishNet boxes are loose, so training crops include
   context). The frontend crops client-side with that box, so the confirmed
   crop goes to whichever classifier the app is running. If no detection
   clears `DETECTOR_CONF`, the full photo is classified — identical to the
   feature being off.

## Usage

```sh
cd src/fish-detection

# 1. Build the YOLO dataset (needs image-preprocessing's raw fishnet data)
uv run python prepare_data.py

# 2. Pseudo-label angler-style photos (one-off; downloads YOLO-World weights)
uv run python pseudo_label.py --images <dir of iNaturalist photos> --out data/yolo

# 3. Smoke test (a few minutes; --device mps on a Mac, 0 on CUDA)
uv run python train.py --epochs 1 --fraction 0.02

# 4. Real training (GPU strongly recommended; ~2 h on an L4)
uv run python train.py --epochs 35 --upload
```

`--upload` pushes `best.pt`, `best.onnx` and `metrics.json` to
`gs://poisson-app/models/fish-detector/run_<ts>/` and prints the
`DETECTOR_MODEL` value. The upload is inert: nothing loads these weights until
the serving container is started with that env var.

Training logs to the `ac215-poisson` Weights & Biases project (same as
cnn-training) when a key is available — `WANDB_API_KEY` or
`secrets/wandb.txt`; without one, training runs untracked. The two runs below
predate this and were recreated in W&B by `wandb_backfill.py` from their GCS
metrics and console logs.

## Serving

The trained detector is served by [`detector-service`](../detector-service/),
a small onnxruntime container in the default compose stack (it powers the
app's confirm-crop step; `DETECTOR_ENABLED=false docker compose up` turns it
off). `cnn-deploy` also has a built-in copy for server-side cropping on its
own `/predict` (off unless its `DETECTOR_MODEL` env is set). Both read:

```sh
DETECTOR_MODEL=models/fish-detector/run_<ts>/best.onnx  # blob in the bucket (or a local path)
DETECTOR_CONF=0.30     # below this, report no fish / classify the whole image
DETECTOR_MARGIN=0.15   # box expansion on each side
```

## Results

- Trained on FishNet only (run_1794008496): mAP50 0.91 on held-out FishNet
  sequences, but near-useless on handheld angler photos (the domain gap above).
- Trained on FishNet + iNaturalist pseudo-labels (run_1794104166): mAP50 0.92,
  precision 0.90, recall 0.85 on the mixed val split; the previously failing
  angler photos now detect at 0.87–0.94 confidence, and deck-frame performance
  is preserved.
