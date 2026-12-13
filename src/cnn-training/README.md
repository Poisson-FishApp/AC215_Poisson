# CNN Training

Fine-tunes MobileNetV2 (ImageNet weights) on the combined dataset built by [`image-preprocessing`](../image-preprocessing/README.md), logs runs to Weights & Biases, and uploads the trained models to `gs://poisson-app/models/` for [`cnn-deploy`](../cnn-deploy/README.md) to serve. The CNN is the project's earlier identifier, kept as an alternative to the zero-shot BioCLIP 2 classifier the app uses (see the [root README](../../README.md)). Training runs in Docker, locally or on the project's GCP VM.

## What it does

1. **Mounts the dataset** from `gs://poisson-app/combined` at `/mnt/data` with gcsfuse (read-only), or reads a local copy (`--use-gcsfuse false`).
2. **Builds `tf.data` pipelines** for train/val/test. Images are decoded as RGB JPEG, padded (not stretched) to 224x224 with `resize_with_pad`, and divided by 255. The model's first layer (`Rescaling`) maps [0, 1] to the [-1, 1] range MobileNetV2 expects, so `cnn-deploy` only has to feed [0, 1].
3. **Trains in two phases** (`--phase`):
   - `head_only`: the base is frozen; only the new head (global average pooling -> Dense 128 ReLU -> Dense softmax) trains.
   - `finetuning`: the top `--unfreeze-last` layers of the base are unfrozen (BatchNorm layers stay frozen) and the model trains at a low learning rate.
   - `both` (default): head, then fine-tuning, in one run.
4. **Evaluates on test**, then logs each phase as its own W&B run: training curves, a confusion matrix, per-class accuracy, and a model artifact.
5. **Uploads the experiment folder** to `gs://poisson-app/models/experiment_<timestamp>/` after each phase, so a later crash can't lose an earlier phase.

`DATASET_ROOT` must contain `labels.json` (`class_to_idx`), `manifest.csv` and `images/{train,val,test}/<class>/*.jpg`. Files other than `.jpg`/`.jpeg` are skipped and counted in the log.

Each run writes `experiments/experiment_<timestamp>/` locally and uploads it to the bucket:

| File | Contents |
|---|---|
| `MobileNetV2_<phase>.keras` | Full model (architecture + weights). **This is what `cnn-deploy` loads** |
| `MobileNetV2_<phase>.weights.h5` / `.json` | Weights only / architecture only |
| `MobileNetV2_<phase>_train_history.json` | Per-epoch loss and accuracy (train and val) |
| `MobileNetV2_<phase>_model_metrics.json` | Test loss and accuracy, parameter counts, model size, hyperparameters |
| `MobileNetV2_<phase>_train_results.png` | Loss and accuracy curves |
| `labels.json` | `class_to_idx`: model output index -> species. Part of the model contract |
| `data_details.json` | Dataset location, data source (`gcsfuse` or `local`), split sizes, preprocessing, command-line arguments |

## Running it

Prerequisites, in the `secrets` folder next to the repo folder (not committed):

- **`wandb.txt`**: your W&B API key on one line. Required: the script stops if it finds no key (`WANDB_API_KEY` or the `WANDB_SECRETS` file).
- **`data-service-account.json`**: a key that can read `gs://poisson-app/combined` and write under `gs://poisson-app/models/`. Not needed on a GCP VM with an attached service account (stack `docker-compose.gcp.yml`; see the [root README](../../README.md#running-on-a-gcp-vm)).

By default the data is whatever the last `image-preprocessing` upload left in `gs://poisson-app/combined`. To train on a pinned version, use a [local copy](#training-on-a-local-copy---use-gcsfuse-false) fetched by DVC tag, and record the tag.

### With Docker Compose

The root [`docker-compose.yml`](../../docker-compose.yml) has a `cnn-training` service in the `pipelines` profile (so `docker compose up` doesn't start it), with FUSE access, the secrets, and the `experiments`, `figs` and `data` folders mounted. From the repo root:

```bash
docker compose build cnn-training                    # rebuild after changing cnn_training.py, pyproject.toml or uv.lock
docker compose run --rm cnn-training                 # full run: --phase both, 15 + 10 epochs, about 3.5 h on CPU
docker compose run --rm cnn-training python cnn_training.py --head-epochs 1 --ft-epochs 1    # smoke test
```

The script writes no log file; to keep the console log, pipe it into the mounted folder:

```bash
docker compose run --rm cnn-training python cnn_training.py --phase both --eda 2>&1 | tee "src/cnn-training/experiments/run_$(date +%Y%m%d_%H%M%S).log"
```

Where results go:

- **Locally:** `src/cnn-training/experiments/experiment_<timestamp>/`; with `--eda`, a sample image grid in `src/cnn-training/figs/`.
- **GCS:** `gs://poisson-app/models/experiment_<timestamp>/`, the same files.
- **W&B:** project `ac215-poisson`, under the API key's default entity, one run per phase (`MobileNetV2_head_only`, `MobileNetV2_finetuning`) with training curves, confusion matrix, per-class accuracy, the model artifact and the console output of training and evaluation.

### Training on a local copy (`--use-gcsfuse false`)

Through gcsfuse every run reads every image from GCS. To avoid that, put the dataset once in `src/cnn-training/data/` (in `.gitignore` and `.dockerignore`; it must contain `labels.json`, `manifest.csv` and `images/` directly) and run:

```bash
docker compose run --rm cnn-training python cnn_training.py --use-gcsfuse false --head-epochs 1 --ft-epochs 1
```

`entrypoint.sh` then skips the mount and the script reads `LOCAL_DATA_DIR` (`/app/data`). Models are still uploaded and logged to W&B. Fill the folder from the repo root with one of:

```bash
gcloud storage rsync --recursive gs://poisson-app/combined src/cnn-training/data    # latest upload
dvc get https://github.com/Poisson-FishApp/AC215_Poisson image-preprocessing/data/processed/combined --rev dataset_v2 -o src/cnn-training/data --force   # a tagged version
cp -R src/image-preprocessing/data/processed/combined/. src/cnn-training/data/      # a local image-preprocessing run
```

The DVC path and tags are explained in [`image-preprocessing`](../image-preprocessing/README.md#retrieve-a-dataset-version) (`dvc get` needs `pip install dvc dvc-gs` and GCP credentials).

### With `docker run`

From this folder:

```bash
docker build -t poisson-cnn .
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
  poisson-cnn python cnn_training.py --phase both
```

`--cap-add SYS_ADMIN --device /dev/fuse` lets gcsfuse mount the bucket's `combined/` folder at `DATASET_ROOT`. With a local copy, drop the FUSE options and `GCS_*`/`DATASET_ROOT`, add `-v "$PWD/data:/app/data:ro"`, and pass `--use-gcsfuse false`.

## Settings

| Option | Default | Meaning |
|---|---|---|
| `--phase` | `both` | `head_only`, `finetuning`, or `both` |
| `--batch-size` | 32 | |
| `--head-epochs` / `--head-lr` | 15 / 1e-3 | Head phase |
| `--ft-epochs` / `--ft-lr` | 10 / 1e-5 | Fine-tuning phase |
| `--unfreeze-last` | 30 | How many of the base's top layers to unfreeze (0 = all) |
| `--prev-experiment` | | Required with `--phase finetuning`: the experiment folder under `gs://poisson-app/models/` whose head to fine-tune, e.g. `experiment_1792445549` |
| `--eda` | off | Print dataset metrics and save a sample image grid to `./figs` |
| `--use-gcsfuse` | `true` | `false`: skip the mount and read `LOCAL_DATA_DIR` |

| Variable | Default | Meaning |
|---|---|---|
| `GCS_BUCKET` | `poisson-app` | Bucket that gcsfuse mounts (`entrypoint.sh`) |
| `GCS_DATA_PREFIX` | `images` | Folder in the bucket to mount (**Compose sets `combined`**); empty mounts the whole bucket |
| `DATA_DIR` | `/mnt/data` | Mount point |
| `DATASET_ROOT` | `$DATA_DIR/combined` | Folder with `labels.json` and `images/` (**Compose sets `/mnt/data`**, to match `GCS_DATA_PREFIX=combined`) |
| `LOCAL_DATA_DIR` | `/app/data` | Dataset folder used with `--use-gcsfuse false` |
| `MODEL_OUTPUT_PREFIX` | `models` | Bucket folder experiments are uploaded to |
| `EXPERIMENTS_DIR` | `experiments` | Local output folder |
| `WANDB_API_KEY` | | W&B key; if unset, read from `WANDB_SECRETS` |
| `WANDB_SECRETS` | `../../../secrets/wandb.txt` | File with the W&B key (Compose: `/secrets/wandb.txt`) |
| `WANDB_PROJECT` | `poisson-fishapp` | Unused: runs go to `ac215-poisson` (`start_run` uses `PROJECT_ID`) |
| `SKIP_MOUNT` | `0` | `1` skips the mount, e.g. for a debugging shell: `docker run -it -e SKIP_MOUNT=1 poisson-cnn bash` |

The upload bucket and GCP project (`poisson-app`, `ac215-poisson`) are constants at the top of `cnn_training.py`; `GCS_BUCKET` only changes what gcsfuse mounts. `poisson_cnn.ipynb` is the notebook version of the script.

## Training run: `experiment_1792467904`

The documented full run: the defaults (15 head epochs, then 10 fine-tuning epochs) on CPU in Docker, on `dataset_v2` (25 classes; 40,612 train, 8,580 val, 8,435 test images). `cnn-deploy` serves its fine-tuned model unless a newer run has been uploaded (pin `MODEL_EXPERIMENT` there). This model has no `Rescaling` layer and was trained on [0, 1] input directly; `cnn-deploy` feeds [0, 1] either way, so models with and without the layer both serve.

| File | Contents |
|---|---|
| [`logs/output.log`](logs/output.log) | Console output of the fine-tuning phase (W&B run `MobileNetV2_finetuning`): per-epoch loss and accuracy, test evaluation, per-class classification report |
| [`logs/media_images_training_curves_10_bcad375aac26f77e3a6e.png`](logs/media_images_training_curves_10_bcad375aac26f77e3a6e.png) | Fine-tuning loss and accuracy curves |

Head-phase numbers come from `MobileNetV2_head_only_train_history.json` and `MobileNetV2_head_only_model_metrics.json` in `gs://poisson-app/models/experiment_1792467904/`, with settings and split sizes in `data_details.json` there.

| Phase | Epochs | Time (CPU) | Final train accuracy | Best val accuracy | Final val accuracy | Test accuracy | Test loss |
|---|---|---|---|---|---|---|---|
| Head only | 15 | 124 min | 96.0% | 60.3% (epoch 5) | 58.3% | **59.5%** | 3.05 |
| Fine-tuning | 10 | 81 min | 99.9% | 59.7% (epoch 7) | 59.2% | **60.5%** | 3.55 |

Per-class test recall, from `logs/output.log`:

| Group | Classes (test images) | Recall |
|---|---|---|
| Kaggle market fish | black_sea_sprat (160), gilt_head_bream (180), horse_mackerel (140), red_mullet (160), red_sea_bream (160), sea_bass (160), shrimp (160), striped_red_mullet (140), trout (136) | 94-100% |
| Fishnet, distinctive | non_fish (997), oilfish (73), opah (278), shortbill_spearfish (289), skipjack_tuna (981) | 71-94% |
| Fishnet, tunas | albacore (999), yellowfin_tuna (997), bigeye_tuna (996) | 65%, 38%, 12% |
| Fishnet, mahi-mahi | mahi_mahi (651) | 56% |
| Fishnet, rare or similar-looking | wahoo (61), shark (119), blue_marlin (114), striped_marlin (244), great_barracuda (24), escolar (71), swordfish (145) | 7-18% |

### Design choices

- **MobileNetV2 with ImageNet weights:** small (the fine-tuned model is 24 MB) and fast enough on CPU to serve; transfer learning suits ~40k training images, too few to train from scratch.
- **Head first, then fine-tuning:** training the randomly initialised head on a frozen base first keeps its large early gradients from overwriting pretrained features. Fine-tuning then adapts the top 30 layers at a 100x lower learning rate.
- **Frozen BatchNorm during fine-tuning:** with batches of 32, updating BatchNorm statistics would replace ImageNet's running averages with noisy estimates.
- **Small head** (167k trainable parameters in the head phase) to limit overfitting.
- **`resize_with_pad`:** fish are long and thin and crops vary in aspect ratio; padding keeps body proportions.
- **Adam, categorical cross-entropy, batch 32, 15 + 10 epochs:** standard baseline values.
- **Separate W&B runs and uploads per phase:** each phase can be compared and served on its own.

### What the logs show

- **The model overfits from the first epoch.** In the head phase, validation loss is lowest after epoch 1 (1.73) and rises to 3.98 by epoch 15 while validation accuracy stays at 57-60%. In fine-tuning, training accuracy climbs from 97.5% to 99.9% while validation loss rises from 4.03 to 4.66. There is no early stopping or checkpointing, so the saved model is the last epoch's.
- **Fine-tuning adds about 1 point** of test accuracy for 81 more minutes.
- **The train/val gap points at the data.** Fishnet's train split has many near-identical frames of the same catch event, while val and test hold unseen catch events, so training accuracy rewards memorising catch events.
- **Kaggle's 94-100% is optimistic:** sharp tray photos are easy to tell from deck-camera frames, and each class's test set comes from only 7-8 source photos.
- **The tunas get confused:** albacore has 65% recall at 38% precision, absorbing many bigeye and yellowfin.
- **Rare classes are mostly missed** (7-18% recall), and **`non_fish` is over-predicted** (94% recall, 65% precision), which matches `cnn-deploy` labelling a clear mahi-mahi photo `non_fish`.
- **CPU training is slow:** 300-430 ms per step, about 8 minutes per epoch; test evaluation took 13 minutes reading through the gcsfuse mount.
