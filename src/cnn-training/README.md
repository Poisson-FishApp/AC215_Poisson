# CNN Training for Fish Species Classification

Fine-tunes MobileNetV2 (ImageNet weights) on the combined dataset built by [`image-preprocessing`](../image-preprocessing/README.md), logs runs to Weights & Biases, and uploads the trained models to `gs://poisson-app/models/` for [`cnn-deploy`](../cnn-deploy/README.md) to serve.

## 0. What It Does

1. **Mounts the dataset** from `gs://poisson-app/combined` at `/mnt/data` with gcsfuse (read-only).
2. **Builds `tf.data` pipelines** for the train/val/test splits. Images are decoded as RGB JPEG, padded (not stretched) to 224x224 with `resize_with_pad`, and divided by 255. The model's first layer (`Rescaling`) maps that [0, 1] input to the [-1, 1] range MobileNetV2's ImageNet weights expect, so the saved model carries that step and `cnn-deploy` only has to feed [0, 1].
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

**Requires two files in the `secrets` folder next to the repo folder** (not committed):

- **`data-service-account.json`**: the GCP service account key that can read `gs://poisson-app/combined` and write objects under `gs://poisson-app/models/`. (Not needed on a GCP VM with an attached service account; see `docker-compose.gcp.yml`.)
- **`wandb.txt`**: your Weights & Biases API key, on one line.

### Running with Docker Compose (recommended)

The root [`docker-compose.yml`](../../docker-compose.yml) has a `cnn-training` service with FUSE access, the secrets and the `experiments` and `figs` folders mounted. It's in the `pipelines` profile, so `docker compose up` doesn't start it. From the repo root (`Poisson/`):

```bash
docker compose build cnn-training
```

```bash
docker compose run --rm cnn-training                    # full run: --phase both on the defaults (15 + 10 epochs)
```

```bash
docker compose run --rm cnn-training python cnn_training.py --head-epochs 1 --ft-epochs 1    # quick smoke test
```

Rebuild after changing `cnn_training.py`, `pyproject.toml` or `uv.lock`: the image holds a copy of them. A full run on the defaults takes about 3.5 hours on CPU. You don't need a Python environment on your machine; the container has its own.

### Running with `docker run`

The same thing without Compose, from this folder:

```bash
docker build -t poisson-cnn .
```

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
  poisson-cnn python cnn_training.py --phase both
```

- **`--cap-add SYS_ADMIN --device /dev/fuse`** lets gcsfuse mount the bucket inside the container.
- **`DATASET_ROOT=/mnt/data`**: gcsfuse mounts only the `combined/` folder (`GCS_DATA_PREFIX`), so the mount point itself is the dataset root.
- **The `experiments` volume** keeps a local copy of each run's outputs on your machine.

### Training on a local copy of the dataset (`--use-gcsfuse false`)

By default the dataset is read from the bucket through gcsfuse, which reads every image (57,627 files, 1.3 GB) from GCS on every run. To avoid that cost when iterating, download the dataset once and train from the local copy:

```bash
docker compose run --rm cnn-training python cnn_training.py --use-gcsfuse false --head-epochs 1 --ft-epochs 1
```

With `--use-gcsfuse false`:

- **`entrypoint.sh` skips the gcsfuse mount**, and the script reads the dataset from `LOCAL_DATA_DIR` (`/app/data`). Compose mounts `src/cnn-training/data/` there, read-only.
- **Everything else is unchanged.** Trained models are still uploaded to `gs://poisson-app/models/` and runs still log to W&B. `--phase finetuning --prev-experiment ...` still downloads the head model from the bucket. These are a handful of small files per run.
- **The data source is recorded** in the run's `data_details.json` (`"data_source": "gcsfuse"` or `"local"`).

The default stays `--use-gcsfuse true`, so `docker compose run --rm cnn-training` and the end-to-end pipeline still read through gcsfuse.

**Getting the local copy (once).** `src/cnn-training/data/` must contain `labels.json`, `manifest.csv` and `images/{train,val,test}/` directly. It's in `.gitignore` and `.dockerignore`, so it's never committed or copied into the image. Run one of these from the repo root:

```bash
# The latest dataset in the bucket (needs the gcloud CLI, logged in with access to poisson-app)
gcloud storage rsync --recursive gs://poisson-app/combined src/cnn-training/data
```

```bash
# A pinned dataset version with DVC (needs `pip install dvc dvc-gs` and GCP credentials)
dvc get https://github.com/Poisson-FishApp/Poisson image-preprocessing/data/processed/combined --rev dataset_v2 -o src/cnn-training/data --force
```

```bash
# If you've run image-preprocessing on this machine: no bucket reads at all
cp -R src/image-preprocessing/data/processed/combined/. src/cnn-training/data/
```

Downloading reads each file from GCS once; after that, local runs read nothing from the bucket. Delete and re-download the folder when a new dataset version is released, and note which version you trained on.

With `docker run` instead of Compose, mount the folder yourself. FUSE access and the `GCS_*`/`DATASET_ROOT` variables aren't needed:

```bash
docker run --rm \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -e WANDB_SECRETS=/secrets/wandb.txt \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  -v "$(cd ../../../secrets && pwd)/wandb.txt:/secrets/wandb.txt:ro" \
  -v "$PWD/data:/app/data:ro" \
  -v "$PWD/experiments:/app/experiments" \
  poisson-cnn python cnn_training.py --use-gcsfuse false
```

### Saving logs and plots

The script doesn't write a log file itself, and `--rm` deletes the container when it finishes. To keep the console log, pipe the output to a file in the mounted `experiments` folder (you still see it live):

```bash
docker compose run --rm cnn-training python cnn_training.py --phase both --eda 2>&1 | tee "src/cnn-training/experiments/run_$(date +%Y%m%d_%H%M%S).log"
```

`2>&1` includes errors and warnings in the log. The log stays on your machine; it isn't uploaded to the bucket or W&B.

| Plot | Where to find it |
|---|---|
| Training curves (`MobileNetV2_<phase>_train_results.png`) | `experiments/experiment_<timestamp>/` locally, the same folder in `gs://poisson-app/models/`, and the W&B run (`training_curves`) |
| Confusion matrix | W&B run only (`confusion_matrix`) |
| Sample image grid (`sample_images.png`, only with `--eda`) | `figs/` (mounted by Compose; with `docker run`, mount it as above) |

**W&B also keeps each phase's console output.** Open the run (`MobileNetV2_head_only` or `MobileNetV2_finetuning`) and go to its **Logs** tab. It covers only the time the run is active (training, evaluation, classification report), not the mount, data loading or upload steps. Runs go to the W&B project **`ac215-poisson`**.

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
| `--use-gcsfuse` | `true` | `true`: read the dataset from the bucket through gcsfuse. `false`: skip the mount and read the local copy at `LOCAL_DATA_DIR` (see [Training on a local copy](#training-on-a-local-copy-of-the-dataset---use-gcsfuse-false)) |

**Fine-tuning a head from an earlier run:**

```bash
docker compose run --rm cnn-training python cnn_training.py --phase finetuning --prev-experiment experiment_1792445549
```

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `GCS_BUCKET` | `poisson-app` | Bucket that gcsfuse mounts |
| `GCS_DATA_PREFIX` | `images` | Folder in the bucket to mount. **Compose sets it to `combined`.** Empty mounts the whole bucket. |
| `DATA_DIR` | `/mnt/data` | Mount point |
| `DATASET_ROOT` | `$DATA_DIR/combined` | Folder with `labels.json` and `images/`. **Compose sets it to `/mnt/data`** to match `GCS_DATA_PREFIX=combined`. |
| `LOCAL_DATA_DIR` | `/app/data` | Dataset folder used with `--use-gcsfuse false`. Compose mounts `src/cnn-training/data/` here |
| `MODEL_OUTPUT_PREFIX` | `models` | Bucket folder that experiments are uploaded to |
| `EXPERIMENTS_DIR` | `experiments` | Local output folder |
| `WANDB_API_KEY` | | W&B key. If unset, it's read from `WANDB_SECRETS`. |
| `WANDB_PROJECT` | `poisson-fishapp` | Currently unused: runs are logged to the W&B project `ac215-poisson` (`start_run` uses `PROJECT_ID`) |
| `WANDB_SECRETS` | `../../../secrets/wandb.txt` | Path to a file with the W&B key |
| `SKIP_MOUNT` | `0` | `1` skips the gcsfuse mount, e.g. for a debugging shell: `docker run -it -e SKIP_MOUNT=1 poisson-cnn bash` |

The project and bucket for uploads (`ac215-poisson`, `poisson-app`) are constants at the top of `cnn_training.py`.

## 2. Training Run: `experiment_1792467904`

The first full training run, on the defaults (`--phase both`: 15 head epochs, then 10 fine-tuning epochs) on CPU in Docker, on `dataset_v2`. Its fine-tuned model is the one [`cnn-deploy`](../cnn-deploy/README.md) serves unless a newer run has been uploaded since (e.g. by the end-to-end pipeline; pin `MODEL_EXPERIMENT` there to be sure).

This run predates the `Rescaling` layer described above: its model received [0, 1] pixels directly. `cnn-deploy` feeds [0, 1] either way, so both old and new models serve correctly.

### Logs

| File | Contents |
|---|---|
| [`logs/output.log`](logs/output.log) | Console output of the **fine-tuning** phase, from the W&B run `MobileNetV2_finetuning` (Files tab): per-epoch loss and accuracy, test evaluation, and the per-class classification report |
| [`logs/media_images_training_curves_10_bcad375aac26f77e3a6e.png`](logs/media_images_training_curves_10_bcad375aac26f77e3a6e.png) | Fine-tuning loss and accuracy curves, from the same W&B run |

The head phase's per-epoch numbers below come from `MobileNetV2_head_only_train_history.json` and `MobileNetV2_head_only_model_metrics.json` in `gs://poisson-app/models/experiment_1792467904/`. The run's full settings and split sizes are in `data_details.json` in the same folder.

**Data:** 25 classes; 40,612 train, 8,580 val and 8,435 test images.

### Results

| Phase | Epochs | Time (CPU) | Final train accuracy | Best val accuracy | Final val accuracy | Test accuracy | Test loss |
|---|---|---|---|---|---|---|---|
| Head only | 15 | 124 min | 96.0% | 60.3% (epoch 5) | 58.3% | **59.5%** | 3.05 |
| Fine-tuning | 10 | 81 min | 99.9% | 59.7% (epoch 7) | 59.2% | **60.5%** | 3.55 |

Per-class test accuracy (recall), from `logs/output.log`:

| Group | Classes (test images) | Recall |
|---|---|---|
| Kaggle market fish | black_sea_sprat (160), gilt_head_bream (180), horse_mackerel (140), red_mullet (160), red_sea_bream (160), sea_bass (160), shrimp (160), striped_red_mullet (140), trout (136) | 94-100% |
| Fishnet, distinctive | non_fish (997), oilfish (73), opah (278), shortbill_spearfish (289), skipjack_tuna (981) | 71-94% |
| Fishnet, tunas | albacore (999), yellowfin_tuna (997), bigeye_tuna (996) | 65%, 38%, 12% |
| Fishnet, mahi-mahi | mahi_mahi (651) | 56% |
| Fishnet, rare or similar-looking | wahoo (61), shark (119), blue_marlin (114), striped_marlin (244), great_barracuda (24), escolar (71), swordfish (145) | 7-18% |

### Rationale for the current setup

- **MobileNetV2 with ImageNet weights:** a small network (the saved fine-tuned model is 24 MB) that runs fast enough on CPU to serve predictions in `cnn-deploy`. Transfer learning from ImageNet features suits a dataset of about 40k images, which is too small to train a CNN from scratch.
- **Head first, then fine-tuning:** the new classifier head starts with random weights. Training it on a frozen base first stops its large early gradients from overwriting the pretrained features. Fine-tuning then adapts the top 30 base layers (`--unfreeze-last 30`) at a 100x lower learning rate (1e-5 against 1e-3) so the pretrained weights change only slightly.
- **BatchNorm layers stay frozen during fine-tuning:** with batches of 32, updating BatchNorm statistics would replace ImageNet's stable running averages with noisy per-batch estimates.
- **Small head (pooling -> Dense 128 -> softmax):** keeps the number of new parameters low (167k trainable in the head phase) to limit overfitting.
- **`resize_with_pad` to 224x224:** fish are long and thin, and the crops come in very different aspect ratios. Padding keeps body proportions, which help tell species apart, instead of stretching them.
- **Adam, categorical cross-entropy, batch size 32:** standard defaults for multi-class transfer learning, chosen as a baseline before tuning.
- **15 + 10 epochs:** starting values for a first full run, to see where validation performance levels off. The logs show it levels off almost immediately (see below).
- **Separate W&B runs and bucket uploads per phase:** each phase can be compared and served on its own, and a crash in fine-tuning doesn't lose the head model.

### What the logs show

- **The model overfits from the first epoch.** In the head phase, validation loss is lowest after epoch 1 (1.73) and rises every few epochs to 3.98 by epoch 15, while training loss keeps falling. Validation accuracy stays at 57-60% throughout. In fine-tuning, training accuracy climbs from 97.5% to 99.9% while validation loss rises from 4.03 to 4.66 (see the curve PNG).
- **Fine-tuning added almost nothing:** +1 point of test accuracy for 81 more minutes of training. The model saved is the last epoch's, not the best one, because there's no early stopping or checkpointing.
- **The large gap from epoch 1 (75% train against 59% val) points at the data, not only the number of epochs.** Fishnet's train split has many near-identical video frames from the same catch event, while val and test hold whole catch events the model has never seen (see [`image-preprocessing`](../image-preprocessing/README.md)). Training accuracy rewards memorising catch events; validation measures generalising to new ones.
- **Kaggle classes score 94-100%, but that's optimistic.** They are sharp photos on a blue tray, easy to tell apart from Fishnet's blurry deck-camera frames, and each class's test set comes from only 7-8 source photos.
- **The three tunas get confused with each other.** Albacore has 65% recall at 38% precision, so many bigeye (12% recall) and yellowfin (38%) are predicted as albacore. These species look alike in low-resolution deck footage.
- **Rare classes are mostly missed.** The seven classes with 24-244 test images have 7-18% recall.
- **The model over-predicts `non_fish`:** 94% recall but 65% precision, so about a third of `non_fish` predictions are actually fish. This matches `cnn-deploy` labelling a clear mahi-mahi photo `non_fish`.
- **Training is slow on CPU:** 300-430 ms per step, about 8 minutes per epoch and 3.4 hours in total. Test evaluation took 13 minutes because images are read through the gcsfuse mount without caching.
- The `shuffle=True was passed, but will be ignored` warning at the top of the log is harmless: the training dataset is already shuffled in `_create_tf_data`.

### Next steps

In rough order of expected impact for the effort:

1. **Early stopping and best-model checkpointing** on `val_loss` (`keras.callbacks.EarlyStopping(restore_best_weights=True)`). The head phase would stop after a few epochs, saving most of the 3.4 hours and keeping the best model instead of the last.
2. **Regularisation:**
   - Data augmentation (random flips, small rotations, zoom/crop, brightness and contrast) as Keras preprocessing layers, active only during training.
   - The `Dropout` line already in `build_mobilenet_model` (commented out).
   - Label smoothing in the loss.
3. **Retrain with the input rescaling now built into the model.** `experiment_1792467904` fed [0, 1] pixels to weights that expect [-1, 1]; the `Rescaling` layer fixes that for new runs, but no full run has been trained with it yet.
4. **Class imbalance and rare classes:**
   - Class weights in `model.fit`, so the 24-244-image classes count for more.
   - Or merge or drop classes whose test sets are too small to measure: great_barracuda (24 test images), wahoo (61), escolar (71).
5. **Tuna confusion:** check the W&B confusion matrix to see which pairs are confused. Higher input resolution or a larger base network (e.g. EfficientNet) could help with fine detail. If regulations treat the tunas alike, a single `tuna` class is another option.
6. **Fine-tune more, or not at all.** With only the top 30 layers unfrozen, fine-tuning barely moved the result. Either unfreeze more (`--unfreeze-last 0`) together with augmentation and early stopping, or skip it until the head stops overfitting.
7. **Close the gap to real user photos.** Training crops are single fish; the app receives photos of anglers holding fish. Add photos of that kind, and consider cropping to the fish (a detector) before classifying.
8. **Speed:** `.cache()` the validation and test datasets (or copy the data locally first) to stop rereading through gcsfuse, and train on a GPU (e.g. Vertex AI) for faster iteration.

`poisson_cnn.ipynb` is the original notebook version of this script.
