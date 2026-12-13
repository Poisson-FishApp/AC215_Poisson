# End-to-end pipeline

One command runs the pipelines in order, starts the app, and sends a sample photo and two questions through it the way the web app does, checking each answer. The check (`check.py`) also runs on its own against the deployed app, as a smoke test after a deploy. It's the only test that runs the real services together; each service's own tests stub the others.

## Running it

**Against the deployed app** (about a minute), set `API_URL` to the deployed API: on the GKE cluster `https://poisson.lol/api`, on Cloud Run the `api-service` URL:

```bash
API_URL=https://poisson.lol/api docker compose --profile pipeline run --rm --no-deps pipeline-check
API_URL=$(gcloud run services describe api-service --project ac215-poisson --region us-central1 --format 'value(status.url)') docker compose --profile pipeline run --rm --no-deps pipeline-check
```

On Cloud Run it takes longer after idling, while the services start.

**Everything, locally** (from the repo root, Git Bash on Windows), with `llm-service-account.json` and `data-service-account.json` in `../secrets`:

```bash
docker compose --profile pipeline up --build --exit-code-from pipeline-check
```

When the check finishes, Compose stops every container and exits with its exit code (0 = passed). Save the combined log:

```bash
docker compose --profile pipeline logs --no-color --timestamps > pipeline/logs/00_all_containers.log
```

On a GCP VM, add `-f docker-compose.yml -f docker-compose.gcp.yml` after `docker compose`. To run it with the CNN instead of the zero-shot identifier, which also trains a quick CNN and needs `wandb.txt`:

```bash
CLASSIFIER=cnn docker compose --profile pipeline --profile cnn-pipeline up --build --exit-code-from pipeline-check
```

The CNN only returns a species and a confidence, so the check's `/predict` step fails with it; the other steps are the same.

## Steps

Each step waits for the previous one to succeed (`depends_on` in the root `docker-compose.yml`); if one fails, the rest don't run.

| # | Service | Does | Log |
|---|---|---|---|
| 1 | `pipeline-rag` | Rebuilds the regulation index from the documents in `gs://rag-regulation-docs/docs`: chunk → embed → load ChromaDB (`cli.py --pipeline`). Only changed documents are re-embedded. Species tags need `src/llm-rag/species/` (`dvc pull species`); without it the chunks load untagged | `logs/01_rag.log` |
| 2 | `pipeline-zero-shot` | The zero-shot pipeline from the versioned data, with no GBIF requests (`cli.py --pipeline`): BioCLIP 2 weights, `dvc pull`, rebuild `classes.csv`, evaluate if the test photos are present. It doesn't publish: the app serves the newest published release | `logs/02_zero_shot.log` |
| 2b | `pipeline-cnn-training` (CNN version only) | 1 head + 1 fine-tuning epoch on `dataset_v2`, uploaded to `gs://poisson-app/models/` | `logs/02b_cnn_training.log` |
| 3 | the app | `api-service`, `zero-shot-deploy` (the newest release, or `ZERO_SHOT_RELEASE`), `location-service`, `detector-service`, `rag-service` with `chromadb`, and `frontend` (`cnn-deploy` in the CNN version) | `logs/00_all_containers.log` |
| 4 | `pipeline-check` | `check.py`, below | `logs/04_check.log` |

The image dataset pipeline isn't rerun: training uses `dataset_v2` in GCS (rerun it with `sh src/image-preprocessing/docker-shell.sh --pipeline`, hours and ~15 GB).

## The check

`sample_input/black_crappie.jpg` (an angler holding a black crappie, *Pomoxis nigromaculatus*) caught in Georgia goes through the same calls as the web app, each saved to `output/`:

| Call | Sends | Saved | Fails if |
|---|---|---|---|
| `/locate` | Georgia, the angler's choice from the list | `locate.json` | the location isn't Georgia (a state) |
| `/detect` | the photo | `detect.json` | the response isn't a detection (finding no fish is allowed: the app carries on) |
| `/predict` | the photo and the location | `predict.json` | a field the app needs is missing, or it confidently names the wrong species. If it isn't sure, the right species must be among its guesses (the angler would pick it) |
| `/chat` | no question: the species, its `rag_keys` and the location | `chat_first.json` | the answer is empty or a placeholder, or cites no sources |
| `/chat` | "What is the daily limit for black crappie in Georgia?", with the first answer as history | `chat_question.json` | the same |

The log lists each call's time and request ID (to find it in Cloud Logging: `jsonPayload.request_id="<id>"`), the prediction, and each answer's sources.

**Latest results.** The files in [output/](output/) and [logs/04_check.log](logs/04_check.log) are from the check against the deployed app on the GKE cluster on Dec 12, 2026: it passed, with black crappie at 0.83 confidence and both answers citing the Georgia guide's daily limit of 30. [logs/01_rag.log](logs/01_rag.log) is from the last full local run (Oct 20, 2026).

## Notes

- **Timing:** several minutes for step 1, a few for step 2 (longer the first time, while the 1.7 GB of BioCLIP weights download), 10–30 minutes for step 2b on a CPU.
- **The check waits up to 5 minutes** for the API to come up and for `/predict` to answer (a Cloud Run cold start, or the identifier's first download locally); rerun if it times out.
- **Missing training log** on Linux/macOS: the training container's user (uid 10001) may not be able to write here; run `chmod a+w pipeline/logs` once.
