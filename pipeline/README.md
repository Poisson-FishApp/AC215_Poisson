# End-to-end pipeline

One command runs every Poisson container in order, then sends a sample photo and a question through the running app and saves the answers. Each step writes a log here.

## Run it

From the repo root (Git Bash on Windows). Needs `llm-service-account.json` and `data-service-account.json` in `../secrets` (see the root README), and `wandb.txt` for the CNN version.

```bash
docker compose --profile pipeline up --build --exit-code-from pipeline-check
```

The app identifies fish with the zero-shot model (BioCLIP 2). The CNN is kept: to run the pipeline with it instead (training it too, as before), add its profile and set the classifier:

```bash
CLASSIFIER=cnn docker compose --profile pipeline --profile cnn-pipeline up --build --exit-code-from pipeline-check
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
| 2 | `pipeline-zero-shot` | The zero-shot pipeline from the versioned data (`src/zero-shot`'s `cli.py --pipeline`), with no GBIF requests:<br>• BioCLIP 2 weights from the bucket<br>• `dvc pull` of the `zero_shot_data` version<br>• rebuild `classes.csv`<br>• evaluate, if the test photos are present | `logs/02_zero_shot.log` |
| 2b | `pipeline-cnn-training` (CNN version only) | Quick CNN training on `gs://poisson-app/combined` (`dataset_v2`): 1 head epoch + 1 fine-tuning epoch. Uploads the model to `gs://poisson-app/models/experiment_<timestamp>/`. | `logs/02b_cnn_training.log` |
| 3 | `zero-shot-deploy`, `location-service`, `api-service` (+ `chromadb`, `frontend`; `cnn-deploy` in the CNN version) | Start after step 2. zero-shot-deploy and location-service download the newest published zero-shot release (or `ZERO_SHOT_RELEASE`); the API forwards photos to the identifier. | in `logs/00_all_containers.log` |
| 4 | `pipeline-check` | Runs `check.sh`:<br>• sends `sample_input/mahi_mahi.jpg` to `POST /predict`, as caught in `Federal - Gulf`<br>• sends the predicted species and the location to `POST /chat`<br>• asks a follow-up question | `logs/04_check.log` |

Steps run in order through `depends_on` in the root `docker-compose.yml`: each waits for the previous one to finish successfully. If a step fails, the steps after it don't run.

The image preprocessing pipeline isn't rerun: training uses its existing output, `dataset_v2` in GCS. Rerun it separately with `sh src/image-preprocessing/docker-shell.sh --pipeline` (hours, ~15 GB).

Step 2 rebuilds and scores the zero-shot classes but doesn't publish them: the app serves the newest release published with `cli.py --publish` (a deliberate step, from a commit; see `src/zero-shot/README.md`).

## Sample input → output

| Input | Output |
|---|---|
| `sample_input/mahi_mahi.jpg`: a mahi-mahi crop from the **test** split of `dataset_v2` (not seen in the CNN's training), caught in `Federal - Gulf` | `output/predict.json`: the zero-shot prediction (`species`, `common_name`, `scientific_name`, `confidence`, `confirmed`, `rag_keys`, `tier`, `top_k`), or `{"species", "confidence"}` from the CNN trained in step 2b |
| species from `predict.json` | `output/chat_first.json`: first answer after the photo |
| "What is the bag limit for &lt;species&gt; in the Gulf?" | `output/chat_question.json` |

`/chat` still returns **placeholder** answers (it isn't connected to llm-rag yet); the RAG index built in step 1 is exercised by `python cli.py --chat` in the llm-rag container. A 1+1-epoch CNN is for proving the pipeline runs, not for accuracy, so its predicted species may be wrong (the committed `output/predict.json` from the CNN version says `non_fish`).

## Notes

- **Timing:** expect several minutes for step 1, a few minutes for step 2 (longer the first time, while the 1.7 GB of BioCLIP weights download), and roughly 10–30 minutes for step 2b on a CPU.
- **The check waits up to 5 minutes** for the identifier to load before failing. zero-shot-deploy's first start also downloads the weights into its volume, which can take most of that on a slow connection; rerun if it times out.
- **Missing training log:** if `pipeline/logs/02b_cnn_training.log` is missing on Linux/macOS, the training container's user (uid 10001) may not be able to write to the folder; run `chmod a+w pipeline/logs` once.
