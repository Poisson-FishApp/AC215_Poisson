# Zero-Shot Deploy

Serves the zero-shot classifier built by [`zero-shot`](../zero-shot/README.md): BioCLIP 2 choosing between 1,974 classes, weighted by the angler's jurisdiction. It is the app's fish identifier: `api-service`'s `POST /predict` forwards the photo here with the jurisdiction confirmed through [`location-service`](../location-service/README.md), which loads the same release's boundaries. (With `CLASSIFIER=cnn`, `api-service` uses [`cnn-deploy`](../cnn-deploy/README.md) instead.)

```
image (+ state)  ──▶  zero-shot-deploy :8002/predict  ──▶  species, confidence, confirmed, tier, rag_keys, top_k
                                   │ at startup
                                   ▼
             gs://poisson-app/models/zero-shot/<release>/       classes.csv, text_features.pt, release.json
             gs://poisson-app/models/bioclip-2/<revision>/      the BioCLIP 2 weights the release names
```

## What it does

1. **Pulls a release** published by `zero-shot`'s `cli.py --publish`: `classes.csv` (each class's key, names, `rag_keys`, and where it is home and nearby), `text_features.pt` (the class embeddings, so the server never encodes text) and `release.json` (BioCLIP revision, tier weights, confidence cutoff, commit, data version, test scores). By default it takes the newest `release_<timestamp>` that has a `release.json`, then the BioCLIP 2 weights that release names. Everything is cached in `MODEL_DIR` (a volume in Docker Compose, so the 1.7 GB of weights download once).
2. **Takes an image**, uploaded to `POST /predict` or given as a file path to `predict`, and optionally the angler's jurisdiction as `state`: a state's full name (`Florida`, `District of Columbia`) or a federal region (`Federal - Gulf`), as `location-service` returns it.
3. **Preprocesses it like the pipeline's evaluation:** Pillow reads JPEG, PNG, WebP and iPhone HEIC; the photo is turned upright from its EXIF rotation; BioCLIP 2's own transform resizes and normalises it.
4. **Compares it with every class.** With a state, each class's probability is multiplied by its tier's weight (home 1, nearby 0.5, elsewhere 0.2, from `release.json`) and renormalised. Nothing is removed, so a clear photo of a rare visitor can still win.
5. **Returns a prediction:**

```json
{
  "species": "cero",
  "common_name": "cero",
  "scientific_name": "Scomberomorus regalis",
  "confidence": 0.628,
  "tier": "home",
  "confirmed": false,
  "rag_keys": [],
  "state": "Florida",
  "top_k": [
    {"species": "cero", "common_name": "cero", "scientific_name": "Scomberomorus regalis", "confidence": 0.628, "tier": "home"},
    {"species": "atlantic_spanish_mackerel", "common_name": "atlantic spanish mackerel", "scientific_name": "Scomberomorus maculatus", "confidence": 0.165, "tier": "home"},
    {"species": "dolphin", "common_name": "dolphin", "scientific_name": "Coryphaena hippurus", "confidence": 0.060, "tier": "home"}
  ],
  "model": "release_1794239344/bioclip-2@2957b32"
}
```

| Field | Meaning |
|---|---|
| `species` | The top class's `class_key` (`non_fish` when there's no fish) |
| `confidence` | Its probability after the state weighting |
| `confirmed` | `true` when it's a fish and `confidence` is at least the cutoff (0.7 by default); `false` means the app answers **cannot confirm** |
| `tier` | `home`, `nearby` or `elsewhere` in the given state; `null` without a state |
| `rag_keys` | What to pass to the regulations search (`llm-rag`). Empty for a species no regulation document covers: the app answers **cannot confirm** |
| `state` | The state it was given, or `null` |
| `top_k` | The top classes, for display |
| `model` | Release and BioCLIP revision |

## Requirements

- `data-service-account.json` in the `secrets` folder next to the repo folder (not committed), with read access to `gs://poisson-app/models/`. Not needed on a GCP VM with an attached service account, or on Cloud Run.
- A release and the BioCLIP 2 weights in the bucket (from `zero-shot`: `cli.py --upload-model` once per revision, then `cli.py --publish`).

## Running it

### With Docker Compose

The root [`docker-compose.yml`](../../docker-compose.yml) runs this server as the `zero-shot-deploy` service. From the repo root:

```bash
docker compose up --build                     # the whole app
docker compose up --build zero-shot-deploy    # or just this service
```

The first start downloads the weights into the `zero-shot-cache` volume (`docker volume rm poisson_zero-shot-cache` clears it). `curl localhost:8002/health` answers once the model is loaded. Compose sets `MODEL_RELEASE` from `ZERO_SHOT_RELEASE` (default `latest`), the same as `location-service`.

On the GCP VM, stack `docker-compose.gcp.yml` to use the VM's credentials and NVIDIA GPUs (see the root README's [Running on a GCP VM](../../README.md#running-on-a-gcp-vm)):

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml up -d --build
```

The VM needs the NVIDIA driver (>= 580, for CUDA 13) and the NVIDIA Container Toolkit, which GCP's Deep Learning VM images include. `GET /health` reports the device (`cuda`, or `cpu` on a Mac).

### On its own

| Dockerfile | PyTorch | Image | Used by |
|---|---|---|---|
| `Dockerfile` | CUDA builds from `uv.lock` (uses an NVIDIA GPU when it sees one, else the CPU) | ~18 GB | Docker Compose, the GPU VM |
| `Dockerfile.cpu` | CPU builds from download.pytorch.org at the same versions; everything else from `uv.lock` | 1.6 GB | Cloud Run, CI |

From `src/zero-shot-deploy`:

```bash
docker build -t poisson-zero-shot-deploy .            # or: docker build -f Dockerfile.cpu -t zero-shot-deploy-cpu .
docker run --rm -p 8002:8002 \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  poisson-zero-shot-deploy
```

The release and weights download and load before the server accepts requests. Then:

```bash
curl localhost:8002/health
curl -F "file=@/path/to/fish.jpg" "localhost:8002/predict?state=Florida&top_k=5"
```

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `{"status": "ok", "model": ..., "classes": 1974, "device": "cuda", "confidence_threshold": 0.7}` |
| `POST /predict` | Form field `file`: the image. Optional query parameters `state` (full name or federal region) and `top_k` (default 3) | The prediction above. `400` if the file is empty, isn't a readable image, or the state is unknown |

Interactive API docs are at http://localhost:8002/docs.

To predict one image without the server, add `-v /path/to/fish.jpg:/images/fish.jpg:ro` to the `docker run` above and end it with `python zero_shot_deploy.py predict /images/fish.jpg --state Florida`. Without Docker:

```bash
uv run python zero_shot_deploy.py predict path/to/fish.jpg --state Florida    # on the Mac's GPU
uv run python zero_shot_deploy.py serve --port 8002
```

With `MODEL_RELEASE` pinned and its files already in `MODEL_DIR`, no bucket access is needed.

**Keep PyTorch versions in step.** torch, torchvision and open-clip-torch are pinned in `pyproject.toml` to the versions in `zero-shot`'s `uv.lock`, which computed the release's text features. Upgrade them in both, and update `TORCH_VERSION` and `TORCHVISION_VERSION` in `Dockerfile.cpu` (the build fails if they don't match `pyproject.toml`).

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_RELEASE` | `latest` | A release folder name, e.g. `release_1794239344`, or `latest` for the newest complete one |
| `CONFIDENCE_THRESHOLD` | the release's (`0.7`) | Below it, `confirmed` is `false` |
| `GCS_BUCKET` | `poisson-app` | Bucket the release and weights are read from |
| `RELEASE_PREFIX` | `models/zero-shot` | Bucket folder `zero-shot` publishes releases to |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-zero-shot` (the system temp folder outside Docker) | Local download cache |
| `PORT` | `8002` | Server port (also `--port`); Cloud Run sets it to 8080 |

Pin `MODEL_RELEASE` for anything users see: with `latest`, a new `--publish` changes the served classes the next time the container starts. `GET /health` shows which release is loaded.

## Tests

```bash
uv run pytest
# or, as CI does (the CPU image):
docker build -f Dockerfile.cpu --target test -t poisson-zero-shot-deploy:test . && docker run --rm poisson-zero-shot-deploy:test
```

BioCLIP is stubbed (`tests/helpers.py`: a model that always sees one class, and a four-class `classes.csv`), so no release or weights are downloaded. `tests/unit/` covers tiers and tier weights, the confidence cutoff, the response shape, decoding (including EXIF rotation) and finding, downloading and loading releases; `tests/integration/` covers the HTTP endpoints, `state`, `top_k` and input validation. More in [docs/testing.md](../../docs/testing.md).

## Deployment

`./deploy.sh zero-shot-deploy` builds `Dockerfile.cpu` and deploys it to Cloud Run (us-central1) with 4 CPU and 8 GiB, private: only `api-service` calls it, with an ID token. It runs as its own `zero-shot-deploy` service account with read-only access to `gs://poisson-app`, so no key file is needed. `MODEL_RELEASE` is pinned to the newest release at deploy time, the same one `location-service` gets. Loading the model takes about 20 s after the download, and `/tmp` (the weights) counts towards the instance's memory. See the root README's [Deploying to Cloud Run](../../README.md#deploying-to-cloud-run).

## Notes and limitations

- **Accuracy** on 20,825 iNaturalist test photos of 58 species with all 1,974 classes offered (`zero-shot`'s `results/combined_latest_test_inaturalist_all_classes/`, computed before `classes.csv` was rebuilt from `species_v1.2`):
  - 68.9% with no state;
  - with a state, 77.7% when the species is home there, 72.0% when nearby, 65.7% when elsewhere (`location_simulation.csv`);
  - at the 0.7 cutoff, 44.7% of photos get an answer and 95.8% of those answers are right.

  The test photos only cover the image dataset's species, not the GBIF-only classes.
- **Most GBIF species have no `rag_keys`.** Only 73 of 1,418 belong to a group a regulation document covers (pinfish → `porgies`); for the others the app answers "cannot confirm".
- **Speed:** one photo per request; about 1 s on CPU (Docker on a Mac), a fraction of that on the VM's GPU, about 2 s on Cloud Run.
