# Image Ingestion and Preprocessing for Fish Species Classification

Downloads raw image datasets, validates them, crops each fish, assigns leakage-safe train/val/test splits, and merges everything into one folder per species, ready for PyTorch `ImageFolder`.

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

What happens to the labels:

- **Each box becomes one crop** (10% padding). One frame can produce several crops.
- **`non_fish`**: `Human`, `No fish` (whole-frame shots of empty deck), and `Water` boxes.
- **Dropped**: labels that aren't a species (`Unknown`, generic `Tuna`, `Marlin`) and boxes under 32 px.
- **Capped** at 5,000 train and 1,000 val/test crops per class, picked round-robin across sequences so the cap keeps many catch events instead of many near-identical frames of a few.

**The official splits leak.** 3,743 sequences have frames in more than one split (~9k test and ~10k val images), so val/test contain near-identical video frames of fish seen in training. 8 images have boxes flagged with different splits. The pipeline keeps the official splits but moves those sequences and images entirely into train. Val/test get smaller, but the scores are honest. Fishnet also contains a few byte-identical images under different IDs; duplicates are dropped.

Selection settings (`FISHNET_*`) are at the top of the Fishnet section in `datasets.py`. The selection stats are in `data/raw/fishnet/selection_report.json`.

### Combining the datasets

`--combine` merges both into one folder per class. Classes with the same canonical name (snake_case, plus `LABEL_ALIASES` in `datasets.py` for different names of the same species) share a folder. Classes with fewer than 100 train crops (`MIN_TRAIN_PER_CLASS` in `cli.py`) are dropped.

The two datasets currently share no species. Fishnet crops are small, blurry deck-camera frames; Kaggle crops are sharp photos on a blue tray. A CNN can partly tell the datasets apart from image quality and background alone, so check per-class errors rather than only overall accuracy.

## 1. Preprocessing Container

**Requires `data-service-account.json` in your secrets folder; see [Bucket Access](#2-bucket-access).** No Kaggle or Fishnet credentials are needed. A full run needs about 15 GB of free disk: ~3.3 GB Kaggle download, ~8 GB of Fishnet frames, plus crops.

Run the container with

```bash
sh docker-shell.sh --pipeline
```

to run every step for both datasets, then combine and upload. If you do not want to automatically start the pipeline, just run

```bash
sh docker-shell.sh
```

Each step can then be run individually. By default steps run on all datasets (`--dataset all`). Use `--dataset large-scale-fish` or `--dataset fishnet` to run one, and `--source original` for the Kaggle originals.

### Download

```bash
python cli.py --download
```

Downloads raw data into `data/raw/`: Kaggle via `kagglehub`, Fishnet as described above. Re-running only fetches what's missing; if any Fishnet frames fail to download, run it again.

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

Uploads `data/processed/<path>/` to `gs://$GCS_BUCKET_NAME/<path>/`. Skipped if `GCS_BUCKET_NAME` is empty.

## 2. Bucket Access

Processed data lives in `gs://poisson-app` in the `ac215-poisson` project:

```
gs://poisson-app/combined/                     # training set: images/, manifest.csv, labels.json
gs://poisson-app/large-scale-fish/augmented/   # Kaggle only (if uploaded separately)
```

### Running the container (uploading)

The container authenticates as `data-service-account@ac215-poisson.iam.gserviceaccount.com`, which has Storage Object Admin on this bucket only.

1. Get the key file `data-service-account.json` from Emily privately (never commit it or post it in chat/GitHub).
2. Save it as `secrets/data-service-account.json` next to the repo folder: if the repo is at `~/Poisson`, the key goes in `~/secrets/`. Keep the repo out of iCloud-synced folders (Desktop/Documents): Docker can't read files iCloud has offloaded. `docker-compose.yml` mounts that folder at `/secrets` in the container.
3. Run `sh docker-shell.sh --pipeline`.

### Browsing or downloading the data (your own Google account)

Ask a project owner to grant your Google account access to the bucket:

```bash
gcloud storage buckets add-iam-policy-binding gs://poisson-app \
  --member="user:TEAMMATE_EMAIL" --role="roles/storage.objectViewer"   # objectAdmin to also upload
```

or in the console: Cloud Storage → `poisson-app` → Permissions → Grant access.

Then browse at https://console.cloud.google.com/storage/browser/poisson-app, or download with the [gcloud CLI](https://cloud.google.com/sdk/docs/install):

```bash
gcloud auth login
gcloud storage cp -r gs://poisson-app/combined ./data/
```

From Python (e.g. in a notebook), after `gcloud auth application-default login`:

```python
import pandas as pd
manifest = pd.read_csv("gs://poisson-app/combined/manifest.csv")  # needs gcsfs
```

## 3. Output

```
data/processed/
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

Loading in PyTorch:

```python
from torchvision import datasets, transforms

train_tf = transforms.Compose([
    transforms.RandomResizedCrop(224, scale=(0.6, 1.0)),
    transforms.RandomHorizontalFlip(),
    transforms.ColorJitter(0.2, 0.2, 0.2),
    transforms.ToTensor(),
    transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),  # ImageNet stats
])
eval_tf = transforms.Compose([
    transforms.Resize(256), transforms.CenterCrop(224), transforms.ToTensor(),
    transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
])
train = datasets.ImageFolder("data/processed/combined/images/train", train_tf)
val = datasets.ImageFolder("data/processed/combined/images/val", eval_tf)
```

Classes are imbalanced (Kaggle ~700 train crops per class, Fishnet up to 5,000, some ~100), so use a `WeightedRandomSampler` or class-weighted loss. `ImageFolder` only creates classes for folders present in that split, and a few rare Fishnet classes have no val crops. Pass `labels.json`'s `class_to_idx` to every split (e.g. via a subclass overriding `find_classes`) so label IDs line up.

## 4. Adding Datasets

In `datasets.py`, write `download_<name>(raw_folder)` (returns the raw root path) and `discover_<name>(raw_root, source)` (returns one record per crop; see the docstring at the top). Register both in `DATASETS` and add the dataset to `COMBINE_SOURCES` in `cli.py`. Validation, splitting, cropping, audit, combine, and upload are shared. Map different names for the same species with `LABEL_ALIASES` so they share a folder.
