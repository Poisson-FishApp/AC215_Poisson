# Zero-Shot Fish Classification (BioCLIP 2)

Classifies fish photos with [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) by comparing the image with a text description of each class ("a photo of Micropterus salmoides (largemouth bass)."). No training: adding a class means adding a description to `CLASSES` in `bioclip2.py`.

Runs locally with uv (on the Mac's GPU if available). The first run downloads the model (~1.7 GB) from Hugging Face.

## Classify one photo

```bash
uv run python bioclip2.py path/to/fish.jpg --top-k 3
```

## Evaluate on a test split

`evaluate.py` scores BioCLIP 2 on a test split from `image-preprocessing`, offering only that dataset's classes, so the result compares directly with the CNN's test accuracy.

**1. Get the test split (once).** From the repo root, with the data service account key (the same key cnn-training uses):

```bash
export GOOGLE_APPLICATION_CREDENTIALS=../secrets/data-service-account.json
P=image-preprocessing/data/processed/combined   # dataset_v2's path; later tags use src/image-preprocessing/...
dvc get . $P/labels.json --rev dataset_v2 -o src/zero-shot/data/dataset_v2/labels.json
dvc get . $P/images/test --rev dataset_v2 -o src/zero-shot/data/dataset_v2/images/test
```

Only the test images are downloaded (8,435 for `dataset_v2`, a few minutes). `data/` is in `.gitignore`.

**2. Run it**, from `src/zero-shot`:

```bash
uv run python evaluate.py data/dataset_v2
```

About 10–20 minutes for `dataset_v2` on an Apple-silicon Mac (progress is printed as `n/8435 images`). Options: `--split val`, `--batch-size 32` if memory runs short.

**3. Results** are printed and written to `results/dataset_v2/`:

| File | Contents |
|---|---|
| `summary.json` | Accuracy, top-3 accuracy, mean per-class accuracy, the 10 most common mistakes, and coverage/accuracy at confidence cutoffs (for the app's "cannot confirm" outcome) |
| `per_class.csv` | Accuracy and top-3 accuracy per class, and what each class is most often predicted as |
| `predictions.csv` | One row per image: label, prediction, confidence, top 3 |

**Angler-like photos only.** The newest dataset adds iNaturalist photos (many of them fish held by anglers, closer to the app than Fishnet's boat-camera footage). `--source inaturalist` scores only those, still offering the model every class:

```bash
uv run python evaluate.py data/combined_latest_test --source inaturalist   # -> results/combined_latest_test_inaturalist/
```

`data/combined_latest_test/` is the test split of `gs://poisson-app/combined` (77 classes, not yet tagged with DVC; once it's tagged, fetch it like `dataset_v2` above with the `src/image-preprocessing/...` path). Classes missing from `bioclip2.CLASSES` are described from `image-preprocessing/beta_species.csv` ("Lepomis macrochirus (bluegill)"); `summary.json` lists every description used.

Compare with the CNN's `accuracy` in `MobileNetV2_finetuning_model_metrics.json` of a run trained on the same dataset version (`gs://poisson-app/models/<experiment>/`; `data_details.json` there gives the split sizes). Every class in the dataset's `labels.json` needs a description in `bioclip2.CLASSES`; the script stops and lists any that are missing.
