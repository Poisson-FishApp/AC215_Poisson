# End-to-end pipeline

One command runs the pipelines in order, starts the app, sends a sample photo and two questions through it, and saves the answers. Each step writes a log here.

## Run it

From the repo root (Git Bash on Windows), with `llm-service-account.json` and `data-service-account.json` in `../secrets`:

```bash
docker compose --profile pipeline up --build --exit-code-from pipeline-check
```

When the check finishes, Compose stops every container and exits with its exit code (0 = passed). Save the combined log:

```bash
docker compose --profile pipeline logs --no-color --timestamps > pipeline/logs/00_all_containers.log
```

On a GCP VM, add `-f docker-compose.yml -f docker-compose.gcp.yml` after `docker compose`. To run it with the CNN instead (kept, not the default), which also trains a quick CNN and needs `wandb.txt`:

```bash
CLASSIFIER=cnn docker compose --profile pipeline --profile cnn-pipeline up --build --exit-code-from pipeline-check
```

## Steps

Each step waits for the previous one to succeed (`depends_on` in the root `docker-compose.yml`); if one fails, the rest don't run.

| # | Service | Does | Log |
|---|---|---|---|
| 1 | `pipeline-rag` | Rebuilds the regulation index from the documents in `gs://rag-regulation-docs/docs`: chunk → embed → load ChromaDB (`cli.py --pipeline`). Only changed documents are re-embedded. Species tags need `src/llm-rag/species/` (`dvc pull species`); without it the chunks load untagged | `logs/01_rag.log` |
| 2 | `pipeline-zero-shot` | The zero-shot pipeline from the versioned data, with no GBIF requests (`cli.py --pipeline`): BioCLIP 2 weights, `dvc pull`, rebuild `classes.csv`, evaluate if the test photos are present. It doesn't publish: the app serves the newest published release | `logs/02_zero_shot.log` |
| 2b | `pipeline-cnn-training` (CNN version only) | 1 head + 1 fine-tuning epoch on `dataset_v2`, uploaded to `gs://poisson-app/models/` | `logs/02b_cnn_training.log` |
| 3 | the app | `api-service`, `zero-shot-deploy` (the newest release, or `ZERO_SHOT_RELEASE`), `location-service`, `detector-service`, `rag-service` with `chromadb`, and `frontend` (`cnn-deploy` in the CNN version) | `logs/00_all_containers.log` |
| 4 | `pipeline-check` | `check.sh`: sends `sample_input/mahi_mahi.jpg` to `/predict` as caught in `Federal - Gulf`, the predicted species and location to `/chat`, then a follow-up question | `logs/04_check.log` |

The image dataset pipeline isn't rerun: training uses `dataset_v2` in GCS (rerun it with `sh src/image-preprocessing/docker-shell.sh --pipeline`, hours and ~15 GB).

## Sample input → output

| Input | Output |
|---|---|
| `sample_input/mahi_mahi.jpg`: a mahi-mahi crop from `dataset_v2`'s test split, caught in `Federal - Gulf` | `output/predict.json`: the prediction (`species`, `confidence`, `confirmed`, `rag_keys`, `top_k`, ...; the CNN: `species`, `confidence`) |
| the predicted species and the location | `output/chat_first.json`: the first answer after a photo |
| "What is the bag limit for &lt;species&gt; in the Gulf?" | `output/chat_question.json` |

The sample is a small, low-resolution crop, so the zero-shot model may not confirm it; a 1+1-epoch CNN is for proving the pipeline runs, not for accuracy.

## Notes

- **Timing:** several minutes for step 1, a few for step 2 (longer the first time, while the 1.7 GB of BioCLIP weights download), 10–30 minutes for step 2b on a CPU.
- **The check waits up to 5 minutes** for the identifier to load; on a slow connection its first download can take most of that, so rerun if it times out.
- **Missing training log** on Linux/macOS: the training container's user (uid 10001) may not be able to write here; run `chmod a+w pipeline/logs` once.
