# Zero-Shot

Classifies fish photos with [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) by comparing the image with a text description of each class ("a photo of Sciaenops ocellatus."). There is no training: the classes are the rows of `classes.csv`. This folder builds the classes, evaluates them and publishes releases; [`zero-shot-deploy`](../zero-shot-deploy/README.md) serves them.

Everything runs locally with uv (on the Mac's GPU if available) or in the `zero-shot-cli` container (on an NVIDIA GPU on the GCP VM).

## The model

The weights (1.7 GB) are a pinned Hugging Face revision (`BIOCLIP_REVISION` in `model_store.py`), copied once into `gs://poisson-app/models/bioclip-2/<revision>/`. The pipeline and the app read them from there, so a new Hugging Face release changes nothing until it is copied in on purpose. Locally they live in `models/bioclip-2/<revision>/` (not in git).

```bash
uv run python cli.py --fetch-model      # bucket -> models/ (once per machine)
uv run python cli.py --upload-model     # Hugging Face -> models/ -> bucket (once per new revision)
```

Outside the container both need `GOOGLE_APPLICATION_CREDENTIALS=../../../secrets/data-service-account.json`. Feature caches and results name the model with its revision (`hf-hub:imageomics/bioclip-2@<revision>`), so a new revision re-encodes the test photos instead of mixing models.

## Running the pipeline (`zero-shot-cli`)

`cli.py` runs every step. In the container, from anywhere in the repo:

```bash
sh src/zero-shot/docker-shell.sh              # a shell in the container, at src/zero-shot
sh src/zero-shot/docker-shell.sh --pipeline   # cli.py --pipeline, then a shell
```

| `cli.py` | Does |
|---|---|
| `--upload-model` / `--fetch-model` | The BioCLIP 2 weights (above) |
| `--pull-data` | `dvc pull` of `geo/`, `fishbase/`, `gbif/` at the versions the `.dvc` files name |
| `--classes [CSV]` | `build_classes.py` (needs the species list in `species/`, see below) |
| `--waters` | `coastal_regions.py` |
| `--jurisdictions` | `jurisdictions.py`: `geo/jurisdictions.geojson` (needed by `--publish`) |
| `--gbif` | `gbif_species.py run`: new GBIF downloads (hours; only after changing the request) |
| `--pools` | `gbif_pools.py`: `classes.csv` |
| `--evaluate [--data DIR]` | `evaluate.py` on `DIR` (default `data/combined_latest_test`) with `--source inaturalist --classes all --simulate-states`, plus `--locations` once `observation_locations.csv` exists. `--pipeline` skips it if there are no test photos |
| `--publish` | `release.py`: uploads a release (below) |
| `--pipeline` | `--fetch-model --pull-data --pools --evaluate`: rebuilds `classes.csv` and its scores from versioned data, with no GBIF requests. Publishing stays a separate step |

- The container mounts the repo (at `/poisson`, for DVC, so outputs land in `src/zero-shot`) and `../secrets`. It uses `data-service-account.json` for the bucket and `gbif.txt` only for `--gbif`.
- The image has PyTorch with CUDA 13; `bioclip2.py` uses CUDA, then the Mac's GPU, then the CPU. `docker-compose.gcp.yml` gives the container the VM's GPUs (the VM needs the NVIDIA driver >= 580 and the NVIDIA Container Toolkit, which GCP's Deep Learning VM images include).
- Docker on a Mac has no GPU, so the container runs on CPU. That is fine for everything except encoding many new photos; for that, run `uv run python evaluate.py ...` outside Docker.

### Publishing a release

`cli.py --publish` builds `releases/release_<timestamp>/` and uploads it to `gs://poisson-app/models/zero-shot/release_<timestamp>/`:

- `classes.csv`;
- `text_features.pt`, the class embeddings, so the server never encodes text;
- `jurisdictions.geojson`, for [`location-service`](../location-service/README.md);
- `release.json`: BioCLIP revision, prompt, tier weights, the 0.7 confidence cutoff (`CONFIDENCE_THRESHOLD` in `release.py`), git commit, `zero_shot_data` tag and DVC hashes, and the test scores (included only if `results/combined_latest_test_inaturalist_all_classes/` was computed with these classes and this model).

Rules:

- It refuses to publish while `classes.csv`, `regions.py` or the `.dvc` files have uncommitted changes, so the commit in `release.json` says exactly how the release was made.
- `release.json` is uploaded last, and services only count a release that has one, so a half-finished upload is never served.
- `zero-shot-deploy` (classes) and `location-service` (boundaries) always load the same release: `ZERO_SHOT_RELEASE` in Docker Compose (default `latest`), the newest release pinned at deploy time on Cloud Run, or on GKE the `zero-shot` version promoted to `production` in the Vertex AI Model Registry (`src/deployment/scripts/models.sh`).
- Promotion runs the deployment gate on the scores in `release.json`: a release without scores, below the thresholds, or worse than production is not promoted. Run `--evaluate` before `--publish`. Metrics and thresholds: [docs/model-validation.md](../../docs/model-validation.md).

### The Vertex AI pipeline

`vertex_pipeline.py` runs the same steps on Vertex AI for one commit: `checkout` → `build_classes` (`--pull-data --pools`) → `evaluate_release` (`--evaluate` on the test bundle in `gs://poisson-app/eval/combined_latest_test/`, then the deployment thresholds) → and, when asked to publish and the thresholds are met:

- **`publish_release`** if `classes.csv` came out as committed: `release.py` publishes, then the Promote model workflow gates the release against production, promotes and deploys it;
- **`propose_classes`** if it changed (newer data): the new `classes.csv` and its scores go to a pull request (the Classes refresh workflow); merging it runs the pipeline again, which then publishes.

Its image (`Dockerfile.pipeline`, about 2.3 GB, CPU only) holds only the dependencies: the code comes from the commit, and the test photos' features are cached in the bundle, so evaluating takes about a minute. The Retrain workflow submits it when this folder's code, `classes.csv` or data versions change on `main`; by hand, in the deployment container (`src/deployment`): `./scripts/retrain.sh zero-shot --commit <SHA> [--publish]`. Pure helpers are in `pipeline_steps.py`, tested in `tests/` (run by CI). The whole flow: [docs/ml-pipeline.md](../../docs/ml-pipeline.md).

## Classes

`classes.csv` (1,974 classes) is built in two steps, so a region's accuracy doesn't depend on how many regulation documents it has:

1. **The RAG's species** (`build_classes.py` → `rag_classes.csv`, `rag_groups.csv`): the species llm-rag's documents mention, keyed by the same `class_key`, so a prediction goes straight to the regulations search.
2. **The species GBIF records near anglers** (`gbif_pools.py` → `classes.csv`): fish, crabs, shrimp, lobsters, crayfish, squid and octopus recorded in each state and its waters since 2000, filtered to what an angler might photograph, plus every class from step 1. Each class gets the states where it is **home** and **nearby**, which `bioclip2.py --state` uses.

### Step 1: the RAG's species

The species list is pinned to a DVC tag, so rebuilding the RAG doesn't change the classifier. The committed classes use `species_v1.2`. From the repo root, then from `src/zero-shot`:

```bash
dvc get . src/llm-rag/species/species.csv --rev species_v1.2 -o src/zero-shot/species/species_v1.2.csv
uv run python build_classes.py      # default list species/species_v1.2.csv; pass another path to use a newer one
```

- Every species is a class, described by its scientific name alone, plus `non_fish`. On the iNaturalist test photos with all classes offered, that scored 74.4%, against 70.1% for "Scientific name (common name)" and 69.0% for the common name alone (regulation names can mislead the model: "rockfish" for striped bass, "dolphin" for mahi-mahi). The common name stays in the table for display.
- A regulated group (genus, family or order, such as `porgies`) is a class only if no listed species belongs to it, so its species don't compete with it. `rag_groups.csv` lists every group.
- `rag_keys` is the class plus the groups it belongs to (`scup|porgies`), so a scup photo also finds Alabama's porgy rule. Group membership comes from ITIS, cached in `species/itis_lineage.json`.
- `states` is where the class or one of its groups is regulated or listed as invasive.

### Step 2: the GBIF pools

Needs a GBIF account (`../../../secrets/gbif.txt`: username, then password) and these local folders (in `.gitignore`, versioned with DVC):

| Folder | What | How |
|---|---|---|
| `geo/` | Census state outlines (`cb_2018_us_state_500k.zip`), Natural Earth 10m land and lakes | Downloaded by hand; `coastal_regions.py` writes `geo/state_waters.json` (each state's sea, sounds and Great Lakes; `--preview all` draws them) |
| `fishbase/` | FishBase `species.parquet` (v25.04, Hugging Face `cboettig/fishbase`) | Downloaded by hand: lengths, bait use, fresh water, common names |
| `gbif/` | One species list per state and per federal region (`FED-GULF`, ...), with record counts | `gbif_species.py run` (can be left overnight). Federal regions need `jurisdictions.py` first |

```bash
uv run python coastal_regions.py      # once
uv run python gbif_species.py run     # after changing the request or the waters
uv run python gbif_pools.py           # after build_classes.py, or after editing the rules
```

The rules are in `gbif_pools.py`'s docstring. In short:

- A species is in a state's **pool** if it is regulated there, is a sizeable fish in a regulated family (at least 5 records), is common there, is a baitfish or sunfish, or is a harvested crab, shrimp, lobster, crayfish, squid or octopus. Landlocked states keep only freshwater species. Bivalves and snails are left out.
- **Federal waters** (the 7 council regions) get pools the same way, keeping only salt- or brackish-water fish and no crayfish.
- **home** is the pool plus its federal lists (`regions.csv`). **nearby** is, for a state, the pools of bordering and nearby states (`regions.csv`) and of the federal regions off its coast; for a federal region, the pools of the coastal states and federal regions it touches. Borrowed species go through the receiving jurisdiction's habitat check. DC takes Maryland and Virginia as home.
- Editable lists: `gbif_families.csv` (bait and shellfish families) and `gbif_synonyms.csv` (GBIF names that are really one of our classes; GBIF's own synonyms are merged automatically).
- A new species is keyed by its FishBase common name, else its scientific name. Its `rag_keys` are the RAG groups it belongs to (pinfish → `porgies`), or none, in which case the app answers "cannot confirm". Only 73 of the 1,418 GBIF classes have `rag_keys`.

Commit `rag_classes.csv`, `rag_groups.csv`, `classes.csv`, `regions.csv`, `gbif_families.csv` and `gbif_synonyms.csv`.

### Jurisdictions: which state or federal waters a point is in

`jurisdictions.py` builds `geo/jurisdictions.geojson`, and `locate.py` looks a point up in it. The only copy of `locate.py` is in [`location-service`](../location-service/README.md), which locates anglers with the `jurisdictions.geojson` published in each release; `jurisdictions.py` and `inat_locations.py` import it from there. So the angler's jurisdiction always matches the pools the classes were built from.

```bash
uv run python jurisdictions.py      # ~40 s; checks 26 known points at the end
```

```python
from locate import Locator  # src/location-service/locate.py

Locator("geo/jurisdictions.geojson").locate(27.98, -83.60)
# {"jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida"}
```

| `kind` | Where | From |
|---|---|---|
| `state` | A state's land, its legal state waters (3 nautical miles; 9 off Texas and Gulf Florida), or its part of the Great Lakes | Census outlines; MarineCadastre's [Federal and State Waters](https://www.fisheries.noaa.gov/inport/item/54383) (`geo/FederalStateWaters.zip`, public domain); Natural Earth lakes |
| `federal` | The rest of the 200 nm EEZ, in the council regions of [50 CFR 600.105](https://www.law.cornell.edu/cfr/text/50/600.105): `Federal - New England`, `- Mid-Atlantic`, `- South Atlantic`, `- Gulf`, `- Pacific`, `- North Pacific`, `- Western Pacific`. `nearest_state` is where the angler likely lands | The same file; the Atlantic and Gulf council lines are coded from the regulation |
| `none` | Outside US waters, or a US territory | No location prior: every class counts equally |

- Great Lakes points go to the nearest lake state's shore, or to `none` when Canada's shore is nearer. A point between two states (Long Island Sound, Chesapeake Bay) goes to the state it is deepest inside.
- MarineCadastre calls its boundaries approximate (2018, from the 2013 limits): fine for picking classes and for a jurisdiction the angler then confirms.
- Of the 20,238 test photos with coordinates, 12,894 are in a state (98.6% the same state as `inat_locations.py assign`), 274 in federal waters and 7,070 outside the US.

### Data versioning with DVC

`geo/`, `fishbase/` and `gbif/` are tracked by `geo.dvc`, `fishbase.dvc` and `gbif.dvc`. This folder is its own DVC project (`dvc init --subdir`) sharing image-preprocessing's remote, `gs://poisson-app/dvc_store`; files are stored by content hash, so the projects can't overwrite each other. **Never run `dvc gc --cloud`** here or in image-preprocessing: each would delete the other's files as unused. The local cache copies rather than hardlinks, because the scripts rewrite `pools.json`, `downloads.json` and `state_waters.json` in place.

| Tag | Contents |
|---|---|
| `zero_shot_data_v1` | GBIF species lists for the 50 states and DC, FishBase v25.04, Census 2018 and Natural Earth 10m maps |
| `zero_shot_data_v2` | v1 plus the 7 federal-waters GBIF downloads, MarineCadastre federal/state waters and the jurisdictions |

`gbif/downloads.json` has each GBIF download's DOI, for citation. From `src/zero-shot`:

```bash
export GOOGLE_APPLICATION_CREDENTIALS=../../../secrets/data-service-account.json
git checkout zero_shot_data_v2 -- geo.dvc fishbase.dvc gbif.dvc
dvc pull
```

To save a new version after new downloads or rule changes:

```bash
dvc add geo fishbase gbif && dvc push
cd ../..
git add src/zero-shot/*.dvc src/zero-shot/classes.csv
git commit -m "Zero-shot data vN: <what changed>"
git tag -a zero_shot_data_vN -m "Zero-shot data vN: <what changed>"
git push --atomic origin <branch> zero_shot_data_vN
```

Licences: FishBase is CC BY-NC (credit FishBase); GBIF downloads are cited by their DOIs; Census and Natural Earth maps are public domain.

## Classify one photo

```bash
uv run python bioclip2.py path/to/fish.jpg --top-k 3
uv run python bioclip2.py path/to/fish.jpg --top-k 3 --state Texas
```

`--state` takes a state's full name, "District of Columbia", or a federal region (`Federal - Gulf`); in the app, `location-service` supplies it. Each class's probability is multiplied by its tier's weight (home 1, nearby 0.5, elsewhere 0.2, in `regions.py`; override with `--nearby-weight`, `--elsewhere-weight`) and renormalised. Nothing is removed, so a clear photo of a rare visitor can still win; the tier is printed next to each answer. An unknown state gets no location prior.

It also prints the top answer's RAG keys, which the regulations chat takes (in `src/llm-rag`'s container): `python cli.py --chat --species scup porgies`.

## Evaluate on a test split

`evaluate.py` scores BioCLIP 2 on a test split from `image-preprocessing`. By default it offers only that dataset's classes, so the result compares directly with the CNN's test accuracy; `--classes all` offers every class in `classes.csv`, as the app does. Image features are cached in the data folder (`bioclip2_features_<split>.pt`), so only the first run on a dataset is slow.

Get a tagged test split (once, from the repo root; only the test images are downloaded):

```bash
export GOOGLE_APPLICATION_CREDENTIALS=../secrets/data-service-account.json
P=image-preprocessing/data/processed/combined   # the path at dataset_v2
dvc get . $P/labels.json --rev dataset_v2 -o src/zero-shot/data/dataset_v2/labels.json
dvc get . $P/images/test --rev dataset_v2 -o src/zero-shot/data/dataset_v2/images/test
```

`data/combined_latest_test/` is the test split of `gs://poisson-app/combined` (77 classes, not tagged with DVC). Then, from `src/zero-shot`:

| Command | Scores | Output |
|---|---|---|
| `uv run python evaluate.py data/dataset_v2` | `dataset_v2` test split (8,435 images, 10–20 min on an Apple-silicon Mac) | `results/dataset_v2/` |
| `... data/combined_latest_test --source inaturalist` | Only the iNaturalist (angler-like) photos, every dataset class offered | `results/combined_latest_test_inaturalist/` |
| `... data/combined_latest_test --source inaturalist --classes all` | The same photos, all of `classes.csv` offered. These are the scores `--publish` includes | `results/combined_latest_test_inaturalist_all_classes/` |

Options: `--split val`, `--batch-size 32` (default 64) if memory runs short. Dataset labels are described from `CNN_CLASSES` in `evaluate.py`, then `image-preprocessing/beta_species.csv`, then `classes.csv`; the script stops on any label with no description. With `--classes all`, each label is matched to a class by key or scientific name (`mahi_mahi` is the class `dolphin`); species that aren't classes (European species, `shark`) are left out and listed.

| File | Contents |
|---|---|
| `summary.json` | Accuracy, top-3 accuracy, mean per-class accuracy, the 10 most common mistakes, and coverage/accuracy at confidence cutoffs (for "cannot confirm") |
| `per_class.csv` | Accuracy and top-3 accuracy per class, and what each class is most often predicted as |
| `predictions.csv` | One row per image: label, prediction, confidence, top 3 |

Compare with `accuracy` in the CNN's `MobileNetV2_finetuning_model_metrics.json` for a run on the same dataset version (`gs://poisson-app/models/<experiment>/`).

**Location weights.** `--simulate-states` (with `--classes all`) scores a grid of nearby/elsewhere weights and writes `location_simulation.csv`. The photos have no location, so each one is placed in turn in every state, and results are split by its species' tier there: **home**, **nearby** or **elsewhere**. A stronger penalty helps home and costs elsewhere; the `right` column at the 70% cutoff shows how many confident answers would be wrong. The test photos only cover the image dataset's species, so this shows what look-alike GBIF classes cost, not what the GBIF-only species gain.

**At the photos' real locations.** `inat_locations.py` recovers where each iNaturalist test photo was taken from its observation ID (`group_id` in `manifest.csv`):

```bash
uv run python inat_locations.py fetch      # ~100 iNaturalist API requests, one a second, no login; resumable
uv run python inat_locations.py assign     # no requests
uv run python evaluate.py data/combined_latest_test --source inaturalist --classes all --locations
```

- `fetch` keeps only coordinates and their accuracy (no observers or place names) in `inat_observations.jsonl`. Obscured coordinates move up to ~20 km, which rarely changes the state.
- `assign` writes `observation_locations.csv`: each photo's jurisdiction from `locate.py` and the nearest state.
- `--locations` scores every photo taken in a US state or federal region with its tier weights there, against no prior, and writes `located_predictions.csv` and `located_summary.csv` (also added to `summary.json`). Photos outside the US or with hidden coordinates are left out.

The test set has no iNaturalist mahi-mahi (its 651 test photos are Fishnet boat-camera crops, which `--source inaturalist` leaves out).
