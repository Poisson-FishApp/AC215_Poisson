# CNN Deploy

Serves the MobileNetV2 model trained by [`cnn-training`](../cnn-training/README.md): it pulls the model from the bucket, preprocesses an image the same way as training, and returns the predicted species with a confidence score. The CNN is the project's earlier identifier, kept as an alternative to [`zero-shot-deploy`](../zero-shot-deploy/README.md) (BioCLIP 2), which the app uses by default and which is the one deployed to Cloud Run. It runs with Docker Compose when the app is started with `CLASSIFIER=cnn --profile cnn`, in the CNN version of the end-to-end pipeline check (`--profile pipeline --profile cnn-pipeline`), or on its own.

```
frontend :8080  ──photo──▶  api-service :9000/predict  ──photo──▶  cnn-deploy :8001/predict
                ◀─species, confidence─                  ◀─species, confidence, top_k, model─
                                                                         │ at startup
                                                                         ▼
                                                     gs://poisson-app/models/<experiment>/
```

## What it does

1. **Pulls the model** (`<MODEL_NAME>.keras` and `labels.json`) from `gs://poisson-app/models/<experiment>/`, by default the newest `experiment_<timestamp>` folder that contains `MobileNetV2_finetuning.keras`, and caches it in `MODEL_DIR`. At startup it stops with an error if the model's number of outputs doesn't match the classes in `labels.json`.
2. **Takes an image**: an upload to `POST /predict`, or a file path to `predict`.
3. **Optionally crops to the fish** with its own copy of the [`fish-detection`](../fish-detection/README.md) detector, only when `DETECTOR_MODEL` is set (see [Settings](#settings)).
4. **Preprocesses it like training**: decode to RGB, pad (not stretch) to 224x224 with `resize_with_pad`, divide by 255. JPEG, PNG, GIF and BMP are decoded with TensorFlow, as in training; other formats PIL can read, including iPhone HEIC and WebP, go through PIL.
5. **Returns a prediction** (example values):

```json
{
  "species": "mahi_mahi",
  "confidence": 0.91,
  "top_k": [
    {"species": "mahi_mahi", "confidence": 0.91},
    {"species": "yellowfin_tuna", "confidence": 0.05},
    {"species": "non_fish", "confidence": 0.02}
  ],
  "model": "experiment_1792467904/MobileNetV2_finetuning"
}
```

`species` is a class name from `labels.json` (`non_fish` when the model sees no fish). With the detector on, the response also has `detection`: `{"cropped": true, "box": [x1, y1, x2, y2], "confidence": ...}` or `{"cropped": false}`. `api-service` passes on only `species` and `confidence`.

## Requirements

- `data-service-account.json` in the `secrets` folder next to the repo folder (not committed), with read access to `gs://poisson-app/models/` (the same key `cnn-training` and `image-preprocessing` use). Not needed on a GCP VM with an attached service account (`docker-compose.gcp.yml`).
- A trained model in the bucket, from `cnn-training`.

## Running it

### With Docker Compose (the app)

The root [`docker-compose.yml`](../../docker-compose.yml) has this server as the `cnn-deploy` service, in the `cnn` profile. From the repo root:

```bash
CLASSIFIER=cnn docker compose --profile cnn up --build
```

Without `--profile cnn` this server doesn't start; without `CLASSIFIER=cnn`, `api-service` uses `zero-shot-deploy`. The frontend is at http://localhost:8080, the API at http://localhost:9000, and this server at http://localhost:8001.

- `api-service` reaches it at `http://cnn-deploy:8001` (`CNN_DEPLOY_URL`) and forwards its `crop` query parameter.
- Compose doesn't wait for the model to load, so the app's `/predict` returns `503` until `curl localhost:8001/health` answers.
- To pin a model, uncomment `MODEL_EXPERIMENT` (and optionally `MODEL_NAME`) in the service's `environment`.
- The service doesn't mount its source folder: rebuild with `--build` after changing `cnn_deploy.py`.

The app's `POST /predict` with `CLASSIFIER=cnn` returns `200` with `{"species", "confidence"}`; `400` if the upload is empty or not an image (checked by `api-service`) or this server couldn't decode it (its message passed through); `503` ("The fish identifier is not available right now") if this server isn't running or is still loading; `502` for any other error from it.

### On its own

From `src/cnn-deploy`:

```bash
docker build -t poisson-cnn-deploy .
docker run --rm -p 8001:8001 \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  poisson-cnn-deploy
```

The model downloads and loads before the server accepts requests. Then:

```bash
curl localhost:8001/health
curl -F "file=@/path/to/fish.jpg" "localhost:8001/predict?top_k=5"
```

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `{"status": "ok", "model": "<experiment>/<model name>", "detector": <DETECTOR_MODEL or null>}` |
| `POST /predict` | Form field `file`: the image. Query parameters `top_k` (default 3) and `crop` (default `true`; `false` skips the detector) | The prediction above. `400` if the file is empty or isn't a readable image |
| `POST /detect` | Form field `file` | `{"enabled", "found", "width", "height"}`, plus `box` and `confidence` when a fish is found. The app uses `detector-service` for this instead |

Interactive API docs are at http://localhost:8001/docs. The port is 8001 because ChromaDB uses 8000 in the root `docker-compose.yml`.

To predict one image without the server, add `-v /path/to/fish.jpg:/images/fish.jpg:ro` to the `docker run` above and end it with `python cnn_deploy.py predict /images/fish.jpg` (add `--top-k 5` for more candidates).

TensorFlow 2.21.0 and Keras 3.15.1 are pinned in `uv.lock` to the same versions as `cnn-training`, so the saved `.keras` files load. If you upgrade them in one container, upgrade them in the other.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_EXPERIMENT` | `latest` | An experiment folder, e.g. `experiment_1792467904`, or `latest` for the newest one that has `MODEL_NAME` |
| `MODEL_NAME` | `MobileNetV2_finetuning` | Or `MobileNetV2_head_only` for a head-only model |
| `GCS_BUCKET` | `poisson-app` | Bucket the model is read from |
| `MODEL_OUTPUT_PREFIX` | `models` | Bucket folder `cnn-training` uploads experiments to |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-model` | Local download cache |
| `PORT` | `8001` | Server port (also `--port`) |
| `DETECTOR_MODEL` | empty (off) | ONNX detector for server-side cropping: a blob in `GCS_BUCKET` (e.g. `models/fish-detector/run_1794104166/best.onnx`) or a local path. In Compose, set it with `CNN_DETECTOR_MODEL` |
| `DETECTOR_CONF` | `0.30` | Below this, the whole image is classified |
| `DETECTOR_MARGIN` | `0.15` | Box expansion on each side |

Pin `MODEL_EXPERIMENT` for anything users see: with `latest`, any new training run, including a 1-epoch smoke test or the CNN pipeline check's run, changes the served model the next time the container starts. `GET /health` shows which model is loaded.

In the app, the frontend first asks [`detector-service`](../detector-service/README.md) for a crop and lets the angler confirm it, then sends `crop=false`. This server's own detector therefore only acts when that step was skipped (detector-service off, or no fish found).

## Notes and limitations

- **The model isn't accurate enough for users.** The documented run (`experiment_1792467904`) reaches 60.5% test accuracy after fine-tuning and overfits; see [`cnn-training`](../cnn-training/README.md#training-run-experiment_1792467904). On a clear photo of a person holding a mahi-mahi it predicts `non_fish` (69%), then `shrimp` (30%). Check `MobileNetV2_<phase>_model_metrics.json` and the W&B per-class accuracy before serving a model.
- **Training images are crops of a single fish,** while user photos usually show a person holding one. Padding a tall phone photo to 224x224 leaves the fish small, and the person may push the prediction towards `non_fish` (whose training examples include `Human` boxes). Cropping to the fish first helps.
- **EXIF orientation is ignored**, as in training: a phone photo stored sideways is classified sideways.
- **The classes come from the training datasets** (Kaggle market fish and Fishnet longline species) and don't include common recreational species such as largemouth bass.
