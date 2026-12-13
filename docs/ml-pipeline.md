# ML pipeline: retraining and deployment

How Poisson's two image models are rebuilt, evaluated, validated and deployed without anyone running
commands: what starts a pipeline, what each step does, and how a model reaches users. The thresholds a model
must meet are in [model-validation.md](model-validation.md).

- [The flow](#the-flow)
- [What starts a pipeline](#what-starts-a-pipeline)
- [The pipelines](#the-pipelines)
- [Promotion and deployment](#promotion-and-deployment)
- [Turning automatic retraining on and off](#turning-automatic-retraining-on-and-off)
- [One-time setup](#one-time-setup)
- [Running things by hand](#running-things-by-hand)
- [Limits](#limits)

## The flow

```
 push to main (training code or data) ─┐
 Mondays: detector data check ─────────┼─▶ Retrain workflow ─▶ Vertex AI pipeline (one per model)
 Run workflow (by hand) ───────────────┘   (retrain.yml)        data ▶ train/build ▶ evaluate ▶ thresholds
                                                                    │
                                    below the thresholds: nothing published, the run shows why
                                                                    │ meets them
                                                                    ▼
                                    publish to gs://poisson-app/models/... ▶ notify GitHub
                                                                    │
                                                                    ▼
             Promote workflow (promote-model.yml): register ▶ deployment gate vs production ▶ promote ▶ deploy
                                    refused: the run fails, production unchanged │ promoted
                                                                                 ▼
                                                     deploy-k8s.sh rolls the pods serving that model
```

The pipelines run on Vertex AI and can take hours (the detector trains on a GPU), so GitHub doesn't wait for
them: a pipeline that publishes a model sends GitHub a `repository_dispatch` event, which starts the Promote
workflow.

## What starts a pipeline

| Trigger | Fish identifier (zero-shot) | Fish detector |
|---|---|---|
| **Code change** merged into `main` | `src/zero-shot/*.py`, `*.csv` (e.g. `classes.csv`), `pyproject.toml`, `uv.lock`, `Dockerfile.pipeline` | `train.py`, `prepare_data.py`, `pseudo_label.py`, `pipeline_utils.py`, `vertex_pipeline.py`, `Dockerfile`, `pyproject.toml`, `uv.lock` |
| **Data change** | A new data version merged into `main`: `geo.dvc`, `gbif.dvc`, `fishbase.dvc` | Weekly check (Mondays): the iNaturalist training photos grew by **≥ 20%** since the production model was trained, and it's **≥ 30 days** old (`fish-detector.retrain` in `model_thresholds.json`; `src/deployment/retrain_policy.py`) |
| **By hand** | Actions > Retrain > Run workflow | Actions > Retrain > Run workflow (optionally a CPU smoke run) |
| **Not a trigger** | READMEs, notebooks, results | READMEs, `wandb_backfill.py` |

Why the detector's data threshold: it already scores mAP50 0.915, so a few hundred more photos move it by less
than the gate's allowance, and each real run costs a few dollars of GPU time. 20% more data is enough to
expect a measurable change; the 30 days cap automatic runs at about one a month.

## The pipelines

Both are Vertex AI pipelines (Kubeflow Pipelines), visible with their per-step logs, artifacts and metrics
under **Vertex AI → Pipelines** (us-central1). Each publishing step runs only if the run was asked to publish
**and** evaluation met the thresholds, and it's never cached.

**Fish identifier**: [`src/zero-shot/vertex_pipeline.py`](../src/zero-shot/vertex_pipeline.py), image
[`Dockerfile.pipeline`](../src/zero-shot/Dockerfile.pipeline) (CPU, dependencies only)

| Step | What it does |
|---|---|
| `checkout` | Clones the repo at the commit being run, so every step runs exactly that commit's code |
| `build_classes` | `dvc pull` of the commit's data versions, then `gbif_pools.py`: `classes.csv`. Notes whether it differs from the committed one |
| `evaluate_release` | `evaluate.py` on the test bundle (20,825 iNaturalist photos, real locations), then the thresholds. About a minute on CPU: the photos' BioCLIP features are cached in the bundle |
| `publish_release` | Same classes as committed: `release.py` publishes the release, then notifies GitHub (`model-published`) |
| `propose_classes` | Different classes (new data): uploads them with their scores and notifies GitHub (`classes-changed`); the Classes refresh workflow opens a pull request. Merging it runs the pipeline again, which then publishes |

New data never reaches production without a person looking at it: the class list changes only through a
reviewed pull request. Code changes go straight to the gate.

**Fish detector**: [`src/fish-detection/vertex_pipeline.py`](../src/fish-detection/vertex_pipeline.py)

| Step | What it does |
|---|---|
| `prepare_fishnet`, `pseudo_label_inat` | The training data: FishNet frames, and iNaturalist angler photos labelled by YOLO-World |
| `train_detector` | Fine-tunes YOLO on a T4 GPU, tracked in W&B. Uploads nothing |
| `evaluate_detector` | Validation mAP, precision, recall, then the thresholds |
| `publish_detector` | Uploads the weights, `metrics.json` and `data.json` (how much data trained them, for the weekly check), then notifies GitHub (`model-published`) |

A detector pipeline run on Vertex AI, with the evaluation step's metrics. The two data steps were cache hits
(their inputs hadn't changed), so only training and evaluation ran again:

![Vertex AI pipeline run](../screenshots/vertexai_pipeline_crop.png)

### Experiment tracking

Every detector training run is logged to Weights & Biases. The two runs trained before the pipeline existed
(`run_1794008496`, `run_1794104166`, the production model) had their metrics backfilled from their training
logs with `wandb_backfill.py`; pipeline runs (`fish_<timestamp>`) log live from the train step.

![W&B runs](../screenshots/wandb_runs.png)

Per-epoch validation metrics of the production detector (35 epochs, YOLO11n), converging to about 0.90
precision, 0.85 recall and 0.91 mAP50:

![W&B training curves](../screenshots/wandb_metrics.png)

## Promotion and deployment

[`promote-model.yml`](../.github/workflows/promote-model.yml) runs
[`scripts/promote-and-deploy.sh`](../src/deployment/scripts/promote-and-deploy.sh) in the deployment
container: it registers the version in the Vertex AI Model Registry, runs the deployment gate against the
production version ([model-validation.md](model-validation.md)), moves the `production` alias if it passes, and
deploys with `deploy-k8s.sh`, which rolls only the pods serving that model. A refused version fails the run,
with the gate's pass/FAIL table on its summary page, and production stays as it was. It shares Deploy app's
queue, so only one change to the cluster runs at a time.

## Turning automatic retraining on and off

Automatic retraining is **off** until the repository variable **`AUTO_RETRAIN`** is `true` (Settings > Secrets
and variables > Actions > Variables). While it's off, pushes and the weekly check only write what they *would*
have run on the run's summary page; Run workflow always works. To skip a single push, put `[skip retrain]` in
its commit message. To pause the weekly check alone, disable the workflow's schedule (or set `AUTO_RETRAIN`
to anything else).

## One-time setup

Before turning `AUTO_RETRAIN` on, or running a pipeline with publishing:

1. **Upload the test bundle** the fish identifier is evaluated on (about 2 GB, once), in the deployment
   container (`./docker-shell.sh` from `src/deployment`; `src/` is mounted at `/src`):
   ```bash
   gcloud storage cp -r /src/zero-shot/data/combined_latest_test gs://poisson-app/eval/
   ```
2. **Let the pipelines notify GitHub and clone the repo.** They use the GitHub token in Secret Manager that the
   regulation refresh already has (`rag-refresh-github-token`: Contents read and write, which
   `repository_dispatch` needs). The pipelines run as the project's default Compute Engine service account
   (or `PIPELINE_SERVICE_ACCOUNT`), which needs to read that secret:
   ```bash
   gcloud secrets add-iam-policy-binding rag-refresh-github-token --project ac215-poisson \
     --member "serviceAccount:$(gcloud projects describe ac215-poisson --format='value(projectNumber)')-compute@developer.gserviceaccount.com" \
     --role roles/secretmanager.secretAccessor
   ```
3. **Let the Classes refresh workflow open pull requests:** Settings > Actions > General > "Allow GitHub
   Actions to create and approve pull requests".
4. **Check each pipeline once, publishing nothing:** Actions > Retrain > Run workflow, with *publish* off:
   the fish identifier (cents), and the detector with *smoke* on (a CPU run of about an hour). The first run
   of each builds its pipeline image.
5. **Turn it on:** set `AUTO_RETRAIN` to `true`.

The deployment key GitHub already uses (`GOOGLE_APPLICATION_CREDENTIALS`) submits the pipelines: it needs
Vertex AI User (also used by the Model Registry), Artifact Registry and Storage access (it has them) and Service
Account User (it has it), to run pipelines as the Compute Engine account.

## Running things by hand

In the deployment container (`./docker-shell.sh` from `src/deployment`):

```bash
./scripts/retrain.sh zero-shot --commit <pushed commit SHA>             # evaluate only
./scripts/retrain.sh zero-shot --commit <pushed commit SHA> --publish   # publish if it passes
./scripts/retrain.sh fish-detector --smoke                              # small CPU run, publishes nothing
./scripts/promote-and-deploy.sh zero-shot gs://poisson-app/models/zero-shot/release_<ts>/
./scripts/promote-and-deploy.sh fish-detector 3                         # a registered version
python3 retrain_policy.py                                               # the detector's weekly data check
```

## Limits

- **The detector's weekly check needs a baseline.** Today's production detector was trained before the pipeline
  recorded `data.json`, so the check reports "retrain by hand once" until a pipeline-published run is in
  production.
- **The detector's code is baked into its image**, so the Retrain workflow rebuilds the image (tagged by a hash
  of its files) when that code changes; the fish identifier's image holds only dependencies.
- **A pipeline that fails** (an error, not a refusal by the gate) shows on Vertex AI, not on GitHub: the
  Retrain workflow only submits it. Vertex AI can email on failure (pipeline notifications).
