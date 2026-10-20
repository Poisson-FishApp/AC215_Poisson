# CNN Training for Fish Species Classification

Fine-tunes MobileNetV2 (ImageNet weights) on the combined dataset built by [`image-preprocessing`](../image-preprocessing/README.md), logs runs to Weights & Biases, and uploads the trained models to `gs://poisson-app/models/` for [`cnn-deploy`](../cnn-deploy/README.md) to serve.

## 0. What It Does

1. **Mounts the dataset** from `gs://poisson-app/combined` at `/mnt/data` with gcsfuse (read-only).
2. **Builds `tf.data` pipelines** for the train/val/test splits. Images are decoded as RGB JPEG, padded (not stretched) to 224x224 with `resize_with_pad`, and divided by 255.
3. **Trains in two phases** (`--phase`):
   - **`head_only`**: the MobileNetV2 base is frozen; only the new head (global average pooling -> Dense 128 ReLU -> Dense softmax) trains.
   - **`finetuning`**: the top `--unfreeze-last` layers of the base are unfrozen (BatchNorm layers stay frozen) and the whole model trains at a low learning rate.
   - **`both`** (default): head, then fine-tuning, in one run.
4. **Evaluates on test**, then logs each phase to W&B: training curves, a confusion matrix, per-class accuracy, and a model artifact.
5. **Uploads the experiment folder** to `gs://poisson-app/models/experiment_<timestamp>/` after each phase, so a later crash can't lose an earlier phase.

### Input data layout

`DATASET_ROOT` must contain:

```
labels.json          {"class_to_idx": {"mahi_mahi": 0, ...}, ...}
manifest.csv
images/
  train/<class>/*.jpg
  val/<class>/*.jpg
  test/<class>/*.jpg
```

Only `.jpg`/`.jpeg` files are used; anything else is skipped and counted in the log.

### Output

Each run writes one folder locally (`experiments/experiment_<timestamp>/`) and uploads it to the bucket:

| File | Contents |
|---|---|
| `MobileNetV2_<phase>.keras` | Full model (architecture + weights). **This is what `cnn-deploy` loads.** |
| `MobileNetV2_<phase>.weights.h5` | Weights only |
| `MobileNetV2_<phase>.json` | Architecture only |
| `MobileNetV2_<phase>_train_history.json` | Per-epoch loss/accuracy (train and val) |
| `MobileNetV2_<phase>_model_metrics.json` | Test loss/accuracy, parameter counts, model size, hyperparameters |
| `MobileNetV2_<phase>_train_results.png` | Loss and accuracy curves |
| `labels.json` | `class_to_idx` mapping: model output index -> species. Part of the model contract. |
| `data_details.json` | Dataset location, split sizes, preprocessing, command-line arguments |

## 1. Training Container

**Requires two files in the `secrets` folder next to the repo folder** (`APCOMP215/secrets/`, not committed):

- **`data-service-account.json`**: the GCP service account key that can read `gs://poisson-app/combined` and write objects under `gs://poisson-app/models/`.
- **`wandb.txt`**: your Weights & Biases API key, on one line.

### Build

```bash
cd Poisson/src/cnn-training
docker build -t poisson-cnn .
```

Rebuild after changing `cnn_training.py`, `pyproject.toml` or `uv.lock`. The image holds a copy of them.

### Run

```bash
mkdir -p experiments
docker run --rm \
  --cap-add SYS_ADMIN --device /dev/fuse \
  -e GCS_BUCKET=poisson-app \
  -e GCS_DATA_PREFIX=combined \
  -e DATASET_ROOT=/mnt/data \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -e WANDB_SECRETS=/secrets/wandb.txt \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  -v "$(cd ../../../secrets && pwd)/wandb.txt:/secrets/wandb.txt:ro" \
  -v "$PWD/experiments:/app/experiments" \
  poisson-cnn python cnn_training.py --phase both
```

- **`--cap-add SYS_ADMIN --device /dev/fuse`** lets gcsfuse mount the bucket inside the container.
- **`DATASET_ROOT=/mnt/data`**: gcsfuse mounts only the `combined/` folder (`GCS_DATA_PREFIX`), so the mount point itself is the dataset root.
- **The `experiments` volume** keeps a local copy of each run's outputs on your machine.
- **For a quick smoke test**, add `--head-epochs 1 --ft-epochs 1`. A full run on the defaults (15 + 10 epochs) on CPU takes much longer.

You don't need a Python virtual environment on your machine. The container has its own Python and packages.

### Saving logs and plots

`--rm` deletes the container when it finishes, so anything not written to a mounted folder is lost. The script doesn't write a log file itself.

**Console log:** pipe the output to a file in the mounted `experiments` folder. You still see it live:

```bash
mkdir -p experiments figs
docker run --rm \
  --cap-add SYS_ADMIN --device /dev/fuse \
  -e GCS_BUCKET=poisson-app \
  -e GCS_DATA_PREFIX=combined \
  -e DATASET_ROOT=/mnt/data \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -e WANDB_SECRETS=/secrets/wandb.txt \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  -v "$(cd ../../../secrets && pwd)/wandb.txt:/secrets/wandb.txt:ro" \
  -v "$PWD/experiments:/app/experiments" \
  -v "$PWD/figs:/app/figs" \
  poisson-cnn python cnn_training.py --phase both --eda 2>&1 | tee "experiments/run_$(date +%Y%m%d_%H%M%S).log"
```

- **`2>&1`** includes errors and warnings (stderr) in the log, not only normal output.
- **The log stays on your machine** (`cnn-training/experiments/run_<date>_<time>.log`). It isn't uploaded to the bucket or W&B.

**Plots:**

| Plot | Where to find it |
|---|---|
| Training curves (`MobileNetV2_<phase>_train_results.png`) | `experiments/experiment_<timestamp>/` locally, the same folder in `gs://poisson-app/models/`, and the W&B run (`training_curves`) |
| Confusion matrix | W&B run only (`confusion_matrix`) |
| Sample image grid (`sample_images.png`, only with `--eda`) | `figs/`, **only if you mount it** with `-v "$PWD/figs:/app/figs"` as above |

**W&B also keeps each phase's console output.** Open the run (`MobileNetV2_head_only` or `MobileNetV2_finetuning`) and go to its **Logs** tab. It covers only the time the run is active (training, evaluation, classification report), not the mount, data loading or upload steps. Runs go to the W&B project **`ac215-poisson`**: `start_run` uses `PROJECT_ID`, so the `WANDB_PROJECT` setting isn't used.

### Running with Docker Compose

The root [`docker-compose.yml`](../../docker-compose.yml) has a `cnn-training` service with the same settings as the `docker run` command above: FUSE access, secrets, and the `experiments` and `figs` folders mounted. It's in the `pipelines` profile, so `docker compose up` doesn't start it. From the repo root (`Poisson/`):

```bash
docker compose build cnn-training
docker compose run --rm cnn-training                    # full run: --phase both on the defaults
docker compose run --rm cnn-training python cnn_training.py --head-epochs 1 --ft-epochs 1
docker compose run --rm cnn-training python cnn_training.py --phase both --eda 2>&1 | tee "src/cnn-training/experiments/run_$(date +%Y%m%d_%H%M%S).log"
```

The compose service reads the same `data-service-account.json` and `wandb.txt` from `../secrets`.

### Command-line options

| Option | Default | Meaning |
|---|---|---|
| `--phase` | `both` | `head_only`, `finetuning`, or `both` |
| `--batch-size` | 32 | |
| `--head-epochs` | 15 | Epochs for the head phase |
| `--head-lr` | 1e-3 | Learning rate for the head phase |
| `--ft-epochs` | 10 | Epochs for the fine-tuning phase |
| `--ft-lr` | 1e-5 | Learning rate for fine-tuning |
| `--unfreeze-last` | 30 | How many of the base model's top layers to unfreeze (0 = all) |
| `--prev-experiment` | | Required with `--phase finetuning`: an experiment folder name under `gs://poisson-app/models/` whose head to fine-tune, e.g. `experiment_1792445549` |
| `--eda` | off | Print dataset metrics and save a sample image grid to `./figs` |

**Fine-tuning a head from an earlier run:**

```bash
docker run ... poisson-cnn python cnn_training.py --phase finetuning --prev-experiment experiment_1792445549
```

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `GCS_BUCKET` | `poisson-app` | Bucket that gcsfuse mounts |
| `GCS_DATA_PREFIX` | `images` | Folder in the bucket to mount. **Set it to `combined`.** Empty mounts the whole bucket. |
| `DATA_DIR` | `/mnt/data` | Mount point |
| `DATASET_ROOT` | `$DATA_DIR/combined` | Folder with `labels.json` and `images/`. Set to `/mnt/data` when `GCS_DATA_PREFIX=combined`. |
| `MODEL_OUTPUT_PREFIX` | `models` | Bucket folder that experiments are uploaded to |
| `EXPERIMENTS_DIR` | `experiments` | Local output folder |
| `WANDB_API_KEY` | | W&B key. If unset, it's read from `WANDB_SECRETS`. |
| `WANDB_PROJECT` | `poisson-fishapp` | Currently unused: runs are logged to the W&B project `ac215-poisson` |
| `WANDB_SECRETS` | `../../../secrets/wandb.txt` | Path to a file with the W&B key |
| `SKIP_MOUNT` | `0` | `1` skips the gcsfuse mount, e.g. for a debugging shell: `docker run -it -e SKIP_MOUNT=1 poisson-cnn bash` |



