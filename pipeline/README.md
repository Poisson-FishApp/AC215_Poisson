# End-to-end pipeline

One command runs every Poisson container in order, then sends a sample photo and a question through the running app and saves the answers. Each step writes a log here.

## Run it

From the repo root (Git Bash on Windows). Needs all three files in `../secrets` (see the root README): `llm-service-account.json`, `data-service-account.json` and `wandb.txt`.

```bash
docker compose --profile pipeline up --build --exit-code-from pipeline-check
```

When the check finishes, Compose stops all containers and exits with the check's exit code (0 = passed). Then save the combined log of every container:

```bash
docker compose --profile pipeline logs --no-color --timestamps > pipeline/logs/00_all_containers.log
```

On a GCP VM, add `-f docker-compose.yml -f docker-compose.gcp.yml` after `docker compose` (see the root README).

## Steps

| # | Service | Does | Log |
|---|---|---|---|
| 1 | `pipeline-rag` | Rebuilds the RAG index from `gs://rag-regulation-docs/docs` (`rag_docs_v3.0`): chunk → embed → load ChromaDB. Embedding skips files already embedded with the current settings, so it only calls Gemini for changed documents. | `logs/01_rag.log` |
| 2 | `pipeline-cnn-training` | Quick CNN training on `gs://poisson-app/combined` (`dataset_v2`): 1 head epoch + 1 fine-tuning epoch. Uploads the model to `gs://poisson-app/models/experiment_<timestamp>/`. | `logs/02_cnn_training.log` |
| 3 | `cnn-deploy`, `api-service` (+ `chromadb`, `frontend`) | Start after training; cnn-deploy downloads the newest model and serves it, the API forwards photos to it. | in `logs/00_all_containers.log` |
| 4 | `pipeline-check` | Runs `check.sh`: sends `sample_input/mahi_mahi.jpg` to `POST /predict`, then the predicted species to `POST /chat`, then a follow-up question. | `logs/04_check.log` |

Steps run in order through `depends_on` in the root `docker-compose.yml`: each waits for the previous one to finish successfully. If a step fails, the steps after it don't run.

The image preprocessing pipeline isn't rerun: training uses its existing output, `dataset_v2` in GCS. Rerun it separately with `sh src/image-preprocessing/docker-shell.sh --pipeline` (hours, ~15 GB).

## Sample input → output

| Input | Output |
|---|---|
| `sample_input/mahi_mahi.jpg`: a mahi-mahi crop from the **test** split of `dataset_v2` (not seen in training) | `output/predict.json`: `{"species", "confidence"}` from the CNN trained in step 2 |
| species from `predict.json` | `output/chat_first.json`: first answer after the photo |
| "What is the bag limit for &lt;species&gt; in the Gulf?" | `output/chat_question.json` |

`/chat` still returns **placeholder** answers (it isn't connected to llm-rag yet); the RAG index built in step 1 is exercised by `python cli.py --chat` in the llm-rag container. A 1+1-epoch model is for proving the pipeline runs, not for accuracy, so the predicted species may be wrong (the committed `output/predict.json` says `non_fish`).

## Notes

- Expect several minutes for step 1 and roughly 10–30 minutes for step 2 on a CPU.
- The check waits up to 5 minutes for cnn-deploy to download the model before failing.
- If `pipeline/logs/02_cnn_training.log` is missing on Linux/macOS, the training container's user (uid 10001) may not be able to write to the folder; run `chmod a+w pipeline/logs` once.
