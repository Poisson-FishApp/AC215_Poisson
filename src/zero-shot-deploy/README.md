# Zero-Shot Deployment for Fish Species Classification

Serves the zero-shot classifier built by [`zero-shot`](../zero-shot/README.md): BioCLIP 2 choosing between about 1,960 classes, weighed by the angler's state. It pulls a release from the bucket, takes an image (and optionally a state), and returns the predicted species, its confidence, whether it's confident enough to name, and the keys the regulations search (`llm-rag`) needs.

It mirrors [`cnn-deploy`](../cnn-deploy/README.md) and runs **on its own for now**: `api-service` still forwards photos to `cnn-deploy`. Its response keeps `species` and `confidence`, the two fields `api-service` reads, so it could be swapped in later.

```
image (+ state)  ──▶  zero-shot-deploy :8002/predict  ──▶  species, confidence, confirmed, tier, rag_keys, top_k
                                   │ at startup
                                   ▼
             gs://poisson-app/models/zero-shot/<release>/       classes.csv, text_features.pt, release.json
             gs://poisson-app/models/bioclip-2/<revision>/      the BioCLIP 2 weights the release names
```

## 0. What It Does

1. **Pulls a release** from `gs://poisson-app/models/zero-shot/<release>/`, uploaded by `zero-shot`'s `cli.py --publish`:
   - `classes.csv`: each class's key, names, `rag_keys`, and the states where it is home and nearby;
   - `text_features.pt`: BioCLIP 2's embedding of each class's description, so the server never encodes text;
   - `release.json`: the BioCLIP revision, tier weights, confidence cutoff, git commit, data version and test scores.

   By default it uses the newest `release_<timestamp>` folder. It then pulls the **BioCLIP 2 weights that release was built with** from `gs://poisson-app/models/bioclip-2/<revision>/`. Everything is cached in `MODEL_DIR`; with Docker Compose that's a volume, so the 1.7 GB of weights are downloaded once.
2. **Takes an image**, as an upload to `POST /predict` (`serve`) or a file path (`predict`), and optionally the angler's state by full name (`Florida`, `New York`, `District of Columbia`).
3. **Preprocesses it like the pipeline's evaluation:**
   - Pillow reads JPEG, PNG, WebP and iPhone HEIC;
   - the photo is turned upright using its EXIF rotation, as `image-preprocessing` does;
   - BioCLIP 2's own transform resizes and normalises it.
4. **Compares it with every class.** With a state, each class's probability is multiplied by its tier's weight (home 1, nearby 0.5, elsewhere 0.2) and renormalised, as in `zero-shot`'s `bioclip2.py --state`. Nothing is removed, so a clear photo of a rare visitor can still win.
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
| `confirmed` | `true` when it's a fish and `confidence` is at least the cutoff (0.7 by default: 95.8% of such answers were right on the iNaturalist test photos). `false` means the app should answer **cannot confirm** |
| `tier` | `home`, `nearby` or `elsewhere` in the given state; `null` without a state |
| `rag_keys` | What to pass to the regulations search (`python cli.py --chat --species ...` in `llm-rag`). Empty for a species no regulation document covers: the app answers **cannot confirm** |
| `top_k` | The top classes, for display |
| `model` | Release and BioCLIP revision |

## 1. Requirements

- **`data-service-account.json` in the `secrets` folder next to the repo folder** (not committed): the GCP key that can read `gs://poisson-app/models/`, the same one `cnn-deploy` uses. On a GCP VM with an attached service account the key isn't needed; see `docker-compose.gcp.yml`.
- **A release and the BioCLIP 2 weights in the bucket.** From `zero-shot`: `cli.py --upload-model` (once per BioCLIP revision), then `cli.py --publish`.

## 2. Running With Docker Compose

The root [`docker-compose.yml`](../../docker-compose.yml) has this server as the `zero-shot-deploy` service, in the `zero-shot` profile, so `docker compose up` (the app) doesn't start it. From the repo root (`Poisson/`):

```bash
docker compose --profile zero-shot up --build zero-shot-deploy
```

The first start downloads the weights (1.7 GB) into the `zero-shot-cache` volume; later starts only load them. `curl localhost:8002/health` answers once the model is loaded. To clear the cache: `docker volume rm poisson_zero-shot-cache`.

**On the GCP VM**, stack `docker-compose.gcp.yml` to use the VM's credentials and its NVIDIA GPUs:

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml --profile zero-shot up -d --build zero-shot-deploy
```

The image has PyTorch with CUDA 13; the VM needs the NVIDIA driver (>= 580) and the NVIDIA Container Toolkit, which GCP's Deep Learning VM images include. `GET /health` reports the device (`cuda`, or `cpu` on a Mac, where Docker has no GPU).

## 3. Running the Container on Its Own

### Build

```bash
cd Poisson/src/zero-shot-deploy
docker build -t poisson-zero-shot-deploy .
```

The image is large (~6 GB, mostly CUDA libraries). torch, torchvision and open-clip-torch are pinned to the versions in `zero-shot`'s `uv.lock`, which computed the release's text features. **If you upgrade them in one, upgrade them in the other.**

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
curl -F "file=@/path/to/fish.jpg" localhost:8002/predict
curl -F "file=@/path/to/fish.jpg" "localhost:8002/predict?state=Florida&top_k=5"
```

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `{"status": "ok", "model": ..., "classes": 1960, "device": "cuda", "confidence_threshold": 0.7}` |
| `POST /predict` | form data, field `file`: the image. Optional query parameters `state` (full name) and `top_k` (default 3). | The prediction above. `400` if the file is empty, isn't a readable image, or the state is unknown. |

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

Downloads go to `MODEL_DIR` (default `/tmp/poisson-zero-shot`). With `MODEL_RELEASE` pinned and its files already in `MODEL_DIR`, no bucket access is needed.

### Choosing a release

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_RELEASE` | `latest` | A release folder name, e.g. `release_1794239344`, or `latest` for the newest complete one |
| `CONFIDENCE_THRESHOLD` | the release's (`0.7`) | Below it, `confirmed` is `false` |
| `GCS_BUCKET` | `poisson-app` | Bucket the release and weights are read from |
| `RELEASE_PREFIX` | `models/zero-shot` | Bucket folder `zero-shot` publishes releases to |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-zero-shot` | Local download cache |
| `PORT` | `8002` | Server port (also `--port`) |

**Pin `MODEL_RELEASE` for anything users see.** With `latest`, a new `--publish` changes the served classes the next time the container starts. `GET /health` shows which release is loaded.

## 4. Notes and Limitations

- **Accuracy (release_1794239344, 20,825 iNaturalist test photos of 56 species):**
  - 68.9% with no state;
  - with a state, 77.7% when the species is home there, 72.2% when it's nearby, 64.2% when it's elsewhere;
  - at the 0.7 cutoff, 95.8% of confident answers are right.

  The test photos only cover species that were classes before the GBIF species were added, so this measures what their look-alikes cost, not what the new species gain. See `zero-shot`'s README.
- **Most new species (from GBIF) have no `rag_keys`.** Only 63 of 1,404 belong to a group a regulation document covers (pinfish → `porgies`). For the others the app should answer "cannot confirm", since no regulation applies.
- **The state must be a full name.** Turning the location service's coordinates or codes into one is left for when this is wired into the app.
- **One photo at a time on the GPU or CPU.** On CPU (Docker on a Mac) a prediction takes about a second; on the VM's GPU, a fraction of that.
