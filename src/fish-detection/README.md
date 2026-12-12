# Fish Detection (auto-crop)

Trains a small single-class detector ("fish") that finds the fish in a user's
photo, so the app can offer to crop the scene (boat deck, person holding the
fish) down to the fish before classifying it. The trained model is served by
[`detector-service`](../detector-service/README.md): the frontend calls
api-service's `/detect`, shows the proposed crop, and asks the angler to
confirm it. See the [root README](../../README.md) for how the services fit
together.

## How it works

1. `prepare_data.py` converts the raw FishNet labels (downloaded by
   [`image-preprocessing`](../image-preprocessing/README.md) into its
   `data/raw/fishnet/`) into a YOLO dataset in `data/yolo/`: every species
   collapses to one `fish` class, Human / No fish / Water boxes are dropped,
   and frames without fish stay in as negatives. One camera sequence in 10
   goes to val, so near-identical frames never span train/val. Images are
   symlinked, so this costs no extra disk.
2. `pseudo_label.py` adds angler-style photos. FishNet is all overhead
   longline-deck footage, and a detector trained on it alone failed on
   handheld catch photos (confidence ~0.00–0.16: it cropped pockets and hands,
   or cut the fish). iNaturalist photos are that style but have no boxes, so an
   open-vocabulary detector (YOLO-World, `yolov8x-worldv2.pt`, prompted with
   "fish") labels them once, offline. Boxes at confidence ≥ 0.35 (`--conf`)
   become training labels; photos with no confident box are dropped rather
   than kept as negatives. Photos the fish fills edge to edge get a second pass
   on a padded canvas so the box isn't clipped.
3. `train.py` fine-tunes a pretrained nano YOLO (`yolo11n.pt`, ~2.6M params)
   on the combined dataset (~36k FishNet frames + ~25k pseudo-labeled
   iNaturalist photos), reports mAP on the mixed val split, and exports a
   fixed 640x640 ONNX model, which `detector-service` runs on CPU with
   onnxruntime.

## Reproduce a training run

Prerequisites:

- **Data:** the raw FishNet frames from `image-preprocessing`'s download step,
  and a folder of iNaturalist photos (for example
  `src/image-preprocessing/data/raw/inaturalist/images/`, written by its
  `--dataset inaturalist --download`).
- **W&B key:** `secrets/wandb.txt` in the `secrets` folder next to the repo
  folder (the default `WANDB_SECRETS=../../../secrets/wandb.txt`, relative to
  this folder), or `WANDB_API_KEY`. Without either, training runs untracked;
  `WANDB_MODE=offline` logs locally to sync later.
- **GCS access** (only for `--upload`): Application Default Credentials or
  `GOOGLE_APPLICATION_CREDENTIALS` pointing at `data-service-account.json`.
- A GPU is strongly recommended. Training runs locally (`--device mps` on a
  Mac, `0` on CUDA) or on the project's GCP VM.

From `src/fish-detection`, build the YOLO dataset. The `--raw` default
(`../../image-preprocessing/...`) predates the move into `src/`, so pass the
path:

```sh
uv run python prepare_data.py --raw ../image-preprocessing/data/raw/fishnet
```

Pseudo-label the angler photos (downloads the YOLO-World weights on first use):

```sh
uv run python pseudo_label.py --images ../image-preprocessing/data/raw/inaturalist/images --out data/yolo
```

Smoke test (a few minutes):

```sh
uv run python train.py --epochs 1 --fraction 0.02
```

Full training (~2 h on an L4; the default is `--epochs 50`, the deployed run used 35):

```sh
uv run python train.py --epochs 35 --upload
```

`--resume` continues the newest interrupted run (e.g. after a spot VM
preemption). Other flags: `--data` (default `data/yolo/fish.yaml`), `--model`,
`--imgsz` (640), `--batch` (16), `--device`.

Where results go:

- **Locally:** `runs/fish_<timestamp>/` (`weights/best.pt`, `best.onnx`,
  `metrics.json`, Ultralytics plots).
- **W&B:** entity `amanjon-poisson`, project `ac215-poisson`
  (`WANDB_ENTITY` / `WANDB_PROJECT`), job type `detector-training`, tag
  `fish-detector`: per-epoch losses and mAP, plus the final val metrics and
  the GCS path in the run summary.
- **GCS** (with `--upload`): `best.pt`, `best.onnx` and `metrics.json` in
  `gs://poisson-app/models/fish-detector/run_<timestamp>/`. The script prints
  the command that registers it as a new `fish-detector` version in the
  Vertex AI Model Registry, which is what the GKE deployment serves (see
  [src/deployment](../deployment/README.md#model-versions)).

The two runs below predate W&B logging in `train.py`; `wandb_backfill.py`
recreated them in W&B from their GCS metrics and console log.

## Vertex AI pipeline

`vertex_pipeline.py` runs the whole workflow above as one managed DAG on
Vertex AI Pipelines — FishNet prep → iNaturalist pseudo-labeling → training →
evaluation → publishing, only if the run meets the thresholds — with the growing YOLO dataset passed between steps as artifacts in
`gs://poisson-app/vertex-pipelines/`. The FishNet step fetches frames straight
from the dataset's public zip with HTTP range requests, so no raw data has to be
staged anywhere first.

```sh
# once: the image every step runs in (ultralytics base + this folder's scripts)
gcloud builds submit . --tag us-central1-docker.pkg.dev/ac215-poisson/poisson/fish-detection-pipeline:latest \
    --project ac215-poisson --region us-central1

uv run --group vertex python vertex_pipeline.py --submit --smoke   # small CPU proof run (~400 frames, 1 epoch)
ACCELERATOR=NVIDIA_TESLA_T4 uv run --group vertex python vertex_pipeline.py --submit --publish  # real training
```

Runs appear under Vertex AI → Pipelines (us-central1) with per-step logs,
artifacts and the eval metrics (mAP50, mAP50-95, precision, recall, and
`meets_thresholds`). The train step logs to the same W&B project as everywhere
else when the `wandb-api-key` secret exists in Secret Manager.

**Validation.** `evaluate_detector` checks the trained weights against the
detector's minimums in `src/deployment/model_thresholds.json` (read when the
pipeline is compiled). With `--publish`, the `publish_detector` step uploads
the weights to `gs://poisson-app/models/fish-detector/run_<ts>/` only if they
meet them; a run below them is never uploaded, and the pipeline graph shows the
skipped step. Uploaded weights are still inert until registered and promoted
(`src/deployment/scripts/models.sh`), and promotion also compares them with the
production version. Metrics and thresholds:
[docs/model-validation.md](../../docs/model-validation.md). (`train.py
--upload`, outside the pipeline, still uploads without checking; the promotion
gate applies to those runs too.)

**Automated.** The publish step also writes `data.json` (how many FishNet
frames and iNaturalist photos trained the run) and notifies GitHub, which starts
the Promote model workflow: register, gate against production, promote, deploy
(`--no-notify` to skip). The Retrain workflow submits this pipeline when the
training code changes on `main`, or when the weekly check finds 20% more
training photos than the production run used; `src/deployment/scripts/retrain.sh`
builds the image (tagged by a hash of what goes into it) and submits.
[docs/ml-pipeline.md](../../docs/ml-pipeline.md) has the whole flow.

## Serving

`detector-service` (port 8004) is on by default and serves
`models/fish-detector/run_1794104166/best.onnx`. On GKE, it serves the
`fish-detector` version marked `production` in the Vertex AI Model Registry
(register and promote a new run with `src/deployment/scripts/models.sh`);
elsewhere, set `DETECTOR_MODEL` to the run's `best.onnx`; `DETECTOR_ENABLED=false` turns the
feature off. It returns every fish box above `DETECTOR_CONF` (0.30), with
duplicates merged (NMS) and at most `DETECTOR_MAX_BOXES` (5), most confident
first, each expanded by `DETECTOR_MARGIN` (0.15) on each side because FishNet
boxes are loose. Details are in its [README](../detector-service/README.md).

`cnn-deploy` has its own copy of the detector for server-side cropping on its
`/predict`, off unless its `DETECTOR_MODEL` is set (`CNN_DETECTOR_MODEL` in
the root `docker-compose.yml`).

## Results

- FishNet only (`run_1794008496`): mAP50 0.91 on held-out FishNet sequences,
  but near-useless on handheld angler photos (the domain gap above).
- FishNet + iNaturalist pseudo-labels (`run_1794104166`, deployed): mAP50
  0.92, precision 0.90, recall 0.85 on the mixed val split; the previously
  failing angler photos now detect at 0.87–0.94 confidence, and deck-frame
  performance is preserved.
