# Image Ingestion and Preprocessing for Fish Species Classification

Downloads raw image datasets, validates them, crops each fish, assigns leakage-safe train/val/test splits, merges everything into one folder per species (`images/<split>/<class>/`), uploads it to GCS and versions it with DVC. [`cnn-training`](../cnn-training/README.md) trains on the result.

## 0. Input Data

### a) A Large-Scale Fish Dataset

[Kaggle: crowww/a-large-scale-fish-dataset](https://www.kaggle.com/datasets/crowww/a-large-scale-fish-dataset) (Ulucan et al., ASYU 2020, CC BY 4.0). 9 seafood classes photographed at a supermarket in Izmir, Turkey: black sea sprat, gilt-head bream, horse mackerel, red mullet, red sea bream, sea bass, shrimp, striped red mullet, trout.

The download contains two versions, selected with `--source`:

| `--source` | Folder | Images | Notes |
|---|---|---|---|
| `augmented` (default) | `Fish_Dataset/` | 9,000 (1,000/class), 590x445 PNG | Pre-augmented by flipping and rotating. Includes binary segmentation masks (`* GT` folders). |
| `original` | `NA_Fish_Dataset/` | 430 (50/class, 30 trout), full-res JPEG/MPO | The source photos. Use these if you want to do your own augmentation during training. |

**The augmented images aren't independent.** Each class is 50 source photos (30 for trout), each expanded into a block of consecutive images (20 per photo, 34 for trout). Randomly splitting at the image level puts rotated copies of the same fish in train and test, which inflates test accuracy. The pipeline assigns every image a `group_id` for its source photo and splits by group.

The dataset also contains a few duplicated photos under different filenames (e.g. two gilt-head bream blocks are augmentations of the same photo). The `--manifest` step finds these with a flip/rotation-invariant color fingerprint of the fish pixels and merges their groups. Merged pairs are listed in `report.json`.

Images are cropped to the fish using the masks. Other quirks handled: the folder typo `Hourse Mackerel` -> `horse_mackerel`, inconsistent folder names between versions (`Gilt Head Bream` vs `Gilt-Head Bream`), MPO-format camera files, EXIF orientation, and one exact duplicate file in the originals.

### b) Fishnet Open Images v1.0.0

[fishnet.ai](https://www.fishnet.ai/download) (The Nature Conservancy, 2022, CC BY-SA 4.0). 144k frames from electronic-monitoring cameras on Pacific longline tuna vessels, with 549k bounding boxes, plus camera, sequence (catch event), and frame IDs and official train/val/test flags.

The pipeline **doesn't download the 36 GB zip**. It reads the 10 MB label CSV, picks the boxes to keep, and fetches only those frames from the zip with HTTP range requests (about 39k images, ~8 GB).

**If you already have Fishnet unzipped**, put it at `Poisson/fishnet/` (at the repo root, next to `src/`; already in `.gitignore`)

What happens to the labels:

- **Each box becomes one crop** (10% padding). One frame can produce several crops.
- **`non_fish`**: `Human`, `No fish` (whole-frame shots of empty deck), and `Water` boxes.
- **Dropped**: labels that aren't a species (`Unknown`, generic `Tuna`, `Marlin`) and boxes under 32 px.
- **Duplicate box IDs**: `bbox_id` isn't unique within a frame (~14k ID pairs hold two boxes). Pairs with the same label that overlap ≥70% are one fish labelled twice, so only one is kept (~1.4k dropped); the rest are different objects and each becomes its own crop, named `<img_id>_<bbox_id>_1` for the second.
- **Capped** at 5,000 train and 1,000 val/test crops per class, picked round-robin across sequences so the cap keeps many catch events instead of many near-identical frames of a few.

**The official splits leak.** 3,743 sequences have frames in more than one split (~9k test and ~10k val images), so val/test contain near-identical video frames of fish seen in training. 8 images have boxes flagged with different splits. The pipeline fixes this in two passes, always moving whole sequences so no catch event spans splits:

1. **Leak fix:** each leaked sequence goes wholly into the split most of its frames were in (ties go to train). Most leaked sequences are mostly train frames, so this alone left rare species with almost no val/test (shortbill spearfish: 218/181 official val/test boxes -> 0/7).
2. **Rebalance:** any class with less than half its target share in a split (70/15/15, capped at 1,000 val/test) gets whole sequences moved into that split, rarest classes first, smallest sequences first. Shortbill spearfish ends at 1,233/306/289 train/val/test crops; 887 sequences move in total. Settings: `FISHNET_SPLIT_TARGETS` and `FISHNET_REBALANCE_BELOW` in `datasets.py`; moves are logged in `selection_report.json`.

Because of step 2, val/test is no longer the official Fishnet split, so scores aren't directly comparable to published Fishnet results. Fishnet also contains a few byte-identical images under different IDs; duplicates are dropped.

Selection settings (`FISHNET_*`) are at the top of the Fishnet section in `datasets.py`. The selection stats are in `data/raw/fishnet/selection_report.json`.

### Combining the datasets

`--combine` merges both into one folder per class. Classes with the same canonical name (snake_case, plus `LABEL_ALIASES` in `datasets.py` for different names of the same species) share a folder. Classes with fewer than 100 train crops (`MIN_TRAIN_PER_CLASS` in `cli.py`) are dropped.

It also counts how many distinct photos or catch events make up each class's val and test, and warns when it's under 5 (`MIN_EVAL_GROUPS`). Crop counts can be misleading: 150 crops from 3 catch events are closer to 3 test examples than 150. Kaggle classes have only 7-8 source photos each in val and test (trout: 4), and some Fishnet classes (e.g. oilfish) have val/test from 1-3 catch events. Treat per-class scores for flagged classes (`thin_eval_classes` in `labels.json`) as rough.

The two datasets currently share no species. Fishnet crops are small, blurry deck-camera frames; Kaggle crops are sharp photos on a blue tray. A CNN can partly tell the datasets apart from image quality and background alone, so check per-class errors rather than only overall accuracy.

## 1. Preprocessing Container

**Requires `data-service-account.json` in the `secrets` folder next to the repo folder; see [Bucket Access](#3-bucket-access).** No Kaggle or Fishnet credentials are needed. A full run needs about 15 GB of free disk: ~3.3 GB Kaggle download, ~8 GB of Fishnet frames (none if you have a [local copy](#b-fishnet-open-images-v100)), plus crops.

The container is defined in the root `docker-compose.yml` (service `image-preprocessing-cli`), which sets the project ID, bucket (`GCS_BUCKET_NAME`) and key file, and mounts the whole repo at `/poisson` so DVC can find `.git`. Override the project or bucket with `GCP_PROJECT` / `IMAGE_BUCKET_NAME` in your shell or a root `.env` file.

Run the container with

```bash
sh docker-shell.sh --pipeline
```

to run every step for both datasets, then combine and upload. If you do not want to automatically start the pipeline, just run

```bash
sh docker-shell.sh
```

Both open a shell in the container, where each step can be run individually. By default steps run on all datasets (`--dataset all`). Use `--dataset large-scale-fish` or `--dataset fishnet` to run one, and `--source original` for the Kaggle originals.

### Download

```bash
python cli.py --download
```

Downloads raw data into `data/raw/`: Kaggle via `kagglehub`, Fishnet from your local copy if present, otherwise as described above. Re-running only fetches what's missing; if any Fishnet frames fail to download, run it again.

### Build Manifest

```bash
python cli.py --manifest
```

- Validates every image (unreadable files and exact duplicates are dropped and logged)
- Maps labels to canonical snake_case class names
- Assigns `group_id`s (Kaggle: source photo; Fishnet: catch sequence) and merges near-duplicate Kaggle groups
- Kaggle: splits **by group, stratified by label**, 70/15/15 train/val/test, seed 42. Fishnet: fixed official splits.
- Writes `manifest.csv` (one row per crop), `labels.json`, and `report.json`

### Process Images

```bash
python cli.py --process
```

Crops each fish (Fishnet: bounding box; Kaggle: mask) with 10% padding, converts to RGB, applies EXIF orientation, shrinks so the longest side is at most 512 px (never upscales), and saves as JPEG. Final resize/normalization/augmentation is left to the training code so it can match the pretrained model.

### Audit for Leakage

```bash
python cli.py --audit
```

Re-checks the processed crops and reports, per label:
- `group_spans_splits`: crops whose photo or catch event appears in more than one split. Should be 0.
- `cross_split_near_duplicates` (Kaggle only): crops with a near-identical crop in a different split. Should be 0.
- `nn_in_other_group` (Kaggle augmented only): share of crops whose closest match is outside their own group. Should be ~0; if not, the grouping assumptions above no longer hold.

### Combine

```bash
python cli.py --combine
```

Builds `data/processed/combined/` from the processed datasets (hard links, so no extra disk space).

### Upload to GCS

```bash
python cli.py --upload                              # combined/
python cli.py --upload --dataset large-scale-fish   # one dataset
```

Mirrors `data/processed/<path>/` to `gs://$GCS_BUCKET_NAME/<path>/`. Skipped if `GCS_BUCKET_NAME` is empty.

- Files the bucket already has with the same content (MD5) are skipped, so re-runs only send what changed.
- Files in the bucket that no longer exist locally are deleted, e.g. a crop that moved from `train/` to `val/` between runs. Otherwise old copies would linger and leak into the wrong split. Deletion only happens if every upload succeeded, and is safe to re-run.

The bucket folder is always the latest run; for a fixed version to train on, see [Data Versioning with DVC](#2-data-versioning-with-dvc).

## 2. Data Versioning with DVC

The goal: **create reproducible versions of the dataset.** `gs://poisson-app/combined/` is overwritten every time the pipeline runs, so it only ever holds the latest data. With DVC, each release of `combined/` gets a Git tag, so you can retrieve a specific version of the dataset instead of relying on whichever files happen to be in the bucket today, and every trained model can name the exact data it was trained on.


### Set up

These commands were run once inside the container and their output is committed in `.dvc/`. Do not run them again.

```bash
dvc init --subdir                                     # DVC config lives in src/image-preprocessing/, not the repo root
dvc remote add -d poisson gs://poisson-app/dvc_store  # where DVC pushes dataset versions
dvc config cache.type hardlink,copy                   # hard-link instead of copying the dataset into the cache
```
#### Notes on DVC here (Compared to tutorial in class for reference)

- **No `gcsfuse` mount.** The tutorial versions images that already sit in a bucket folder. Here the pipeline creates the data locally, so DVC versions `data/processed/combined/` straight from disk before it is uploaded.
- **One container.** DVC is installed in the preprocessing container, which mounts the whole repo (`.:/poisson` in the root `docker-compose.yml`, service `image-preprocessing-cli`) so DVC can find `.git`.
- **Hard-link cache.** DVC normally keeps a second copy of every file in its cache. Hard links avoid doubling the disk space. Files under `combined/` become read-only; re-running the pipeline still works because it deletes and rewrites them.

### Create the first dataset version

Run the pipeline to build `data/processed/combined/`:

```bash
sh docker-shell.sh --pipeline
```

#### Add the dataset to DVC

Inside the container, tell DVC to track the dataset:

```bash
dvc add data/processed/combined
```

DVC creates a small `combined.dvc` metadata file describing the exact state of the dataset (a hash of every file, the file count, and the total size).

#### Push the dataset to GCS

Upload the DVC-tracked dataset files:

```bash
dvc push
```

You can now open the bucket and inspect the `dvc_store` folder.

#### Update Git to track the DVC metadata

Run these commands **outside the container**, from the repo root:

```bash
git status
git add src/image-preprocessing/data/processed/combined.dvc
git commit -m "Track dataset v1 with DVC"
git tag -a dataset_v1 -m "Dataset v1: Kaggle augmented + Fishnet v100"
git push --atomic origin main dataset_v1
```
(Important to tag the commit!! The whole point of DVC)

### Create an updated dataset version

Whenever the dataset changes (a new source, different filtering or caps, a fixed label), re-run the pipeline and repeat the same steps with the next version number.

Inside the container:

```bash
dvc add data/processed/combined
dvc push
```

Outside the container:

```bash
git status
git add src/image-preprocessing/data/processed/combined.dvc
git commit -m "Track dataset v2 with DVC"
git tag -a dataset_v2 -m "Dataset v2: <what changed>"
git push --atomic origin main dataset_v2
```

> Only changed files are uploaded; DVC skips files `dvc_store` already has.

### Retrieve a dataset version

To restore a specific version locally, check out its tag and pull the data:

```bash
git checkout dataset_v1        # outside the container
dvc pull                       # inside the container: restores data/processed/combined/
git checkout main              # outside, when done
```

Without the container (e.g. in Colab or the training container), after `pip install dvc dvc-gs` and authenticating to GCP (`gcloud auth application-default login`, with read access to the bucket):

```bash
dvc get https://github.com/Poisson-FishApp/Poisson image-preprocessing/data/processed/combined \
    --rev dataset_v1 -o combined
```

The path must be where `combined.dvc` was at that tag. `dataset_v1` and `dataset_v2` predate the move into `src/`, so they use `image-preprocessing/data/processed/combined`; versions tagged after the move use `src/image-preprocessing/data/processed/combined`.

When reporting results, note the dataset tag the model was trained on.

## 3. Bucket Access

Processed data lives in `gs://poisson-app` in the `ac215-poisson` project:

```
gs://poisson-app/combined/                     # latest run: images/, manifest.csv, labels.json
gs://poisson-app/dvc_store/                    # DVC versions of combined/ (see Data Versioning with DVC)
gs://poisson-app/large-scale-fish/augmented/   # Kaggle only (if uploaded separately)
```

### Running the container (uploading)

The container authenticates as `data-service-account@ac215-poisson.iam.gserviceaccount.com`, which has Storage Object Admin on this bucket only.

1. Get the key file `data-service-account.json` from a project owner.
2. Save it as `secrets/data-service-account.json` next to the repo folder: if the repo is at `~/Poisson`, the key goes in `~/secrets/`. Keep the repo out of iCloud-synced folders (Desktop/Documents): Docker can't read files iCloud has offloaded. The root `docker-compose.yml` mounts that folder at `/secrets` in the container. (On a GCP VM with an attached service account, no key is needed; see `docker-compose.gcp.yml`.)
3. Run `sh docker-shell.sh --pipeline`.

### Browsing or downloading the data (your own Google account)

Ask project owner to grant your Google account access to the bucket:

In the GCP console go to Cloud Storage → `poisson-app` → Permissions → Grant access.

Then browse at https://console.cloud.google.com/storage/browser/poisson-app.


## 4. Output

```
data/processed/
├── combined.dvc                                # DVC pointer to the current version (tracked in git)
├── combined/                                   # use this for training
│   ├── images/{train,val,test}/<label>/<dataset>__<crop>.jpg
│   ├── manifest.csv    # image_path, label, label_id, split, dataset, group_id, raw_label, source_path
│   └── labels.json     # class_to_idx (same order as ImageFolder), per-class counts, dropped classes
├── large-scale-fish/augmented/                 # per-dataset outputs
│   ├── images/{train,val,test}/<label>/00001.jpg
│   ├── masks/{train,val,test}/<label>/00001.png
│   ├── manifest.csv, labels.json, report.json, audit.json
└── fishnet/v100/
    ├── images/{train,val,test}/<label>/<img_id>_<bbox_id>.jpg
    └── manifest.csv, labels.json, report.json, audit.json
```

The layout is the standard `images/<split>/<class>/` tree, so it loads with `torchvision.datasets.ImageFolder` or `keras.utils.image_dataset_from_directory`. The project's training code ([`cnn-training`](../cnn-training/README.md)) reads it with `tf.data` from the gcsfuse mount of `gs://poisson-app/combined`.

## 5. Train / Val / Test Split

How each dataset is split:

- **Kaggle:** split by the pipeline, 70/15/15, stratified by species, seed 42. Splitting is by source photo (`group_id`), so all ~20 flipped/rotated copies of one photo land in the same split; that's why the result isn't exactly 70/15/15.
- **Fishnet:** starts from the official splits, then (1) puts each of the 3,743 leaked catch sequences wholly into the split most of its frames were in, and (2) moves whole sequences so every class gets about its 70/15/15 share (887 sequences). See [Fishnet](#b-fishnet-open-images-v100) above.

The audit confirms no photo or catch sequence appears in more than one split (`group_spans_splits` = 0 for every class).

### `dataset_v2` (current)

Git tag `dataset_v2` (DVC: `data/processed/combined.dvc`): Kaggle augmented + Fishnet v100 with leak-free, rebalanced splits. **25 classes** (9 Kaggle, 15 Fishnet species, plus `non_fish`), **57,627 crops**, 1.27 GB.

| Dataset | Train | Val | Test | Total |
|---|---|---|---|---|
| Kaggle (large-scale-fish) | 6,228 (69.2%) | 1,376 (15.3%) | 1,396 (15.5%) | 9,000 |
| Fishnet | 34,384 (70.7%) | 7,204 (14.8%) | 7,039 (14.5%) | 48,627 |
| **Combined** | **40,612 (70.5%)** | **8,580 (14.9%)** | **8,435 (14.6%)** | **57,627** |

Changes from v1: no class has an empty split anymore (v1's shortbill spearfish had 0 val); oilfish is in (enough train crops after rebalancing) and Indo-Pacific sailfish is out (129 crops total isn't enough for 100 train plus val/test). Per-class counts are in `combined/labels.json`.

### `dataset_v1` (superseded)

Git tag `dataset_v1`: same sources, 25 classes, 55,276 crops. Fishnet's leaked sequences were moved entirely into train, which left some rare species with almost no val/test (shortbill spearfish: 0 val, 7 test). Use v2.

### Notes for training
- Class sizes are uneven. `non_fish`, albacore and the yellowfin/bigeye/skipjack tunas have about 4,750-4,980 train crops each, Kaggle classes ~700, and great barracuda 109. Consider class weights or a weighted sampler (not done yet in `cnn-training`).
- Every class has train, val, and test crops, so folder-based loaders number classes the same in every split, matching `class_to_idx` in `labels.json`.
- Two classes have val/test from very few distinct fish (`thin_eval_classes` in `labels.json`), so treat their per-class scores as rough:
    oilfish: val from 3 catch events, test from 1
    trout: val and test from 4 source photos each
- Smallest eval sets by crop count: great barracuda (33 val, 24 test), wahoo (61 test), oilfish (73 test).
