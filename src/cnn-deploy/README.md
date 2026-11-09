# CNN Deployment for Fish Species Classification

Serves the fish-species model trained by [`cnn-training`](../cnn-training/README.md). It pulls the model from the bucket, takes an image, preprocesses it the same way as training, and returns the predicted species with a confidence score.

**It's kept, but no longer the app's default identifier.** The app now uses [`zero-shot-deploy`](../zero-shot-deploy/README.md) (BioCLIP 2). To run the app with this CNN instead, start it with its profile and tell `api-service` to use it:

```bash
CLASSIFIER=cnn docker compose --profile cnn up --build
```

Then the frontend sends a photo to [`api-service`](../api-service)'s `POST /predict`, which forwards it to this service. The end-to-end pipeline's CNN version (`--profile pipeline --profile cnn-pipeline`) still trains a quick CNN and serves it from here. It can also run on its own, as an HTTP server or as a one-off command-line prediction.

```
frontend :8080  ──photo──▶  api-service :9000/predict  ──photo──▶  cnn-deploy :8001/predict
                ◀─species, confidence─                  ◀─species, confidence, top_k, model─
                                                                         │ at startup
                                                                         ▼
                                                     gs://poisson-app/models/<experiment>/
```

## 0. What It Does

1. **Pulls the model** from `gs://poisson-app/models/<experiment>/`: `<MODEL_NAME>.keras` and `labels.json`. By default it uses the newest `experiment_<timestamp>` folder that contains `MobileNetV2_finetuning.keras`. The files are cached in `MODEL_DIR`, so each container downloads them once.
2. **Takes an image**: an upload to `POST /predict` (`serve`), or a file path (`predict`).
3. **Preprocesses it exactly like training**: decode to RGB, pad (not stretch) to 224x224 with `resize_with_pad`, divide by 255 to get [0, 1]. The model itself rescales to MobileNetV2's [-1, 1] range, so nothing else is needed here. JPEG, PNG, GIF and BMP are decoded with TensorFlow, the same decoder family training uses. Other formats PIL can read, including iPhone HEIC and WebP, go through PIL.
4. **Returns a prediction** (example values):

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

`species` is a class name from `labels.json` (snake_case, e.g. `mahi_mahi`, or `non_fish` when the model sees no fish). `api-service` passes on only `species` and `confidence`, which is what the frontend expects.

At startup it checks that the model's number of outputs matches the number of classes in `labels.json`, and stops with an error if they differ.

## 1. Requirements

- **`data-service-account.json` in the `secrets` folder next to the repo folder** (not committed): a GCP service account key that can read objects under `gs://poisson-app/models/`. It's the same key `cnn-training` and `image-preprocessing` use. On a GCP VM with an attached service account the key isn't needed; see `docker-compose.gcp.yml`.
- **A trained model in the bucket.** Run `cnn-training` first.

## 2. Running With Docker Compose (the app)

The root [`docker-compose.yml`](../../docker-compose.yml) has this server as the `cnn-deploy` service, in the `cnn` profile. To run it with ChromaDB, `api-service` and the frontend, from the repo root (`Poisson/`):

```bash
CLASSIFIER=cnn docker compose --profile cnn up --build
```

Without `--profile cnn` this server doesn't start; without `CLASSIFIER=cnn`, `api-service` uses `zero-shot-deploy` (which still starts, as a default service).

| Service | URL |
|---|---|
| Frontend | http://localhost:8080 |
| API (`POST /predict` for the frontend) | http://localhost:9000 |
| This server, directly | http://localhost:8001 |

- **`api-service` reaches this server at `http://cnn-deploy:8001`**, set by `CNN_DEPLOY_URL` in the compose file.
- **The model takes a little while to download and load after `up`.** Compose starts `api-service` without waiting for it, so the app's `/predict` returns `503` until `curl localhost:8001/health` answers.
- **To pin a model**, uncomment `MODEL_EXPERIMENT` (and optionally `MODEL_NAME`) in the `cnn-deploy` service's `environment` section. See [Choosing a model](#choosing-a-model).
- **After changing `cnn_deploy.py`**, rebuild with `docker compose up --build`. Unlike `api-service`, this service doesn't mount its source folder, so edits don't apply until the image is rebuilt.

What the app's `POST /predict` (port 9000) returns:

| Situation | Status | Response |
|---|---|---|
| Prediction succeeded | `200` | `{"species": ..., "confidence": ...}` |
| The upload isn't an image (by content type), or is empty | `400` | Checked by `api-service` before forwarding |
| This server couldn't decode the image | `400` | This server's error message, passed through |
| This server isn't running or is still loading the model | `503` | `"The fish identifier is not available right now"` |
| This server returned any other error | `502` | `"The fish identifier returned an error"` |

## 3. Running the Container on Its Own

### Build

```bash
cd Poisson/src/cnn-deploy
docker build -t poisson-cnn-deploy .
```

The image needs no gcsfuse, OpenCV or extra privileges. TensorFlow 2.21.0 and Keras 3.15.1 are pinned in `uv.lock` to the same versions as `cnn-training`, so the saved `.keras` files load. **If you upgrade TensorFlow or Keras in one container, upgrade it in the other.**

### Run the server

```bash
docker run --rm -p 8001:8001 \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  poisson-cnn-deploy
```

The model downloads and loads before the server starts accepting requests. Then:

```bash
curl localhost:8001/health
curl -F "file=@/path/to/fish.jpg" localhost:8001/predict
curl -F "file=@/path/to/fish.jpg" "localhost:8001/predict?top_k=5"
```

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `{"status": "ok", "model": "<experiment>/<model name>"}` |
| `POST /predict` | form data, field `file`: the image. Optional query parameter `top_k` (default 3). | The full prediction above. `400` if the file is empty or isn't a readable image. |

Interactive API docs are at http://localhost:8001/docs while the server runs.

The port is 8001 because ChromaDB uses 8000 in the root `docker-compose.yml`.

### Predict one image

```bash
docker run --rm \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  -v /path/to/fish.jpg:/images/fish.jpg:ro \
  poisson-cnn-deploy python cnn_deploy.py predict /images/fish.jpg
```

Add `--top-k 5` to list more candidates.

### Choosing a model

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_EXPERIMENT` | `latest` | An experiment folder name, e.g. `experiment_1792467904`, or `latest` for the newest one that has `MODEL_NAME` |
| `MODEL_NAME` | `MobileNetV2_finetuning` | `MobileNetV2_finetuning`, or `MobileNetV2_head_only` for a head-only run |
| `GCS_BUCKET` | `poisson-app` | Bucket the model is read from |
| `MODEL_OUTPUT_PREFIX` | `models` | Bucket folder `cnn-training` uploads experiments to |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-model` | Local download cache |
| `PORT` | `8001` | Server port (also `--port`) |

For example, to serve the head-only model of a specific run:

```bash
docker run --rm -p 8001:8001 \
  -e MODEL_EXPERIMENT=experiment_1792467904 \
  -e MODEL_NAME=MobileNetV2_head_only \
  ... poisson-cnn-deploy
```

**Pin `MODEL_EXPERIMENT` for anything users see.** With `latest`, a new training run, including a 1-epoch smoke test or the end-to-end pipeline's 1+1-epoch run, changes the served model the next time the container starts. `GET /health` shows which model is loaded.

## 4. Notes and Limitations

- **The current model isn't accurate enough for users yet.** In the full training run (`experiment_1792467904`: 15 head epochs, then 10 fine-tuning epochs), test accuracy is 59.5% for the head-only model and 60.5% after fine-tuning. Training accuracy reached 99.9% while validation stayed around 59%, so the model is overfitting. On a clear photo of a person holding a mahi-mahi it predicts `non_fish` (69%), then `shrimp` (30%). Check `MobileNetV2_<phase>_model_metrics.json` and the W&B per-class accuracy before serving a model.
- **Training images are crops of a single fish;** user photos usually show a person holding a fish. Padding a tall phone photo to 224x224 leaves the fish small, and the person may push the prediction towards `non_fish` (whose training examples include `Human` boxes). Cropping to the fish before predicting would help.
- **EXIF orientation is ignored**, as in training. A phone photo stored sideways is classified sideways.
- **The class list comes from the training datasets** (Kaggle market fish and Fishnet longline species). It doesn't include common recreational species such as largemouth bass.
