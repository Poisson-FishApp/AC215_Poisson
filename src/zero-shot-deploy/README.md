# Zero-Shot Deployment for Fish Species Classification

Serves the zero-shot classifier built by [`zero-shot`](../zero-shot/README.md): BioCLIP 2 choosing between about 1,970 classes, weighed by the angler's jurisdiction. It pulls a release from the bucket, takes an image (and optionally a state or federal region), and returns the predicted species, its confidence, whether it's confident enough to name, and the keys the regulations search (`llm-rag`) needs.

It is **the app's fish identifier**: `api-service`'s `POST /predict` forwards the photo here with the confirmed jurisdiction from [`location-service`](../location-service/README.md) (unless `CLASSIFIER=cnn`, which uses [`cnn-deploy`](../cnn-deploy/README.md) instead). `location-service` loads the same release's boundaries.

```
image (+ state)  ──▶  zero-shot-deploy :8002/predict  ──▶  species, confidence, confirmed, tier, rag_keys, top_k
                                   │ at startup
                                   ▼
             gs://poisson-app/models/zero-shot/<release>/       classes.csv, text_features.pt, release.json
             gs://poisson-app/models/bioclip-2/<revision>/      the BioCLIP 2 weights the release names
```

## 0. What It Does

1. **Pulls a release** from `gs://poisson-app/models/zero-shot/<release>/`, uploaded by `zero-shot`'s `cli.py --publish`:
   - `classes.csv`: each class's key, names, `rag_keys`, and the jurisdictions where it is home and nearby;
   - `text_features.pt`: BioCLIP 2's embedding of each class's description, so the server never encodes text;
   - `release.json`: the BioCLIP revision, tier weights, confidence cutoff, git commit, data version and test scores.

   By default it uses the newest `release_<timestamp>` folder that has a `release.json`. It then pulls the **BioCLIP 2 weights that release was built with** from `gs://poisson-app/models/bioclip-2/<revision>/`. Everything is cached in `MODEL_DIR`; with Docker Compose that's a volume, so the 1.7 GB of weights are downloaded once.
2. **Takes an image**, as an upload to `POST /predict` (`serve`) or a file path (`predict`), and optionally the angler's jurisdiction as `state`: a state's full name (`Florida`, `New York`, `District of Columbia`) or a federal region (`Federal - Gulf`), as `location-service` returns it.
3. **Preprocesses it like the pipeline's evaluation:**
   - Pillow reads JPEG, PNG, WebP and iPhone HEIC;
   - the photo is turned upright using its EXIF rotation, as `image-preprocessing` does;
   - BioCLIP 2's own transform resizes and normalises it.
4. **Compares it with every class.** With a state, each class's probability is multiplied by its tier's weight (home 1, nearby 0.5, elsewhere 0.2, from `release.json`) and renormalised, as in `zero-shot`'s `bioclip2.py --state`. Nothing is removed, so a clear photo of a rare visitor can still win.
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
| `confirmed` | `true` when it's a fish and `confidence` is at least the cutoff (0.7 by default). `false` means the app should answer **cannot confirm** |
| `tier` | `home`, `nearby` or `elsewhere` in the given state; `null` without a state |
| `rag_keys` | What to pass to the regulations search (`python cli.py --chat --species ...` in `llm-rag`). Empty for a species no regulation document covers: the app answers **cannot confirm** |
| `state` | The state it was given, or `null` |
| `top_k` | The top classes, for display |
| `model` | Release and BioCLIP revision |

## 1. Requirements

- **`data-service-account.json` in the `secrets` folder next to the repo folder** (not committed): the GCP key that can read `gs://poisson-app/models/`. On a GCP VM with an attached service account, or on Cloud Run, the key isn't needed.
- **A release and the BioCLIP 2 weights in the bucket.** From `zero-shot`: `cli.py --upload-model` (once per BioCLIP revision), then `cli.py --publish`.

## 2. Running With Docker Compose

The root [`docker-compose.yml`](../../docker-compose.yml) runs this server as the `zero-shot-deploy` service, part of the app. From the repo root (`Poisson/`):

```bash
docker compose up --build                     # the whole app, this service included
```

```bash
docker compose up --build zero-shot-deploy    # or just this service
```

The first start downloads the weights (1.7 GB) into the `zero-shot-cache` volume; later starts only load them. `curl localhost:8002/health` answers once the model is loaded. To clear the cache: `docker volume rm poisson_zero-shot-cache`. Compose sets `MODEL_RELEASE` from `ZERO_SHOT_RELEASE` (default `latest`), the same as `location-service`'s.

**On the GCP VM**, stack `docker-compose.gcp.yml` to use the VM's credentials and its NVIDIA GPUs (see the root README's [Running on a GCP VM](../../README.md#running-on-a-gcp-vm)):

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml up -d --build
```

The VM needs the NVIDIA driver (>= 580, for CUDA 13) and the NVIDIA Container Toolkit, which GCP's Deep Learning VM images include. `GET /health` reports the device (`cuda`, or `cpu` on a Mac, where Docker has no GPU).

## 3. Running the Container on Its Own

### Build

```bash
cd Poisson/src/zero-shot-deploy
docker build -t poisson-zero-shot-deploy .
```

There are two Dockerfiles:

| Dockerfile | PyTorch | Image | Used by |
|---|---|---|---|
| `Dockerfile` | CUDA builds from `uv.lock` (uses an NVIDIA GPU when it sees one, else the CPU) | ~18 GB | Docker Compose, the GPU VM |
| `Dockerfile.cpu` | CPU builds from download.pytorch.org at the same versions; everything else from `uv.lock` | 1.6 GB | Cloud Run |

To build the CPU image locally:

```bash
docker build -f Dockerfile.cpu -t zero-shot-deploy-cpu .
```

torch, torchvision and open-clip-torch are pinned (`pyproject.toml`) to the versions in `zero-shot`'s `uv.lock`, which computed the release's text features. **If you upgrade them in one, upgrade them in the other**, and update `TORCH_VERSION` and `TORCHVISION_VERSION` in `Dockerfile.cpu` (the build fails if they don't match `pyproject.toml`).

### Run the server

```bash
docker run --rm -p 8002:8002 \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  poisson-zero-shot-deploy
```

The release and weights download and load before the server starts accepting requests. Then:

```bash
curl localhost:8002/health
```

```bash
curl -F "file=@/path/to/fish.jpg" "localhost:8002/predict?state=Florida&top_k=5"
```

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `{"status": "ok", "model": ..., "classes": 1974, "device": "cuda", "confidence_threshold": 0.7}` |
| `POST /predict` | form data, field `file`: the image. Optional query parameters `state` (full name or federal region) and `top_k` (default 3). | The prediction above. `400` if the file is empty, isn't a readable image, or the state is unknown. |

Interactive API docs are at http://localhost:8002/docs while the server runs.

### Predict one image

```bash
docker run --rm \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  -v /path/to/fish.jpg:/images/fish.jpg:ro \
  poisson-zero-shot-deploy python zero_shot_deploy.py predict /images/fish.jpg --state Florida
```

### Without Docker

```bash
uv run python zero_shot_deploy.py predict path/to/fish.jpg --state Florida    # on the Mac's GPU
```

`serve [--port 8002]` runs the server instead. Downloads go to `MODEL_DIR`. With `MODEL_RELEASE` pinned and its files already in `MODEL_DIR`, no bucket access is needed.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_RELEASE` | `latest` | A release folder name, e.g. `release_1794239344`, or `latest` for the newest complete one |
| `CONFIDENCE_THRESHOLD` | the release's (`0.7`) | Below it, `confirmed` is `false` |
| `GCS_BUCKET` | `poisson-app` | Bucket the release and weights are read from |
| `RELEASE_PREFIX` | `models/zero-shot` | Bucket folder `zero-shot` publishes releases to |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-zero-shot` (the system temp folder outside Docker) | Local download cache |
| `PORT` | `8002` | Server port (also `--port`); Cloud Run sets it to 8080 |

**Pin `MODEL_RELEASE` for anything users see.** With `latest`, a new `--publish` changes the served classes the next time the container starts. `GET /health` shows which release is loaded.

## 4. Cloud Run

`./deploy.sh zero-shot-deploy` builds `Dockerfile.cpu` and deploys it to Cloud Run (us-central1) with 4 CPU and 8 GiB, private: only `api-service` calls it, with an ID token. It runs as its own `zero-shot-deploy` service account, with read-only access to `gs://poisson-app`, so no key file is needed. `MODEL_RELEASE` is pinned to the newest release at deploy time, the same one `location-service` gets. A prediction takes about 2 s on CPU; loading the model takes about 20 s after the download, and `/tmp` (the weights) counts towards the instance's memory. See the root README's [Deploying to Cloud Run](../../README.md#deploying-to-cloud-run).

## 5. Notes and Limitations

- **Accuracy** (20,825 iNaturalist test photos of 58 species, all 1,974 classes offered; zero-shot's `results/`, computed before the species_v1.2 rebuild):
  - 68.9% with no state;
  - with a state, 77.7% when the species is home there, 72.0% when it's nearby, 65.7% when it's elsewhere (`location_simulation.csv`);
  - at the 0.7 cutoff, 44.7% of photos get an answer and 95.8% of those answers are right.

  The test photos only cover species that were classes before the GBIF species were added; see `zero-shot`'s README.
- **Most GBIF species have no `rag_keys`.** Only 73 of 1,418 belong to a group a regulation document covers (pinfish → `porgies`). For the others the app answers "cannot confirm", since no regulation applies.
- **One photo at a time per request.** On CPU (Docker on a Mac) a prediction takes about a second; on the VM's GPU, a fraction of that; on Cloud Run, about 2 s.

## 6. Tests

```bash
uv run pytest                     # or, as CI does (the CPU image; the CUDA one is ~18 GB):
docker build -f Dockerfile.cpu --target test -t poisson-zero-shot-deploy:test . && docker run --rm poisson-zero-shot-deploy:test
```

BioCLIP is stubbed (`tests/helpers.py`: a model that always sees one class, and a four-class `classes.csv`),
so the tests check the service's own work without downloading a release or the weights. `tests/unit/`:
each class's tier for a state and the tier weights, the confidence cutoff, the answer's shape and `top_k`,
that a state multiplies each class's probability by its tier's weight, decoding (including the EXIF
rotation), finding and downloading the newest complete release, and loading one from disk.
`tests/integration/`: the HTTP endpoints, `state` and `top_k`, and input validation. More in
[docs/testing.md](../../docs/testing.md).
