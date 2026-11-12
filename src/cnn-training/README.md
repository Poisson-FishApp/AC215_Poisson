# CNN Training for Fish Species Classification

Fine-tunes MobileNetV2 (ImageNet weights) on the combined dataset built by [`image-preprocessing`](../image-preprocessing/README.md), logs runs to Weights & Biases, and uploads the trained models to `gs://poisson-app/models/` for [`cnn-deploy`](../cnn-deploy/README.md) to serve.

The CNN is kept but is no longer the app's identifier (the app uses the zero-shot BioCLIP 2 classifier; see the [root README](../../README.md)). Training runs in Docker, locally or on the project's GCP VM; it is not part of the Cloud Run deployment.

## 0. What It Does

1. **Mounts the dataset** from `gs://poisson-app/combined` at `/mnt/data` with gcsfuse (read-only), or reads a local copy (`--use-gcsfuse false`).
2. **Builds `tf.data` pipelines** for the train/val/test splits. Images are decoded as RGB JPEG, padded (not stretched) to 224x224 with `resize_with_pad`, and divided by 255. The model's first layer (`Rescaling`) maps that [0, 1] input to the [-1, 1] range MobileNetV2's ImageNet weights expect, so `cnn-deploy` only has to feed [0, 1].
3. **Trains in two phases** (`--phase`):
   - **`head_only`**: the MobileNetV2 base is frozen; only the new head (global average pooling -> Dense 128 ReLU -> Dense softmax) trains.
   - **`finetuning`**: the top `--unfreeze-last` layers of the base are unfrozen (BatchNorm layers stay frozen) and the whole model trains at a low learning rate.
   - **`both`** (default): head, then fine-tuning, in one run.
4. **Evaluates on test**, then logs each phase as its own W&B run: training curves, a confusion matrix, per-class accuracy, and a model artifact.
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
| `data_details.json` | Dataset location, data source (`gcsfuse` or `local`), split sizes, preprocessing, command-line arguments |

## 1. Reproduce a Training Run

**Prerequisites**, in the `secrets` folder next to the repo folder (not committed):

- **`wandb.txt`**: your Weights & Biases API key, on one line. Required: the script stops if it finds no key (`WANDB_API_KEY` or the `WANDB_SECRETS` file).
- **`data-service-account.json`**: a GCP service account key that can read `gs://poisson-app/combined` and write under `gs://poisson-app/models/`. Not needed on a GCP VM with an attached service account (stack `docker-compose.gcp.yml`; see the [root README](../../README.md#running-on-a-gcp-vm)).

**Data:** by default, whatever the last `image-preprocessing` upload left in `gs://poisson-app/combined`. To train on a pinned version, use a [local copy](#training-on-a-local-copy-of-the-dataset---use-gcsfuse-false) fetched by DVC tag and record the tag. The documented run below used `dataset_v2`.

The root [`docker-compose.yml`](../../docker-compose.yml) has a `cnn-training` service (in the `pipelines` profile, so `docker compose up` doesn't start it) with FUSE access, the secrets, and the `experiments`, `figs` and `data` folders mounted. From the repo root (`Poisson/`):

```bash
docker compose build cnn-training
```

Full run on the defaults (`--phase both`, 15 + 10 epochs, about 3.5 hours on CPU):

```bash
docker compose run --rm cnn-training
```

Quick smoke test:

```bash
docker compose run --rm cnn-training python cnn_training.py --head-epochs 1 --ft-epochs 1
```

Rebuild after changing `cnn_training.py`, `pyproject.toml` or `uv.lock`: the image holds a copy of them.

**Where results go:**

- **Locally:** `src/cnn-training/experiments/experiment_<timestamp>/` (files above).
- **GCS:** `gs://poisson-app/models/experiment_<timestamp>/`, the same files.
- **W&B:** project `ac215-poisson`, under the API key's default entity (the code sets no entity), one run per phase: `MobileNetV2_head_only` and `MobileNetV2_finetuning`, tagged with the phase. Each run has the training curves (`training_curves`), the confusion matrix (`confusion_matrix`, W&B only), per-class accuracy, the model artifact, and the console output of the active run (Logs tab: training, evaluation and the classification report; not the mount, data loading or upload).
- **Sample image grid** (`sample_images.png`, only with `--eda`): `src/cnn-training/figs/`.

The script writes no log file itself. To keep the full console log, pipe it into the mounted `experiments` folder:

```bash
docker compose run --rm cnn-training python cnn_training.py --phase both --eda 2>&1 | tee "src/cnn-training/experiments/run_$(date +%Y%m%d_%H%M%S).log"
```

## 2. Other Ways to Run

### Training on a local copy of the dataset (`--use-gcsfuse false`)

Through gcsfuse, every run reads every image from GCS (`dataset_v2`: 57,627 files, 1.3 GB). To avoid that when iterating, download the dataset once into `src/cnn-training/data/` (in `.gitignore` and `.dockerignore`) and train from it:

```bash
docker compose run --rm cnn-training python cnn_training.py --use-gcsfuse false --head-epochs 1 --ft-epochs 1
```

`entrypoint.sh` then skips the mount and the script reads `LOCAL_DATA_DIR` (`/app/data`, where Compose mounts `src/cnn-training/data/` read-only). Models are still uploaded to the bucket, runs still log to W&B, and `--prev-experiment` still downloads the head model from the bucket.

`src/cnn-training/data/` must contain `labels.json`, `manifest.csv` and `images/{train,val,test}/` directly. Fill it with one of these, from the repo root.

The latest dataset in the bucket (needs the gcloud CLI, logged in with access to `poisson-app`):

```bash
gcloud storage rsync --recursive gs://poisson-app/combined src/cnn-training/data
```

A pinned version with DVC (needs `pip install dvc dvc-gs` and GCP credentials; the path and tags are explained in [`image-preprocessing`](../image-preprocessing/README.md#retrieve-a-dataset-version)):

```bash
dvc get https://github.com/Poisson-FishApp/AC215_Poisson image-preprocessing/data/processed/combined --rev dataset_v2 -o src/cnn-training/data --force
```

A local `image-preprocessing` run, with no bucket reads at all:

```bash
cp -R src/image-preprocessing/data/processed/combined/. src/cnn-training/data/
```

Replace the folder when a new dataset version is released.

### Running with `docker run`

The same as Compose, from this folder:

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

`--cap-add SYS_ADMIN --device /dev/fuse` lets gcsfuse mount the bucket. gcsfuse mounts only the `combined/` folder (`GCS_DATA_PREFIX`), so the mount point itself is `DATASET_ROOT`.

With a local copy, drop the FUSE options and the `GCS_*`/`DATASET_ROOT` variables and mount the data instead:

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
| `--prev-experiment` | | Required with `--phase finetuning`: an experiment folder under `gs://poisson-app/models/` whose head to fine-tune, e.g. `experiment_1792445549` |
| `--eda` | off | Print dataset metrics and save a sample image grid to `./figs` |
| `--use-gcsfuse` | `true` | `false`: skip the mount and read the local copy at `LOCAL_DATA_DIR` |

Fine-tuning a head from an earlier run:

```bash
docker compose run --rm cnn-training python cnn_training.py --phase finetuning --prev-experiment experiment_1792445549
```

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `GCS_BUCKET` | `poisson-app` | Bucket that gcsfuse mounts (`entrypoint.sh`) |
| `GCS_DATA_PREFIX` | `images` | Folder in the bucket to mount. **Compose sets it to `combined`.** Empty mounts the whole bucket. |
| `DATA_DIR` | `/mnt/data` | Mount point |
| `DATASET_ROOT` | `$DATA_DIR/combined` | Folder with `labels.json` and `images/`. **Compose sets it to `/mnt/data`** to match `GCS_DATA_PREFIX=combined`. |
| `LOCAL_DATA_DIR` | `/app/data` | Dataset folder used with `--use-gcsfuse false` |
| `MODEL_OUTPUT_PREFIX` | `models` | Bucket folder that experiments are uploaded to |
| `EXPERIMENTS_DIR` | `experiments` | Local output folder |
| `WANDB_API_KEY` | | W&B key. If unset, it's read from `WANDB_SECRETS`. |
| `WANDB_SECRETS` | `../../../secrets/wandb.txt` | Path to a file with the W&B key (Compose: `/secrets/wandb.txt`) |
| `WANDB_PROJECT` | `poisson-fishapp` | Unused: runs go to the W&B project `ac215-poisson` (`start_run` uses `PROJECT_ID`) |
| `SKIP_MOUNT` | `0` | `1` skips the gcsfuse mount, e.g. for a debugging shell: `docker run -it -e SKIP_MOUNT=1 poisson-cnn bash` |

The upload bucket and GCP project (`poisson-app`, `ac215-poisson`) are constants at the top of `cnn_training.py`; `GCS_BUCKET` only changes what gcsfuse mounts.

## 3. Training Run: `experiment_1792467904`

The first full training run: the defaults (15 head epochs, then 10 fine-tuning epochs) on CPU in Docker, on `dataset_v2`. `cnn-deploy` serves its fine-tuned model unless a newer run has been uploaded since (pin `MODEL_EXPERIMENT` there to be sure).

This run predates the `Rescaling` layer: its model received [0, 1] pixels directly. `cnn-deploy` feeds [0, 1] either way, so old and new models both load and serve.

### Logs

| File | Contents |
|---|---|
| [`logs/output.log`](logs/output.log) | Console output of the **fine-tuning** phase, from the W&B run `MobileNetV2_finetuning` (Files tab): per-epoch loss and accuracy, test evaluation, and the per-class classification report |
| [`logs/media_images_training_curves_10_bcad375aac26f77e3a6e.png`](logs/media_images_training_curves_10_bcad375aac26f77e3a6e.png) | Fine-tuning loss and accuracy curves, from the same W&B run |

The head phase's numbers below come from `MobileNetV2_head_only_train_history.json` and `MobileNetV2_head_only_model_metrics.json` in `gs://poisson-app/models/experiment_1792467904/`; the run's settings and split sizes are in `data_details.json` in the same folder.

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

- **MobileNetV2 with ImageNet weights:** a small network (the saved fine-tuned model is 24 MB) that runs fast enough on CPU to serve in `cnn-deploy`. Transfer learning suits a dataset of about 40k training images, too small to train a CNN from scratch.
- **Head first, then fine-tuning:** the new head starts with random weights; training it on a frozen base first stops its large early gradients from overwriting the pretrained features. Fine-tuning then adapts the top 30 base layers at a 100x lower learning rate (1e-5 against 1e-3).
- **BatchNorm layers stay frozen during fine-tuning:** with batches of 32, updating BatchNorm statistics would replace ImageNet's stable running averages with noisy per-batch estimates.
- **Small head (pooling -> Dense 128 -> softmax):** keeps the new parameters low (167k trainable in the head phase) to limit overfitting.
- **`resize_with_pad` to 224x224:** fish are long and thin and crops vary widely in aspect ratio. Padding keeps body proportions, which help tell species apart.
- **Adam, categorical cross-entropy, batch size 32, 15 + 10 epochs:** standard baseline values for a first full run, to see where validation performance levels off.
- **Separate W&B runs and bucket uploads per phase:** each phase can be compared and served on its own, and a crash in fine-tuning doesn't lose the head model.

### What the logs show

- **The model overfits from the first epoch.** In the head phase, validation loss is lowest after epoch 1 (1.73) and rises to 3.98 by epoch 15 while training loss keeps falling; validation accuracy stays at 57-60%. In fine-tuning, training accuracy climbs from 97.5% to 99.9% while validation loss rises from 4.03 to 4.66.
- **Fine-tuning added almost nothing:** +1 point of test accuracy for 81 more minutes. The saved model is the last epoch's, not the best, because there's no early stopping or checkpointing.
- **The gap from epoch 1 (75% train against 59% val) points at the data.** Fishnet's train split has many near-identical video frames from the same catch event, while val and test hold whole unseen catch events (see [`image-preprocessing`](../image-preprocessing/README.md)). Training accuracy rewards memorising catch events; validation measures generalising to new ones.
- **Kaggle classes score 94-100%, but that's optimistic.** They are sharp photos on a blue tray, easy to tell apart from Fishnet's blurry deck-camera frames, and each class's test set comes from only 7-8 source photos.
- **The three tunas get confused.** Albacore has 65% recall at 38% precision: many bigeye (12% recall) and yellowfin (38%) are predicted as albacore.
- **Rare classes are mostly missed:** the seven classes with 24-244 test images have 7-18% recall.
- **The model over-predicts `non_fish`:** 94% recall but 65% precision, which matches `cnn-deploy` labelling a clear mahi-mahi photo `non_fish`.
- **Training is slow on CPU:** 300-430 ms per step, about 8 minutes per epoch, 3.4 hours in total. Test evaluation took 13 minutes because images are read through the gcsfuse mount without caching.
- The `shuffle=True was passed, but will be ignored` warning at the top of the log is harmless: the training dataset is already shuffled in `_create_tf_data`.

### Next steps

In rough order of expected impact for the effort:

1. **Early stopping and best-model checkpointing** on `val_loss` (`keras.callbacks.EarlyStopping(restore_best_weights=True)`): the head phase would stop after a few epochs and keep the best model.
2. **Regularisation:** data augmentation (flips, small rotations, zoom/crop, brightness and contrast) as Keras preprocessing layers; the commented-out `Dropout` line in `build_mobilenet_model`; label smoothing.
3. **Retrain with the `Rescaling` layer.** `experiment_1792467904` fed [0, 1] pixels to weights that expect [-1, 1].
4. **Class imbalance:** class weights in `model.fit`, or merge or drop classes whose test sets are too small to measure (great_barracuda 24 test images, wahoo 61, escolar 71).
5. **Tuna confusion:** check the W&B confusion matrix; try higher input resolution or a larger base network (e.g. EfficientNet), or a single `tuna` class if regulations treat them alike.
6. **Fine-tune more, or not at all:** unfreeze more (`--unfreeze-last 0`) together with augmentation and early stopping, or skip fine-tuning until the head stops overfitting.
7. **Close the gap to real user photos.** Training crops are single fish; the app receives photos of anglers holding fish. Add photos of that kind, and crop to the fish before classifying (the [`fish-detection`](../fish-detection/README.md) detector now exists; `cnn-deploy` can use it with `DETECTOR_MODEL`).
8. **Speed:** train from a local copy (`--use-gcsfuse false`) or `.cache()` the validation and test datasets, and train on a GPU (`docker-compose.gcp.yml` reserves the VM's GPUs only for the zero-shot services, not `cnn-training`).

`poisson_cnn.ipynb` is the original notebook version of this script.
