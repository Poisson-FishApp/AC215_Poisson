# Image Ingestion and Preprocessing for Fish Species Classification

Downloads raw image datasets, validates them, assigns leakage-safe train/val/test splits, and writes training-ready images plus a manifest.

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

Other quirks handled: the folder typo `Hourse Mackerel` -> `horse_mackerel`, inconsistent folder names between versions (`Gilt Head Bream` vs `Gilt-Head Bream`), MPO-format camera files, EXIF orientation, and one exact duplicate file in the originals.

## 1. Preprocessing Container

**Update `GCP_PROJECT` and `GCS_BUCKET_NAME` in `docker-shell.sh` and check the location of the secrets folder for docker-compose.yml.** No Kaggle credentials are needed for this public dataset.

Run the container with

```bash
sh docker-shell.sh --pipeline
```

to run download, manifest, process, audit, and upload. If you do not want to automatically start the pipeline, just run

```bash
sh docker-shell.sh
```

Each step can then be run individually. All steps accept `--source augmented|original` and `--dataset large-scale-fish`.

### Download

```bash
python cli.py --download
```

Downloads the raw dataset (~3.2 GB) into `data/raw/` via `kagglehub`. Re-running uses the cache.

### Build Manifest

```bash
python cli.py --manifest
```

- Validates every image (unreadable files and exact duplicates are dropped and logged)
- Normalizes labels to snake_case and assigns `label_id`s
- Assigns `group_id`s and merges near-duplicate groups
- Splits **by group, stratified by label**: 70/15/15 train/val/test, seed 42
- Writes `manifest.csv`, `labels.json`, and `report.json`

### Process Images

```bash
python cli.py --process
```

Converts to RGB, applies EXIF orientation, resizes so the longest side is at most 512 px, and saves as JPEG. Masks are resized with nearest-neighbor and saved as binary PNGs. Final crop/resize/normalization is left to the training code so it can match the pretrained model.

### Audit for Leakage

```bash
python cli.py --audit
```

Re-checks the processed images and reports, per label:
- `cross_split_near_duplicates`: images with a near-identical image in a different split. Should be 0.
- `nn_in_other_group` (augmented only): share of images whose closest match is outside their own group. Should be ~0; if not, the grouping assumptions above no longer hold.

### Upload to GCS

```bash
python cli.py --upload
```

Uploads `data/processed/<dataset>/<source>/` to `gs://$GCS_BUCKET_NAME/<dataset>/<source>/`. Skipped if `GCS_BUCKET_NAME` is empty.

## 2. Output

```
data/processed/large-scale-fish/augmented/
├── images/{train,val,test}/<label>/00001.jpg   # ImageFolder layout
├── masks/{train,val,test}/<label>/00001.png    # augmented source only
├── manifest.csv    # image_path, mask_path, label, label_id, split, group_id, width, height, format, md5, source paths
├── labels.json     # label_id order
├── report.json     # counts, dropped files, merged groups
└── audit.json
```

The `images/` folder can be loaded directly with `torchvision.datasets.ImageFolder` or `tf.keras.utils.image_dataset_from_directory`. Alternatively, read `manifest.csv` and filter on `split`.

Result for the augmented source (image counts):

| label | train | val | test |
|---|---|---|---|
| black_sea_sprat | 680 | 160 | 160 |
| gilt_head_bream | 660 | 160 | 180 |
| horse_mackerel | 720 | 140 | 140 |
| red_mullet | 680 | 160 | 160 |
| red_sea_bream | 680 | 160 | 160 |
| sea_bass | 680 | 160 | 160 |
| shrimp | 680 | 160 | 160 |
| striped_red_mullet | 720 | 140 | 140 |
| trout | 728 | 136 | 136 |

## 3. Adding Datasets

Write a `discover_<name>(raw_root, source)` function in `datasets.py` that returns records with `source_path`, `mask_path`, `raw_label`, and `group_id`, and register it in `DATASETS` with its Kaggle handle. Everything downstream (validation, splitting, processing, audit, upload) is shared.
