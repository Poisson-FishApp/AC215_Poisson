# Poisson
Fishing species identification and regulations guidance

**Authors:** Emily Weng, Katelyn Power, & Adriana Manjon

Poisson helps anglers decide what to do with a fish they've caught. Take a photo, and the app identifies the species and explains the fishing regulations that apply to it, with sources. Then keep asking questions in a chat ("What's the bag limit in Georgia?").

## Contents

- [Current status](#current-status)
- [How it fits together](#how-it-fits-together)
- [Repository structure](#repository-structure)
- [Getting started](#getting-started)
- [Running the app](#running-the-app)
- [Running the data pipelines](#running-the-data-pipelines)
- [Configuration](#configuration)
- [Data and versioning](#data-and-versioning)
- [Components](#components)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Project proposal](#project-proposal)

## Current status

| Component | Folder | Status |
|---|---|---|
| Web app | `src/frontend` | Working UI: photo upload or skip → chat with sources. Calls the API service. |
| API service | `src/api-service` | Working FastAPI service with `/predict`, `/chat` and `/health`. **Returns placeholder answers**: not yet connected to the CNN or the RAG pipeline. |
| Regulation RAG pipeline | `src/llm-rag` | Working: downloads regulations, chunks, embeds with Gemini, loads ChromaDB, and answers questions from the command line with state filtering and citations. |
| Image data pipeline | `src/image-preprocessing` | Working: builds the training dataset (25 classes, 57,627 crops), uploaded to GCS and versioned with DVC (`dataset_v2`). |
| CNN training | `src/cnn-training` | Notebook: MobileNetV2 transfer learning on `dataset_v2`, tracked with Weights & Biases. Not yet containerized. |
| Model deployment | `src/cnn-deployment` | Empty placeholder |
| Cloud deployment | `src/deployment` | Empty placeholder |

**Known gap:** the CNN's classes come from the training datasets (Kaggle market fish and Fishnet longline-vessel species such as tunas, marlins and mahi-mahi). They don't yet include common recreational species such as largemouth bass, which the regulation documents cover.

## How it fits together

```
                      ┌────────────────────┐
  browser  ─────────► │ frontend  :8080    │  static HTML/CSS/JS
                      └─────────┬──────────┘
                                │ POST /predict (photo)   POST /chat (question)
                      ┌─────────▼──────────┐
                      │ api-service :9000  │  FastAPI (placeholder answers for now)
                      └───┬────────────┬───┘
            (to connect)  │            │  (to connect)
               ┌──────────▼──┐   ┌─────▼─────────────────────────────┐
               │ CNN model   │   │ ChromaDB :8000 + Gemini (llm-rag) │
               └──────▲──────┘   └─────▲─────────────────────────────┘
                      │ trained on     │ loaded by
       ┌──────────────┴───────┐  ┌─────┴──────────────────────────────┐
       │ image-preprocessing  │  │ llm-rag pipeline                   │
       │ Kaggle + Fishnet →   │  │ eCFR + state docs → chunks →       │
       │ gs://poisson-app     │  │ embeddings (docs in                │
       │ (DVC: dataset_v*)    │  │ gs://rag-regulation-docs, DVC)     │
       └──────────────────────┘  └────────────────────────────────────┘
```

The two data pipelines run on demand. The frontend, API service and ChromaDB are the long-running app.

## Repository structure

```
Poisson/
├── docker-compose.yml          # every container, run from the repo root
├── README.md
└── src/
    ├── frontend/               # web app: index.html, styles.css, main.js, api.js
    ├── api-service/            # FastAPI backend: api/main.py, tests/
    ├── llm-rag/                # regulation RAG: cli.py, chunking.py, regs_data_input/ (downloaders),
    │                           #   docs.dvc (versioned documents)
    ├── image-preprocessing/    # image dataset pipeline: cli.py, datasets.py,
    │                           #   data/processed/combined.dvc (versioned dataset)
    ├── cnn-training/           # poisson_cnn.ipynb
    ├── cnn-deployment/         # placeholder
    └── deployment/             # placeholder
```

Each service folder has its own `Dockerfile`, dependencies (`pyproject.toml` + `uv.lock` for the Python services), `README.md` and a `docker-shell.sh` shortcut.

## Getting started

### Prerequisites

- **Docker Desktop** (or Docker Engine) with Compose v2: `docker compose version` should work.
- **Access to the GCP project `ac215-poisson`** and its buckets, for the data pipelines. The app itself (frontend + API) runs without GCP for now.
- **On Windows:** run the commands in Git Bash. The `docker-shell.sh` scripts handle Git Bash's path conversion; when typing `docker` commands that contain container paths yourself, put `MSYS_NO_PATHCONV=1` in front.
- **Keep the repo out of iCloud-synced folders** (Desktop/Documents on a Mac): Docker can't read files iCloud has offloaded.

### Service account keys

Keys never go in the repo. Put them in a `secrets/` folder **next to** the repo folder; `docker-compose.yml` mounts it at `/secrets` in the pipeline containers:

```
parent-folder/
├── Poisson/                       # this repo
└── secrets/
    ├── llm-service-account.json   # llm-rag: Vertex AI (Gemini) + read/write gs://rag-regulation-docs
    └── data-service-account.json  # image-preprocessing: read/write gs://poisson-app
```

Ask a project owner for the keys. Other secrets (e.g. the Weights & Biases key for the notebook) also belong outside the repo.

## Running the app

From the repo root:

```bash
docker compose up --build
```

This builds and starts:

| Service | Address | Notes |
|---|---|---|
| `frontend` | http://localhost:8080 | Open this in a browser |
| `api-service` | http://localhost:9000 | Interactive docs at http://localhost:9000/docs, health check at `/health` |
| `chromadb` | http://localhost:8000 | Vector database, data in `src/llm-rag/docker-volumes/chromadb` |

The frontend and API folders are mounted into their containers. Frontend edits show up on page reload, and API code edits restart the server automatically.

Stop with Ctrl+C, or from another terminal:

```bash
docker compose down
```

Shortcuts: `sh src/frontend/docker-shell.sh` starts the whole app; `sh src/api-service/docker-shell.sh` starts only the API and ChromaDB.

## Running the data pipelines

The pipeline containers are in the `pipelines` compose profile, so `docker compose up` doesn't start them. Start them on demand with `run`, which builds the image if needed. Each opens a shell in its container; add `--pipeline` to the shortcut script to run the whole pipeline first.

**Regulation RAG pipeline** (`src/llm-rag`, needs `llm-service-account.json`):

```bash
sh src/llm-rag/docker-shell.sh
```

Same as `docker compose run --rm llm-rag-cli bash` (with `--build`). It also starts ChromaDB and mounts `gs://rag-regulation-docs/docs` inside the container with gcsfuse, which is why this container is `privileged`. Inside it:

| Command | Does |
|---|---|
| `python cli.py --download` | Downloads Title 50 (fishing Parts) and the regional documents into the bucket |
| `python cli.py --pipeline` | Chunk → embed → load into ChromaDB |
| `python cli.py --query` / `--chat` | Search the documents / ask a question with cited sources |

**Image pipeline** (`src/image-preprocessing`, needs `data-service-account.json`, ~15 GB free disk for a full run):

```bash
sh src/image-preprocessing/docker-shell.sh --pipeline
```

Same as `docker compose run --rm image-preprocessing-cli` running `python cli.py --pipeline`: download → manifest → crop → audit → combine → upload to `gs://poisson-app/combined/`.

Both pipeline containers mount the whole repo at `/poisson`, so DVC inside them can find `.git`. See each folder's README for every step and option.

## Configuration

Settings live in `docker-compose.yml`. The project and bucket names can be overridden from your shell or a `.env` file at the repo root (don't commit it):

| Variable | Default | Used by |
|---|---|---|
| `GCP_PROJECT` | `ac215-poisson` | llm-rag, image-preprocessing |
| `RAG_BUCKET_NAME` | `rag-regulation-docs` | llm-rag (mounted with gcsfuse) |
| `IMAGE_BUCKET_NAME` | `poisson-app` | image-preprocessing (upload target) |

Set directly in `docker-compose.yml`:

| Setting | Value |
|---|---|
| `GOOGLE_APPLICATION_CREDENTIALS` | `/secrets/llm-service-account.json` (llm-rag), `/secrets/data-service-account.json` (image-preprocessing) |
| `ALLOWED_ORIGINS` (api-service) | `http://localhost:8080,http://127.0.0.1:8080`: browser origins allowed to call the API (CORS) |

Model settings (Gemini models, embedding size, chunk sizes, which Title 50 Parts to download) are constants at the top of the relevant files in `src/llm-rag`; see its README.

## Data and versioning

| Location | Contents |
|---|---|
| `gs://poisson-app/combined/` | Latest processed image dataset: `images/{train,val,test}/<class>/`, `manifest.csv`, `labels.json` |
| `gs://poisson-app/dvc_store/` | DVC versions of the image dataset |
| `gs://rag-regulation-docs/docs/` | Latest regulation documents: `title50/`, `regional_regulations/` (with `manifest.csv`) |
| `gs://rag-regulation-docs/dvc_store/` | DVC versions of the regulation documents |

Each dataset version is a Git tag pointing at a commit with the matching `.dvc` file:

| Tag | Data |
|---|---|
| `dataset_v1` | Images: Kaggle augmented + Fishnet, 25 classes, 55,276 crops (superseded) |
| `dataset_v2` | Images: leak-free, rebalanced splits, 25 classes, 57,627 crops (current) |
| `rag_docs_v2` | Regulation documents: all of Title 50 + regional documents |
| `rag_docs_v3.0` | Regulation documents: Title 50 filtered to the fishing-related Parts (1,387 files) (current) |

The regulation documents cover federal rules (eCFR Title 50 Parts 600–699, 32, 300, 223 and 224, plus two federal guides) and 72 state documents from 19 states: Alabama, Alaska, California, Connecticut, Delaware, Georgia, Hawaii, Louisiana, Maine, Massachusetts, Mississippi, New Jersey, New York, North Carolina, Pennsylvania, Rhode Island, South Carolina, Texas and Virginia. The list is in `src/llm-rag/regs_data_input/regional_regulations.csv`.

To get a specific image dataset version without the container (e.g. for training), with GCP credentials that can read the bucket:

```bash
pip install dvc dvc-gs
```

```bash
dvc get https://github.com/Poisson-FishApp/Poisson image-preprocessing/data/processed/combined --rev dataset_v2 -o combined
```

The path is where the `.dvc` file was at that tag. Tags made before the move into `src/` (`dataset_v1`, `dataset_v2`, `rag_docs_v2`) use the old paths without `src/`; later tags use `src/...`. Workflows for creating and retrieving versions are in the `src/image-preprocessing` and `src/llm-rag` READMEs.

The ChromaDB index (`src/llm-rag/docker-volumes/`) and the chunk/embedding files (`src/llm-rag/outputs/`) are local only: not in git, GCS or DVC. Rebuild them with `python cli.py --pipeline` in the llm-rag container.

## Components

**`src/frontend`**: [README](src/frontend/README.md). Static HTML/CSS/JS served by `http-server`. Start screen with **Upload a fish photo** or **Skip, just ask a question**; the chat shows the species, answers, and a numbered, linked sources list. All backend calls are in `api.js` (`USE_PLACEHOLDERS = true` lets you click through without the API).

**`src/api-service`**: [README](src/api-service/README.md). FastAPI:

| Endpoint | Request | Response |
|---|---|---|
| `GET /health` | | `{"status": "ok"}` |
| `POST /predict` | form data, field `file`: the photo | `{"species", "confidence"}` |
| `POST /chat` | JSON `{"message", "species", "history"}` (`message: null` = first answer after a photo) | `{"answer", "sources": [{"state", "title", "section", "link"}]}`; `answer` cites sources as `[1]`, `[2]`, ... |

Next steps: back `/predict` with the trained CNN and `/chat` with the llm-rag retrieval and prompt.

**`src/llm-rag`**: [README](src/llm-rag/README.md). Downloads regulations into the GCS bucket (Markdown, with headings and tables kept), versions them with DVC, and splits them into section- and table-aware chunks, each starting with `State – Title`. It embeds them with `gemini-embedding-001` (256 dimensions, `RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY` task types) into ChromaDB. `--chat` searches only the state named in the question plus federal rules, and answers with `gemini-3.1-flash-lite`, citing numbered sources.

**`src/image-preprocessing`**: [README](src/image-preprocessing/README.md). Builds the CNN training set from the Kaggle "A Large-Scale Fish Dataset" and Fishnet Open Images:
- crops each fish (mask or bounding box), up to 512 px
- splits train/val/test by source photo or catch event, so near-duplicates never cross splits, and rebalances rare classes
- audits for leakage
- merges into one folder per class, ready for `ImageFolder`
- uploads to GCS and versions with DVC

**`src/cnn-training`**: `poisson_cnn.ipynb` fetches `dataset_v2` with `dvc get`, then fine-tunes MobileNetV2 (ImageNet weights) in TensorFlow/Keras: first the classifier head only, then the full network. Runs are logged to Weights & Biases.

**`src/cnn-deployment`, `src/deployment`**: placeholders for model serving and GCP infrastructure.

## Testing

API service tests (endpoint shapes, input validation, CORS). From `src/api-service`:

```bash
docker build -t poisson-api-service .
```

```bash
docker run --rm poisson-api-service pytest -q
```

The other services have no automated tests yet. The image pipeline has a built-in leakage audit (`python cli.py --audit`).

## Troubleshooting

- **"port is already allocated"** on 8080, 9000 or 8000: another container (e.g. one started with an older `docker run` command) is using the port. Find it with `docker ps` and stop it with `docker stop <name>`.
- **"container name ... is already in use"**: a container left over from the old per-folder compose files has the same name. Remove it with `docker rm <name>`; data in `src/llm-rag/docker-volumes` is not affected.
- **The chat says "Sorry, something went wrong"**: the API isn't running, or the page wasn't opened at http://localhost:8080 (the only origin the API allows). The browser's developer console shows the exact error.
- **`ERROR: could not mount gs://rag-regulation-docs/docs`** in the llm-rag container: the key file is missing from `../secrets`, or it can't access the bucket.
- **`$'\r': command not found`** when running a `.sh` script: the file has Windows line endings. Fix with `sed -i 's/\r$//' <script>`; the `.gitattributes` files keep fresh checkouts correct.

## Project proposal

### Scope and Objectives
- An application that combines image detection with location- and date-specific regulation lookup to help anglers rapidly determine whether a caught fish should be released, can legally be kept, or requires further verification.
- Build a fish-identifying model based on a pretrained image-classification model and fine-tune it on the fish-species dataset.
- The project will focus on a pilot set of common marine fish species and a limited number of states or water bodies, to allow us to build and evaluate an end-to-end system without attempting to model every fish species or regulation in the United States.

### Scalability
- Although the initial prototype will cover a limited number of species and locations, the system will be designed so that additional species and jurisdictions can be added without rebuilding the entire application.
- Regulations can be stored separately in a structured database, so regulatory information can be updated independently of the image model.
- User feedback can also be used for further training. The system will be built to accommodate multiple users at once.

### Model input
- Fishing regulations data
    - **Federal:** [U.S. Electronic Code of Federal Regulations, Title 50](https://www.ecfr.gov/reader-aids/ecfr-developer-resources/rest-api-interactive-documentation)
    - **State and regional:** regulation booklets and web pages listed in `src/llm-rag/regs_data_input/regional_regulations.csv`
- Image of a fish to be identified
- Current date and location

### Model output
The app returns one of three outcomes:
1. Release
2. Legal to keep
3. Cannot confirm

The model should report uncertainty honestly.

### Evaluation Strategy
- We will evaluate the application based on whether our model outperforms an online chatbot with the same input.
- The regulation component will be treated separately from the image classifier. Once the species is identified, return size regulations or a release suggestion based on user input for location and time.
