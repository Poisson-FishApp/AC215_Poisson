# Zero-Shot Fish Classification (BioCLIP 2)

Classifies fish photos with [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) by comparing the image with a text description of each class ("a photo of Micropterus salmoides (largemouth bass)."). No training: the classes are the rows of `classes.csv`.

Runs locally with uv (on the Mac's GPU if available). The first run downloads the model (~1.7 GB) from Hugging Face.

## Classes: the RAG's species

`classes.csv` holds the species the RAG knows about (llm-rag's `species.csv`), keyed by the same `class_key`, so a prediction goes straight to the regulations search. It is built from a species list pinned to a DVC tag, so rebuilding the RAG doesn't change the classifier. From the repo root:

```bash
dvc get . src/llm-rag/species/species.csv --rev species_v1 -o src/zero-shot/species/species_v1.csv
```

then from `src/zero-shot`:

```bash
uv run python build_classes.py                 # or: build_classes.py species/species_v2.csv
```

- Every species is a class, described to the model by its scientific name alone ("a photo of Sciaenops ocellatus."), plus `non_fish`. On the iNaturalist test photos with all classes offered, that scored 74.4% against 70.1% for "Scientific name (common name)" and 69.0% for the common name alone: the regulations' names can mislead the model ("rockfish" for striped bass, "dolphin" for mahi-mahi). The common name stays in `classes.csv` for display.
- A group a state regulates as one (a genus, family or order, such as `porgies`) is a class only if no species in the list belongs to it (`octopus`, `tilapia`). Otherwise its species would compete with it for the same photos.
- `rag_keys` is the class plus the groups it belongs to (`scup|porgies`), so a scup photo also finds Alabama's porgy rule. Group membership comes from ITIS, cached in `species/itis_lineage.json`.
- `states` is where the class or one of its groups is regulated or listed as invasive (scup counts in Alabama through `porgies`). With the angler's state, [regions.csv](regions.csv) sorts the classes into tiers (`regions.py`): **home** (the state and the federal lists that apply there), **nearby** (states sharing a coast or border) and **elsewhere**. `build_classes.py` prints how many classes each state gets in each tier. Edit `regions.csv` when documents for a new state or federal region arrive; states not in it get no location prior.
- Commit `classes.csv`, `regions.csv` and `regions.py`; `species/` is not in git.

## Classify one photo

```bash
uv run python bioclip2.py path/to/fish.jpg --top-k 3
uv run python bioclip2.py path/to/fish.jpg --top-k 3 --state Texas
```

With `--state`, each class's probability is multiplied by its tier's weight (home 1, nearby 0.5, elsewhere 0.2 by default, chosen with `evaluate.py --simulate-states` below; `--nearby-weight`, `--elsewhere-weight`) and renormalised. Nothing is removed, so a clear photo of a rare visitor can still win; when the top answer isn't regulated in the state, the output says so and lists where it is. The tier is printed next to each answer. A state not in `regions.csv` gets no location prior, with a message. The location will later come from a separate service; it only needs to pass the state's name.

It prints the top classes and the top answer's RAG species, for the regulations chat (from `src/llm-rag`, in its container):

```bash
python cli.py --chat --species scup porgies
```

## Evaluate on a test split

`evaluate.py` scores BioCLIP 2 on a test split from `image-preprocessing`. By default it offers only that dataset's classes, described as before `classes.csv` existed, so the result compares directly with the CNN's test accuracy. `--classes all` offers every class in `classes.csv` instead, as the app does (see below).

Each image's features are cached in the data folder (`bioclip2_features_<split>.pt`). Only the first run on a dataset is slow; reruns with other classes or descriptions take seconds.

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

`data/combined_latest_test/` is the test split of `gs://poisson-app/combined` (77 classes, not yet tagged with DVC; once it's tagged, fetch it like `dataset_v2` above with the `src/image-preprocessing/...` path). Labels are described from `CNN_CLASSES` in `evaluate.py`, then `image-preprocessing/beta_species.csv` ("Lepomis macrochirus (bluegill)"), then `classes.csv`; `summary.json` lists every description used. The script stops and lists any label with no description.

Compare with the CNN's `accuracy` in `MobileNetV2_finetuning_model_metrics.json` of a run trained on the same dataset version (`gs://poisson-app/models/<experiment>/`; `data_details.json` there gives the split sizes).

**With the app's classes.** `--classes all` offers all of `classes.csv` (~580 classes). Each dataset label is matched to a class by key, or else by scientific name (`mahi_mahi` is the class `dolphin`, *Coryphaena hippurus*); images of species that aren't classes (European species, `shark`) are left out and listed:

```bash
uv run python evaluate.py data/combined_latest_test --source inaturalist --classes all   # -> results/combined_latest_test_inaturalist_all_classes/
```

**Location weights.** `--simulate-states` (with `--classes all`) scores the tier weights of `bioclip2.py --state` for a grid of nearby/elsewhere weights, written to `location_simulation.csv`. The photos have no location, so each photo is placed in turn in every state of `regions.csv` and the results are split by its species' tier there: **home** (the normal case), **nearby** (a fish from the next state over) and **elsewhere** (a rare visitor, or a species missing from that state's documents). A stronger penalty helps the first and costs the last; the `right` column at the 70% cutoff shows how many of the app's confident answers would be wrong. Rerun it after rebuilding `classes.csv` or editing `regions.csv` (seconds, from the feature cache).
