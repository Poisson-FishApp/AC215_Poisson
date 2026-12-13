# Model validation

How Poisson makes sure only models that meet its performance thresholds are deployed: what is measured, the
thresholds and why they were chosen, and where each check runs.

- [Where the checks run](#where-the-checks-run)
- [Fish identifier (zero-shot)](#fish-identifier-zero-shot)
- [Fish detector](#fish-detector)
- [Regulation index](#regulation-index)
- [Running the gate](#running-the-gate)
- [Changing a threshold](#changing-a-threshold)
- [Limits](#limits)

## Where the checks run

The thresholds for both image models live in one file,
[`src/deployment/model_thresholds.json`](../src/deployment/model_thresholds.json), read by every check below.
A model reaches users only through the **production** alias in the Vertex AI Model Registry
([src/deployment](../src/deployment/README.md#model-versions)), and the only way to move that alias is the
gate.

```
 training pipeline ──▶ evaluation ──▶ publish to gs://poisson-app/models/... ──▶ register ──▶ promote ──▶ deploy
                         │                                                        │            │
                    1. pipeline gate                                     2. verdict noted   3. deployment gate
                    (detector: below the minimums,                      in the version's   (minimums, and no worse
                     nothing is published)                              description         than production)
```

1. **Pipeline gate** (both models). Each Vertex AI pipeline's evaluation step checks the new model against the
   minimums, and its publishing step uploads the model only if they pass
   ([detector](../src/fish-detection/vertex_pipeline.py), [fish identifier](../src/zero-shot/vertex_pipeline.py)).
2. **At registration** (`scripts/models.sh register`). Every candidate is registered, so its scores stay on
   record, and the gate's verdict is added to the version's description in the Model Registry (`gate: passed`
   or `gate: FAILED <metrics>`).
3. **Deployment gate** (`scripts/models.sh promote`). Before it moves `production`,
   [`model_gate.py`](../src/deployment/model_gate.py) reads the scores published with the candidate version
   and with the production version, and refuses the promotion unless the candidate:
   - meets every minimum, and
   - is no worse than production on each metric by more than that metric's allowance (`max_drop`).

   `scripts/deploy-k8s.sh` deploys only the `production` version, so a version that fails is never served.

The scores come from the files each pipeline publishes next to the model, so the gate checks exactly what was
evaluated: `release.json` for the fish identifier and `metrics.json` for the detector.

## Fish identifier (zero-shot)

**Evaluation:** `evaluate.py --source inaturalist --classes all --locations`
([src/zero-shot](../src/zero-shot/README.md#evaluate-on-a-test-split)) on the iNaturalist test split (20,825
photos of 59 species), with all 1,974 classes offered, as the app does. "Located" results score the 13,439
photos taken in a US state with that state's location prior, as the app answers. `release.py` copies the
scores into the release's `release.json`. A release without scores fails the gate.

| Metric | Minimum | Allowed drop vs production | Production (`release_1794439034`) | Why |
|---|---:|---:|---:|---|
| `located_accuracy`: top-1, located photos, state prior | 0.75 | 0.01 | 0.775 | How often the app's first answer is right |
| `located_right_when_answered`: of the photos the app names a species for (confidence ≥ 0.7), the share named right | 0.95 | 0.005 | 0.965 | The safety metric: a confident wrong answer can lead an angler to keep a fish they shouldn't, so the tightest allowance |
| `located_answered`: share of located photos the app names a species for | 0.50 | 0.03 | 0.575 | Usefulness: a model that answers "cannot confirm" too often fails anglers even if it's rarely wrong |
| `top_3_accuracy`: every test photo, no location | 0.80 | 0.01 | 0.853 | The candidates the chat and the angler see |
| `test_images` | 20,000 | | 20,825 | Scored on the full test split, not a sample |
| `test_source` | `inaturalist` | | `inaturalist` | The test photos the thresholds were set on |

## Fish detector

**Evaluation:** `train.py` validates the best weights on the run's validation split (FishNet frames plus
pseudo-labelled iNaturalist angler photos) and writes `metrics.json`. The pipeline's `evaluate_detector` step
repeats the validation for the pipeline gate.

| Metric | Minimum | Allowed drop vs production | Production (`run_1794104166`) | Why |
|---|---:|---:|---:|---|
| `mAP50`: mean average precision at IoU 0.5 | 0.85 | 0.02 | 0.915 | Finds the fish at all |
| `mAP50_95`: mean average precision over IoU 0.5–0.95 | 0.60 | 0.03 | 0.677 | Box tightness: the crop the fish identifier sees |
| `precision`: share of boxes that are fish | 0.85 | 0.03 | 0.903 | False boxes become wrong crops |
| `recall`: share of fish found | 0.80 | 0.03 | 0.846 | A missed fish skips the auto-crop step (the angler crops by hand), so slightly looser |
| `fraction`: share of the training data used | = 1.0 | | 1.0 | Rejects smoke runs and partial trainings |

As a check, the run before production (`run_1794008496`: mAP50 0.910, mAP50-95 0.624) meets every minimum but
fails the comparison with production on mAP50-95 (0.054 lower, allowance 0.03), so the gate would refuse it.

**How the thresholds were set:** each minimum is a few points below the production model's score, so today's
models pass and a clearly worse one doesn't. The allowed drops are small enough that a new version can't
quietly get worse, and large enough to absorb the run-to-run noise of evaluation. The tightest allowance is on
the metric whose failure hurts anglers most.

## Regulation index

The chat's regulation index has its own gate in the monthly refresh job (`check_index` in
[`src/llm-rag/refresh.py`](../src/llm-rag/refresh.py), documented in
[src/llm-rag](../src/llm-rag/README.md#3-scheduled-refresh-cloud-run-job)). It compares a new index with the
published one, and publishes nothing if the new index:

| Check | Threshold |
|---|---|
| Not empty | at least one chunk |
| Kept most of the text (a bad scrape usually loses text) | at least 90% of the published index's chunks (`MIN_CHUNK_RATIO`) |
| No state lost | every state that had chunks still has some |

A passing index is published and a pull request opened. It reaches users only after the PR is reviewed and
merged and `RAG_INDEX` is updated.

## Running the gate

In the deployment container (`./docker-shell.sh` from `src/deployment`):

```bash
./scripts/models.sh register zero-shot gs://poisson-app/models/zero-shot/release_<ts>/   # registers, notes the verdict
./scripts/models.sh promote zero-shot 2          # runs the gate; refuses below the thresholds
./scripts/models.sh promote zero-shot 1 --force  # skips the gate, e.g. to roll back to an older version
```

A refused promotion prints each check (`pass` / `FAIL`, the value and the rule) and leaves `production`
unchanged. To check scores without the registry: `python3 model_gate.py fish-detector metrics.json
[--production production_metrics.json]` (exit status 0 passes, 1 fails, 2 no readable scores).

The gate's tests ([`src/deployment/tests/test_model_gate.py`](../src/deployment/tests/test_model_gate.py)) use
the real scores of the models above and run in CI, as part of `scripts/check.sh`.

## Changing a threshold

Edit `model_thresholds.json` and this page in the same pull request; CI runs the gate's tests against
today's production scores. The detector pipeline reads the minimums when it is compiled, so the next
`vertex_pipeline.py --submit` uses them.

## Limits

- **The detector's validation split changes with its training data**, so two runs' scores aren't measured on
  exactly the same images. The allowances leave room for that; a fixed detector test set would remove it.
- **The fish identifier's thresholds are set on iNaturalist photos.** Angler photos (fish in hand, on deck)
  may score differently; a test set built from the app's `/feedback` photos would make the thresholds
  closer to real use.
- **`--force` bypasses the deployment gate.** It is there for rollbacks and is printed in the job's output;
  it doesn't change the scores on record.
- **The gate decides *whether* a version may be deployed, not *when* to retrain.** What starts retraining (code
  and data changes, the detector's weekly data check) and how a published model is promoted and deployed:
  [ml-pipeline.md](ml-pipeline.md).
