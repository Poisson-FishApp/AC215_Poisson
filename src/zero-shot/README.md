# Zero-Shot Fish Classification (BioCLIP 2)

Classifies fish photos with [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) by comparing the image with a text description of each class ("a photo of Sciaenops ocellatus."). No training: the classes are the rows of `classes.csv`.

Runs locally with uv (on the Mac's GPU if available), or in the `zero-shot-cli` container (below; on an NVIDIA GPU on the GCP VM).

## The model: BioCLIP 2, pinned and kept in the bucket

The weights (1.7 GB) are a pinned Hugging Face revision (`BIOCLIP_REVISION` in `model_store.py`), copied once into `gs://poisson-app/models/bioclip-2/<revision>/`. The pipeline and the app read them from there, so a new Hugging Face release changes nothing until it's copied in on purpose. Locally they live in `models/bioclip-2/<revision>/` (not in git):

```bash
uv run python cli.py --fetch-model      # bucket -> models/ (once per machine)
uv run python cli.py --upload-model     # Hugging Face -> models/ -> bucket (once per new revision)
```

Both need `GOOGLE_APPLICATION_CREDENTIALS=../../../secrets/data-service-account.json` outside the container. Feature caches and results name the model with its revision (`hf-hub:imageomics/bioclip-2@<revision>`), so a new revision re-encodes the test photos instead of mixing models.

## The pipeline container (`zero-shot-cli`)

`cli.py` runs every step. In the container, from anywhere:

```bash
sh src/zero-shot/docker-shell.sh              # a shell in the container, at src/zero-shot
sh src/zero-shot/docker-shell.sh --pipeline   # --fetch-model, --pull-data, --pools, --evaluate, then a shell
```

| `cli.py` | Does |
|---|---|
| `--upload-model` / `--fetch-model` | The BioCLIP 2 weights (above) |
| `--pull-data` | `dvc pull` of `geo/`, `fishbase/`, `gbif/` at the versions the `.dvc` files name |
| `--classes [CSV]` | `build_classes.py` (needs the species list in `species/`, see below) |
| `--waters` | `coastal_regions.py` |
| `--gbif` | `gbif_species.py run`: new GBIF downloads (hours; only after changing the request) |
| `--pools` | `gbif_pools.py`: `classes.csv` |
| `--evaluate [--data DIR]` | `evaluate.py` with all classes and the state simulation (skipped by `--pipeline` if there are no test photos) |
| `--pipeline` | `--fetch-model --pull-data --pools --evaluate`: rebuilds `classes.csv` and its scores from versioned data, with no GBIF requests |

- **Where things come from.** The container mounts the repo (`/poisson`, for DVC and so outputs land in `src/zero-shot`) and `../secrets`. It uses `data-service-account.json` for the bucket and `gbif.txt` only for `--gbif`.
- **GPU.** The image has PyTorch with CUDA 13, and `bioclip2.py` uses an NVIDIA GPU when the container can see one (CUDA, then the Mac's GPU, then the CPU). `docker-compose.gcp.yml` gives the container the VM's GPUs; the VM needs the NVIDIA driver (>= 580) and the NVIDIA Container Toolkit, which GCP's Deep Learning VM images include.
- **On a Mac,** Docker has no GPU, so the container runs on CPU. That's fine for everything but encoding many new photos; for that, run `uv run python evaluate.py ...` outside Docker.
- **Image size.** The image is large (~6 GB, mostly CUDA libraries). Data, weights and caches are kept out of it by `.dockerignore`.

## Classes: the RAG's species and the species anglers catch

`classes.csv` (about 1,960 classes) is built in two steps, so a region's accuracy doesn't depend on how many regulation documents it has:

1. **The RAG's species** (`build_classes.py` → `rag_classes.csv`, `rag_groups.csv`): the species llm-rag's documents mention, keyed by the same `class_key`, so a prediction goes straight to the regulations search.
2. **The species GBIF records near anglers** (`gbif_pools.py` → `classes.csv`): fish, crabs, shrimp, lobsters, crayfish, squid and octopus recorded in each state and its waters since 2000, filtered to what an angler might photograph, plus every class from step 1. Each class gets the states where it is **home** and **nearby**, which `bioclip2.py --state` uses.

**Step 1.** The species list is pinned to a DVC tag, so rebuilding the RAG doesn't change the classifier. From the repo root:

```bash
dvc get . src/llm-rag/species/species.csv --rev species_v1.1 -o src/zero-shot/species/species_v1.1.csv
```

then from `src/zero-shot`:

```bash
uv run python build_classes.py                 # or: build_classes.py species/species_v2.csv
```

- Every species is a class, described to the model by its scientific name alone, plus `non_fish`. On the iNaturalist test photos with all classes offered, that scored 74.4% against 70.1% for "Scientific name (common name)" and 69.0% for the common name alone: the regulations' names can mislead the model ("rockfish" for striped bass, "dolphin" for mahi-mahi). The common name stays in the table for display.
- A group a state regulates as one (a genus, family or order, such as `porgies`) is a class only if no species in the list belongs to it. Otherwise its species would compete with it for the same photos. `rag_groups.csv` lists every group.
- `rag_keys` is the class plus the groups it belongs to (`scup|porgies`), so a scup photo also finds Alabama's porgy rule. Group membership comes from ITIS, cached in `species/itis_lineage.json`.
- `states` is where the class or one of its groups is regulated or listed as invasive (scup counts in Alabama through `porgies`).

**Step 2.** Needs a GBIF account (`../../../secrets/gbif.txt`: username, then password) and some local files (all in `.gitignore`):

| Folder | What | How |
|---|---|---|
| `geo/` | Census state outlines (`cb_2018_us_state_500k.zip`), Natural Earth 10m land and lakes | Downloaded by hand; `coastal_regions.py` then writes `geo/state_waters.json`, each state's sea, sounds and Great Lakes (`--preview all` draws them) |
| `fishbase/` | FishBase `species.parquet` (v25.04, Hugging Face `cboettig/fishbase`) | Downloaded by hand: lengths, bait use, fresh water, common names |
| `gbif/` | One species list per state, with record counts | `gbif_species.py run` (requests, waits and saves; can be left overnight) |

```bash
uv run python coastal_regions.py               # once
uv run python gbif_species.py run              # after changing the request (gbif_species.py) or the waters
uv run python gbif_pools.py                    # after build_classes.py, or after editing the rules
```

`gbif_pools.py`'s docstring has the rules. In short:
- A species is in a state's **pool** if it is regulated there, is a sizeable fish in a regulated family (at least 5 records), is common there, is a baitfish or sunfish, or is a harvested crab, shrimp, lobster, crayfish, squid or octopus.
- States without a sea coast (Pennsylvania included) keep only freshwater species.
- **home** is the state's pool and its federal lists. **nearby** is the pools of bordering states and of the nearby states in `regions.csv`. DC takes Maryland and Virginia as home.
- The editable lists are `gbif_families.csv` (bait and shellfish families) and `gbif_synonyms.csv`. The latter holds GBIF names that are really one of our classes (*Micropterus nigricans* is largemouth bass); renames GBIF itself lists as synonyms are merged automatically.
- A new species is keyed by its FishBase common name (`pinfish`) or else its scientific name. Its `rag_keys` are the RAG groups it belongs to (pinfish → `porgies`), or none, in which case the app answers "cannot confirm": there is no regulation for it.
- Bivalves and snails are left out.

Commit `rag_classes.csv`, `rag_groups.csv`, `classes.csv`, `regions.csv`, `gbif_families.csv` and `gbif_synonyms.csv`; `species/`, `geo/`, `fishbase/` and `gbif/` are versioned with DVC instead (below).

### Data versioning with DVC

`geo/`, `fishbase/` and `gbif/` are tracked by `geo.dvc`, `fishbase.dvc` and `gbif.dvc`. This folder is its own DVC project (`dvc init --subdir`), sharing image-preprocessing's remote, `gs://poisson-app/dvc_store`. DVC stores files under their content hash, so the two projects can't overwrite each other.

- **Never run `dvc gc --cloud`** here or in image-preprocessing. Each project would delete the other's files as unused.
- `.dvcignore` leaves out the map previews, `gbif/run.log` (it has local paths) and `.DS_Store`.
- The local cache copies files instead of hardlinking them, so the scripts can keep rewriting `pools.json`, `downloads.json` and `state_waters.json`.

Tags name a matching set of the three folders, like llm-rag's `species_vN`. A version records which GBIF downloads (`gbif/downloads.json` has each one's DOI, to cite), FishBase release and maps built `classes.csv`.

**Get a version**, from `src/zero-shot`, with the data service account key:

```bash
export GOOGLE_APPLICATION_CREDENTIALS=../../../secrets/data-service-account.json
git checkout zero_shot_data_v1 -- geo.dvc fishbase.dvc gbif.dvc
dvc pull
```

**Save a new version** after new downloads or rule changes (`gbif_pools.py` rewrites `gbif/pools.json`):

```bash
dvc add geo fishbase gbif        # rehash; only changed files are new
dvc push                         # upload them to gs://poisson-app/dvc_store
cd ../..
git add src/zero-shot/*.dvc src/zero-shot/classes.csv
git commit -m "Zero-shot data v2: <what changed>"
git tag -a zero_shot_data_v2 -m "Zero-shot data v2: <what changed>"
git push --atomic origin <branch> zero_shot_data_v2
```

Licences: FishBase is CC BY-NC (fine for this non-commercial project, credit FishBase); GBIF downloads are cited by their DOIs; Census and Natural Earth maps are public domain.

## Classify one photo

```bash
uv run python bioclip2.py path/to/fish.jpg --top-k 3
uv run python bioclip2.py path/to/fish.jpg --top-k 3 --state Texas
```

With `--state` (any of the 50 states or "District of Columbia"), each class's probability is multiplied by its tier's weight (home 1, nearby 0.5, elsewhere 0.2 by default, chosen with `evaluate.py --simulate-states` below; `--nearby-weight`, `--elsewhere-weight`) and renormalised. Nothing is removed, so a clear photo of a rare visitor can still win; when the top answer isn't home in the state, the output says where it usually is and where it's regulated. The tier is printed next to each answer. An unknown state gets no location prior, with a message. The location will later come from a separate service; it only needs to pass the state's name.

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

**With the app's classes.** `--classes all` offers all of `classes.csv` (~1,960 classes). Each dataset label is matched to a class by key, or else by scientific name (`mahi_mahi` is the class `dolphin`, *Coryphaena hippurus*); images of species that aren't classes (European species, `shark`) are left out and listed:

```bash
uv run python evaluate.py data/combined_latest_test --source inaturalist --classes all   # -> results/combined_latest_test_inaturalist_all_classes/
```

**Location weights.** `--simulate-states` (with `--classes all`) scores the tier weights of `bioclip2.py --state` for a grid of nearby/elsewhere weights, written to `location_simulation.csv`. The photos have no location, so each photo is placed in turn in every state and the results are split by its species' tier there: **home** (the normal case), **nearby** (a fish from the next state over) and **elsewhere** (a rare visitor, or a species GBIF rarely records there). A stronger penalty helps the first and costs the last; the `right` column at the 70% cutoff shows how many of the app's confident answers would be wrong. Rerun it after rebuilding `classes.csv` (seconds, from the feature cache).

The test photos only cover species that were classes before GBIF's were added, so this can't show what the new species gain (being named at all); it only shows what their look-alikes cost.
