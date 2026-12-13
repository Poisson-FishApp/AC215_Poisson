# Image Preprocessing

Downloads the raw image datasets, validates them, crops each fish, assigns leakage-safe train/val/test splits, merges everything into one folder per species (`images/<split>/<class>/`), uploads it to GCS and versions it with DVC. [`cnn-training`](../cnn-training/README.md) trains on the result, [`zero-shot`](../zero-shot/README.md)'s `evaluate.py` scores BioCLIP 2 on its test splits, and [`fish-detection`](../fish-detection/README.md) builds its detector dataset from the raw Fishnet and iNaturalist downloads.

## Input data

Three datasets, each selected with `--dataset` (default `all`: every dataset in `COMBINE_SOURCES` in `cli.py`). No Kaggle, Fishnet or iNaturalist credentials are needed.

### A Large-Scale Fish Dataset (`large-scale-fish`)

[Kaggle: crowww/a-large-scale-fish-dataset](https://www.kaggle.com/datasets/crowww/a-large-scale-fish-dataset) (Ulucan et al., ASYU 2020, CC BY 4.0). 9 seafood classes photographed at a supermarket in Izmir, Turkey: black sea sprat, gilt-head bream, horse mackerel, red mullet, red sea bream, sea bass, shrimp, striped red mullet, trout.

| `--source` | Folder | Images | Notes |
|---|---|---|---|
| `augmented` (default; always used by `--dataset all`) | `Fish_Dataset/` | 9,000 (1,000/class), 590x445 PNG | Pre-augmented by flipping and rotating, with binary segmentation masks (`* GT` folders) |
| `original` | `NA_Fish_Dataset/` | 430 (50/class, 30 trout), full-res JPEG/MPO | The source photos |

- **The augmented images aren't independent.** Each class is 50 source photos (30 for trout), each expanded into a block of 20 consecutive images (34 for trout). An image-level split would put rotated copies of the same fish in train and test, so every image gets a `group_id` for its source photo and splits are by group.
- A few photos are duplicated under different filenames. `--manifest` finds them with a flip/rotation-invariant color fingerprint of the fish pixels and merges their groups (listed in `report.json`).
- Images are cropped to the fish using the masks. Folder-name quirks (`Hourse Mackerel`, `Gilt Head Bream` vs `Gilt-Head Bream`), MPO files, EXIF orientation and one exact duplicate are handled.

### Fishnet Open Images v1.0.0 (`fishnet`)

[fishnet.ai](https://www.fishnet.ai/download) (The Nature Conservancy, 2022, CC BY-SA 4.0). 144k frames from electronic-monitoring cameras on Pacific longline tuna vessels, with 549k bounding boxes, camera, sequence (catch event) and frame IDs, and official train/val/test flags.

The pipeline doesn't download the 36 GB zip. It reads the 10 MB label CSV, picks the boxes to keep, and fetches only those frames from the zip with HTTP range requests (about 39k images, ~8 GB). An unzipped local copy at `Poisson/fishnet/` (repo root, in `.gitignore`; override with `FISHNET_LOCAL_DIR`) is used instead if present.

- **Each box becomes one crop** (10% padding); one frame can produce several.
- **`non_fish`**: `Human`, `No fish` (empty deck) and `Water` boxes.
- **Dropped**: non-species labels (`Unknown`, generic `Tuna`, `Marlin`), boxes under 32 px, and byte-identical images under different IDs.
- **Duplicate box IDs**: `bbox_id` isn't unique within a frame. Same-label pairs overlapping >= 70% are one fish labelled twice and kept once (~1.4k dropped); other pairs become separate crops (the second named `<img_id>_<bbox_id>_1`).
- **Capped** at 5,000 train and 1,000 val/test crops per class, picked round-robin across sequences so the cap keeps many catch events rather than many frames of a few.

**The official splits leak.** 3,743 sequences have frames in more than one split, so val/test contain near-identical frames of fish seen in training. The pipeline fixes this in two passes, always moving whole sequences:

1. **Leak fix:** each leaked sequence goes wholly into the split most of its frames were in (ties go to train). This alone leaves rare species with almost no val/test (shortbill spearfish: 0 val, 7 test).
2. **Rebalance:** any class with less than half its target share in a split (70/15/15, capped at 1,000 val/test) gets whole sequences moved into that split, rarest classes and smallest sequences first. Shortbill spearfish ends at 1,233/306/289 train/val/test crops; 887 sequences move in total.

So val/test are not the official Fishnet split, and scores aren't directly comparable to published Fishnet results. Settings (`FISHNET_*`) are at the top of the Fishnet section in `datasets.py`; selection stats and sequence moves are in `data/raw/fishnet/selection_report.json`.

### iNaturalist (`inaturalist`)

Research-grade observations of the tier 1 and 2 species in `beta_species.csv` (the app's regulation species list; 74 species; override with `INAT_SPECIES_CSV`). Metadata comes from the iNaturalist API (one request per second); photos come from the `inaturalist-open-data` bucket, so only CC0, CC-BY and CC-BY-NC photos are used.

- **Class names:** the species' `existing_cnn_class` if it has one (e.g. `yellowfin_tuna`), otherwise its common name in snake_case. All sharks map to one `shark` class, fetched round-robin so no species dominates.
- **One photo per observation** (later photos are often habitat or bait shots); species with fewer than 1,500 API results keep up to 3. A photo attached to several observations is kept once.
- **Splits are by observation**, 70/15/15, capped at 5,000 train and 1,000 val/test per class. Classes with fewer than 7 observations go entirely to train.
- **No crop:** these are angler and in-situ photos without boxes, so the whole photo is the example.
- Selection (about 20 minutes of rate-limited paging) is cached in `data/raw/inaturalist/selected_photos.csv`; delete it to reselect. Stats are in `selection_report.json`, failed downloads in `fetch_errors.json`. Settings (`INAT_*`) are in `datasets.py`.

### Combining the datasets

`--combine` merges the datasets into one folder per class. Classes with the same canonical name (snake_case, plus `LABEL_ALIASES` in `datasets.py`: `trout` -> `rainbow_trout`, `indo_pacific_sailfish` -> `sailfish`, ...) share a folder. Classes with fewer than 100 train crops (`MIN_TRAIN_PER_CLASS` in `cli.py`) are dropped.

It also warns when a class's val or test comes from fewer than 5 distinct photos or catch events (`MIN_EVAL_GROUPS`): 150 crops from 3 catch events are closer to 3 test examples than 150. Treat per-class scores for these classes (`thin_eval_classes` in `labels.json`) as rough.

iNaturalist overlaps with Fishnet (e.g. `yellowfin_tuna`, `swordfish`, `shark`) and Kaggle (`rainbow_trout`); Kaggle and Fishnet share no species. The sources look very different (blurry deck-camera frames, sharp photos on a blue tray, handheld angler photos), and a model can partly tell them apart by image quality and background, so check per-class errors, not only overall accuracy.

## Running it

Requires `data-service-account.json` in the `secrets` folder next to the repo folder (see [Bucket access](#bucket-access)). Disk: the combined dataset alone is 13.2 GB, on top of the raw downloads (~3.3 GB Kaggle, ~8 GB of Fishnet frames unless you have a local copy) and the per-dataset crops.

The container is the `image-preprocessing-cli` service in the root `docker-compose.yml`, which sets the project, bucket (`GCS_BUCKET_NAME`) and key file, and mounts the whole repo at `/poisson` so DVC can find `.git`. Override the project or bucket with `GCP_PROJECT` / `IMAGE_BUCKET_NAME` in your shell or a root `.env`. From this folder:

```bash
sh docker-shell.sh --pipeline   # every step for all datasets, then combine and upload; leaves a shell open
sh docker-shell.sh              # just a shell in the container
```

Each step can also be run on its own in the container. Steps run on all datasets unless you pass `--dataset large-scale-fish`, `fishnet` or `inaturalist`.

| Step | Does |
|---|---|
| `python cli.py --download` | Downloads raw data into `data/raw/` (Kaggle via `kagglehub`, Fishnet as above, iNaturalist photos). Re-running fetches only what's missing; run it again if any downloads failed |
| `python cli.py --manifest` | Validates every image (unreadable files and exact duplicates are dropped and logged), maps labels to canonical class names, assigns `group_id`s (Kaggle: source photo; Fishnet: catch sequence; iNaturalist: observation) and splits. Kaggle splits by group, stratified by label, 70/15/15, seed 42; Fishnet and iNaturalist use the splits fixed during selection. Writes `manifest.csv`, `labels.json`, `report.json` |
| `python cli.py --process` | Crops each fish with 10% padding (Fishnet: box; Kaggle: mask; iNaturalist: whole photo), converts to RGB, applies EXIF orientation, shrinks the longest side to at most 512 px (never upscales), saves as JPEG. Final resizing, normalization and augmentation are left to the training code |
| `python cli.py --audit` | Re-checks the processed crops per label: `group_spans_splits` (a photo, catch event or observation in more than one split; should be 0), `cross_split_near_duplicates` (Kaggle; should be 0), `nn_in_other_group` (Kaggle augmented: share of crops whose closest match is outside their group; should be ~0) |
| `python cli.py --combine` | Builds `data/processed/combined/` from the processed datasets (hard links, no extra disk) |
| `python cli.py --upload [--dataset NAME]` | Mirrors `data/processed/<path>/` (`combined/` by default) to `gs://$GCS_BUCKET_NAME/<path>/`. Skips files already there with the same MD5, and deletes bucket files that no longer exist locally (only if every upload succeeded), so old copies can't leak into the wrong split. Skipped if `GCS_BUCKET_NAME` is empty |

## Output

```
data/processed/
├── combined.dvc                                # DVC pointer to the current version (tracked in git)
├── combined/                                   # use this for training
│   ├── images/{train,val,test}/<label>/<dataset>__<crop>.jpg
│   ├── manifest.csv    # image_path, label, label_id, split, dataset, group_id, raw_label, source_path
│   └── labels.json     # class_to_idx (same order as ImageFolder), per-class counts, dropped and thin-eval classes
├── large-scale-fish/augmented/                 # per-dataset outputs
│   ├── images/{train,val,test}/<label>/00001.jpg
│   ├── masks/{train,val,test}/<label>/00001.png
│   └── manifest.csv, labels.json, report.json, audit.json
├── fishnet/v100/
│   ├── images/{train,val,test}/<label>/<img_id>_<bbox_id>.jpg
│   └── manifest.csv, labels.json, report.json, audit.json
└── inaturalist/beta/
    ├── images/{train,val,test}/<label>/<photo_id>.jpg
    └── manifest.csv, labels.json, report.json, audit.json
```

The standard `images/<split>/<class>/` tree loads with `torchvision.datasets.ImageFolder` or `keras.utils.image_dataset_from_directory`. `cnn-training` reads it with `tf.data`, from a gcsfuse mount of `gs://poisson-app/combined` or a local copy.

## Data versioning with DVC

`gs://poisson-app/combined/` always holds the latest run. Each dataset version is recorded in `data/processed/combined.dvc` and given a Git tag, so it can be retrieved and every trained model can name the data it used. DVC was set up once with `dvc init --subdir` (config in this folder), the remote `gs://poisson-app/dvc_store`, and `cache.type hardlink,copy` (no second copy of every file; files under `combined/` become read-only, which the pipeline handles by deleting and rewriting them). DVC runs in the preprocessing container and versions `combined/` straight from local disk, with no gcsfuse mount.

### Versions

| Version | Retrieve with | Contents |
|---|---|---|
| `dataset_v1` | `--rev dataset_v1` | Kaggle augmented + Fishnet v100, 25 classes, 55,276 crops. Leaked Fishnet sequences moved into train, leaving some rare species without val/test. Use v2 or later |
| `dataset_v2` | `--rev dataset_v2` | Kaggle augmented + Fishnet v100 with leak-free, rebalanced splits. 25 classes (9 Kaggle, 15 Fishnet species, `non_fish`), 57,627 crops, 1.27 GB. Used by the documented `cnn-training` run |
| untagged | `--rev 2a5220a93` | Kaggle augmented + Fishnet v100 + iNaturalist. 77 classes, 206,617 crops, 13.2 GB. The current `combined.dvc`; per-class counts are in its `labels.json` |

`dataset_v2` split sizes (by group, so not exactly 70/15/15; the audit confirms `group_spans_splits` = 0 for every class):

| Dataset | Train | Val | Test | Total |
|---|---|---|---|---|
| Kaggle (large-scale-fish) | 6,228 (69.2%) | 1,376 (15.3%) | 1,396 (15.5%) | 9,000 |
| Fishnet | 34,384 (70.7%) | 7,204 (14.8%) | 7,039 (14.5%) | 48,627 |
| **Combined** | **40,612 (70.5%)** | **8,580 (14.9%)** | **8,435 (14.6%)** | **57,627** |

Notes on `dataset_v2`: class sizes are uneven (`non_fish`, albacore and the yellowfin/bigeye/skipjack tunas have ~4,750–4,980 train crops each, Kaggle classes ~700, great barracuda 109); oilfish and trout are thin-eval classes (val/test from 1–4 catch events or source photos); the smallest eval sets are great barracuda (33 val, 24 test), wahoo (61 test) and oilfish (73 test).

### Create a dataset version

After running the pipeline, inside the container:

```bash
dvc add data/processed/combined   # writes combined.dvc: the dataset's hash, file count and size
dvc push                          # uploads only files dvc_store doesn't have
```

Then outside the container, from the repo root (tagging is what makes the version retrievable):

```bash
git add src/image-preprocessing/data/processed/combined.dvc
git commit -m "Track dataset vN with DVC"
git tag -a dataset_vN -m "Dataset vN: <what changed>"
git push --atomic origin main dataset_vN
```

### Retrieve a dataset version

With the container: `git checkout dataset_v2` outside it, `dvc pull` inside it to restore `data/processed/combined/`, then `git checkout main` when done.

Without the container (e.g. Colab or the training container), after `pip install dvc dvc-gs` and `gcloud auth application-default login` with read access to the bucket:

```bash
dvc get https://github.com/Poisson-FishApp/AC215_Poisson image-preprocessing/data/processed/combined --rev dataset_v2 -o combined
```

The path must be where `combined.dvc` was at that revision: `image-preprocessing/data/processed/combined` for `dataset_v1` and `dataset_v2`, `src/image-preprocessing/data/processed/combined` for later revisions. When reporting results, note the dataset version the model was trained on.

## Bucket access

Processed data lives in `gs://poisson-app` in the `ac215-poisson` project:

```
gs://poisson-app/combined/                     # latest run: images/, manifest.csv, labels.json
gs://poisson-app/dvc_store/                    # DVC versions of combined/
gs://poisson-app/large-scale-fish/augmented/   # one dataset (if uploaded separately)
```

- **The container** authenticates as `data-service-account@ac215-poisson.iam.gserviceaccount.com` (Storage Object Admin on this bucket only). Get `data-service-account.json` from a project owner and save it in `secrets/` next to the repo folder (repo at `~/Poisson` → key in `~/secrets/`). Keep the repo out of iCloud-synced folders: Docker can't read files iCloud has offloaded. On a GCP VM with an attached service account, no key is needed (`docker-compose.gcp.yml`).
- **To browse with your own Google account**, ask a project owner to grant access (Cloud Storage → `poisson-app` → Permissions), then open https://console.cloud.google.com/storage/browser/poisson-app.
