# Fish Detection

Trains a small single-class ("fish") detector that finds the fish in a user's photo, so the app can offer to crop a scene (boat deck, person holding the fish) down to the fish before classifying it. The trained model is served by [`detector-service`](../detector-service/README.md): the frontend calls api-service's `/detect`, shows the proposed crop, and asks the angler to confirm it.

## What it does

1. **`prepare_data.py`** converts the raw FishNet labels (downloaded by [`image-preprocessing`](../image-preprocessing/README.md) into its `data/raw/fishnet/`) into a YOLO dataset in `data/yolo/`. Every species collapses to one `fish` class, Human / No fish / Water boxes are dropped, and frames without fish stay in as negatives. One camera sequence in 10 goes to val, so near-identical frames never span train and val. Images are symlinked, so this costs no extra disk.
2. **`pseudo_label.py`** adds angler-style photos. FishNet is all overhead longline-deck footage, and a detector trained on it alone fails on handheld catch photos (confidence ~0.00–0.16: it cropped pockets and hands, or cut the fish). iNaturalist photos are that style but have no boxes, so an open-vocabulary detector (YOLO-World, `yolov8x-worldv2.pt`, prompted with "fish") labels them once, offline. Boxes at confidence >= 0.35 (`--conf`) become labels; photos with no confident box are dropped. Photos the fish fills edge to edge get a second pass on a padded canvas so the box isn't clipped.
3. **`train.py`** fine-tunes a pretrained nano YOLO (`yolo11n.pt`, ~2.6M parameters) on the combined dataset (~36k FishNet frames + ~25k pseudo-labeled iNaturalist photos), reports mAP on the mixed val split, and exports a fixed 640x640 ONNX model, which `detector-service` runs on CPU with onnxruntime.

## Running a training run

Prerequisites:

- **Data:** the raw FishNet frames from `image-preprocessing`'s download step, and a folder of iNaturalist photos (for example `src/image-preprocessing/data/raw/inaturalist/images/`, written by its `--dataset inaturalist --download`).
- **W&B key:** `wandb.txt` in the `secrets` folder next to the repo folder (`WANDB_SECRETS`, default `../../../secrets/wandb.txt`), or `WANDB_API_KEY`. Without either, training runs untracked; `WANDB_MODE=offline` logs locally to sync later.
- **GCS access** (only for `--upload`): Application Default Credentials or `GOOGLE_APPLICATION_CREDENTIALS` pointing at `data-service-account.json`.
- A GPU is strongly recommended (`--device mps` on a Mac, `0` on CUDA, or the project's GCP VM).

From `src/fish-detection` (pass `--raw`: its default path doesn't match the repo layout):

```sh
uv run python prepare_data.py --raw ../image-preprocessing/data/raw/fishnet
uv run python pseudo_label.py --images ../image-preprocessing/data/raw/inaturalist/images --out data/yolo   # downloads YOLO-World on first use
uv run python train.py --epochs 1 --fraction 0.02    # smoke test, a few minutes
uv run python train.py --epochs 35 --upload          # full run, ~2 h on an L4 (default --epochs 50; the deployed run used 35)
```

`--resume` continues the newest interrupted run (e.g. after a spot VM preemption). Other flags: `--data` (default `data/yolo/fish.yaml`), `--model`, `--imgsz` (640), `--batch` (16), `--device`.

Where results go:

- **Locally:** `runs/fish_<timestamp>/` (`weights/best.pt`, `best.onnx`, `metrics.json`, Ultralytics plots).
- **W&B:** entity `amanjon-poisson`, project `ac215-poisson` (`WANDB_ENTITY` / `WANDB_PROJECT`), job type `detector-training`, tag `fish-detector`: per-epoch losses and mAP, final val metrics and the GCS path. The two runs in [Results](#results) were recreated in W&B from their GCS metrics and console logs by `wandb_backfill.py`.
- **GCS** (with `--upload`): `best.pt`, `best.onnx` and `metrics.json` in `gs://poisson-app/models/fish-detector/run_<timestamp>/`. The script prints the command that registers it as a new `fish-detector` version in the Vertex AI Model Registry, which the GKE deployment serves (see [src/deployment](../deployment/README.md#model-versions)). `train.py --upload` does not check the deployment thresholds; the promotion gate still applies.

## Vertex AI pipeline

`vertex_pipeline.py` runs the same workflow as one DAG on Vertex AI Pipelines: FishNet prep → iNaturalist pseudo-labeling → training → evaluation → publishing (only if the run meets the thresholds). The YOLO dataset is passed between steps as artifacts in `gs://poisson-app/vertex-pipelines/`. The FishNet step fetches frames straight from the dataset's public zip with HTTP range requests, so no raw data has to be staged first.

```sh
# once: the image every step runs in (ultralytics base + this folder's scripts)
gcloud builds submit . --tag us-central1-docker.pkg.dev/ac215-poisson/poisson/fish-detection-pipeline:latest \
    --project ac215-poisson --region us-central1

uv run --group vertex python vertex_pipeline.py --submit --smoke   # small CPU proof run (~400 frames, 1 epoch)
ACCELERATOR=NVIDIA_TESLA_T4 uv run --group vertex python vertex_pipeline.py --submit --publish  # real training
```

Runs appear under Vertex AI → Pipelines (us-central1) with per-step logs, artifacts and eval metrics (mAP50, mAP50-95, precision, recall, `meets_thresholds`). The train step logs to the same W&B project when the `wandb-api-key` secret exists in Secret Manager.

- **Validation.** `evaluate_detector` checks the weights against the detector's minimums in `src/deployment/model_thresholds.json` (read when the pipeline is compiled). With `--publish`, `publish_detector` uploads the weights to `gs://poisson-app/models/fish-detector/run_<ts>/` only if they meet them; otherwise the step is skipped. Uploaded weights are inert until registered and promoted (`src/deployment/scripts/models.sh`), and promotion also compares them with production. Metrics and thresholds: [docs/model-validation.md](../../docs/model-validation.md).
- **Automation.** The publish step writes `data.json` (how many FishNet frames and iNaturalist photos trained the run) and notifies GitHub, which starts the Promote model workflow: register, gate against production, promote, deploy (`--no-notify` skips this). The Retrain workflow submits the pipeline when the training code changes on `main`, or when the weekly check finds 20% more training photos than the production run used; `src/deployment/scripts/retrain.sh` builds the image (tagged by a hash of its inputs) and submits. The whole flow: [docs/ml-pipeline.md](../../docs/ml-pipeline.md).

## Serving

`detector-service` (port 8004) is on by default and serves `models/fish-detector/run_1794104166/best.onnx`; on GKE it serves the `fish-detector` version marked `production` in the Model Registry. Elsewhere, set `DETECTOR_MODEL` to a run's `best.onnx`, or `DETECTOR_ENABLED=false` to turn the feature off. Thresholds, NMS and box margins are documented in its [README](../detector-service/README.md).

`cnn-deploy` has its own copy of the detector for server-side cropping on its `/predict`, off unless its `DETECTOR_MODEL` is set (`CNN_DETECTOR_MODEL` in the root `docker-compose.yml`).

## Results

| Run | Training data | Val metrics | Notes |
|---|---|---|---|
| `run_1794008496` | FishNet only | mAP50 0.91 on held-out FishNet sequences | Near-useless on handheld angler photos (the domain gap above) |
| `run_1794104166` (deployed) | FishNet + iNaturalist pseudo-labels | mAP50 0.92, precision 0.90, recall 0.85 on the mixed val split | Angler photos that failed with the FishNet-only model detect at 0.87–0.94 confidence; deck-frame performance is preserved |
