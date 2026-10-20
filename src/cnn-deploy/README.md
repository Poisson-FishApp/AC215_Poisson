# CNN Deployment for Fish Species Classification

Serves the fish-species model trained by [`cnn-training`](../cnn-training/README.md). It pulls the model from the bucket, takes an image, preprocesses it the same way as training, and returns the predicted species with a confidence score. It runs either as a one-off command-line prediction or as an HTTP server.

## 0. What It Does

1. **Pulls the model** from `gs://poisson-app/models/<experiment>/`: `<MODEL_NAME>.keras` and `labels.json`. By default it uses the newest `experiment_<timestamp>` folder that contains `MobileNetV2_finetuning.keras`. The files are cached in `MODEL_DIR`, so each container downloads them once.
2. **Takes an image**: a file path (`predict`) or an upload to `POST /predict` (`serve`).
3. **Preprocesses it exactly like training**: decode to RGB, pad (not stretch) to 224x224 with `resize_with_pad`, divide by 255. JPEG, PNG, GIF and BMP are decoded with TensorFlow, the same decoder family training uses. Other formats PIL can read, including iPhone HEIC and WebP, go through PIL.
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
  "model": "experiment_1792445549/MobileNetV2_finetuning"
}
```

`species` and `confidence` match the response that [`api-service`](../api-service)'s `/predict` and the frontend already expect. `species` is a class name from `labels.json` (snake_case, e.g. `mahi_mahi`, or `non_fish` when the model sees no fish).

At startup it checks that the model's number of outputs matches the number of classes in `labels.json`, and stops with an error if they differ.

## 1. Deployment Container

**Requires `data-service-account.json` in the `secrets` folder next to the repo folder** (`APCOMP215/secrets/`, not committed): a GCP service account key that can read objects under `gs://poisson-app/models/`. The same key `cnn-training` uses works.

**Requires a trained model in the bucket.** Run `cnn-training` first.

### Build

```bash
cd Poisson/src/cnn-deploy
docker build -t poisson-cnn-deploy .
```

The image needs no gcsfuse, OpenCV or extra privileges. TensorFlow 2.21.0 and Keras 3.15.1 are pinned in `uv.lock` to the same versions as `cnn-training`, so the saved `.keras` files load. **If you upgrade TensorFlow or Keras in one container, upgrade it in the other.**

### Predict one image

```bash
docker run --rm \
  -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/data-service-account.json \
  -v "$(cd ../../../secrets && pwd)/data-service-account.json:/secrets/data-service-account.json:ro" \
  -v /path/to/fish.jpg:/images/fish.jpg:ro \
  poisson-cnn-deploy python cnn_deploy.py predict /images/fish.jpg
```

Add `--top-k 5` to list more candidates.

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
| `POST /predict` | form data, field `file`: the image. Optional query parameter `top_k` (default 3). | The prediction above. `400` if the file is empty or isn't a readable image. |

Interactive API docs are at http://localhost:8001/docs while the server runs.

The port is 8001 because ChromaDB uses 8000 in the root `docker-compose.yml`.

### Choosing a model

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_EXPERIMENT` | `latest` | An experiment folder name, e.g. `experiment_1792445549`, or `latest` for the newest one that has `MODEL_NAME` |
| `MODEL_NAME` | `MobileNetV2_finetuning` | `MobileNetV2_finetuning`, or `MobileNetV2_head_only` for a head-only run |
| `GCS_BUCKET` | `poisson-app` | Bucket the model is read from |
| `MODEL_OUTPUT_PREFIX` | `models` | Bucket folder `cnn-training` uploads experiments to |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-model` | Local download cache |
| `PORT` | `8001` | Server port (also `--port`) |

For example, to serve the head-only model of a specific run:

```bash
docker run --rm -p 8001:8001 \
  -e MODEL_EXPERIMENT=experiment_1792445549 \
  -e MODEL_NAME=MobileNetV2_head_only \
  ... poisson-cnn-deploy
```

**Pin `MODEL_EXPERIMENT` for anything users see.** With `latest`, a new training run, including a 1-epoch smoke test, changes the served model the next time the container starts.

## 2. Notes and Limitations

- **The prediction is only as good as the training run.** A 1-epoch test run reached about 60% validation accuracy and called a clear mahi-mahi photo `non_fish` at 99%. Check `MobileNetV2_<phase>_model_metrics.json` and the W&B per-class accuracy before serving a model.
- **Training images are crops of a single fish;** user photos usually show a person holding a fish. Padding a tall phone photo to 224x224 leaves the fish small, which hurts accuracy. Cropping to the fish before predicting would help.
- **EXIF orientation is ignored**, as in training. A phone photo stored sideways is classified sideways.
- **The class list comes from the training datasets** (Kaggle market fish and Fishnet longline species). It doesn't include common recreational species such as largemouth bass.
- `api-service` doesn't call this server yet; its `/predict` still returns a placeholder.

## 3. Running With Docker Compose

The root [`docker-compose.yml`](../../docker-compose.yml) runs this server as the `cnn-deploy` service, alongside the API and frontend. `api-service` reaches it at `http://cnn-deploy:8001`. From the repo root:

```bash
docker compose up --build
```

The compose service reads the same key, `../secrets/data-service-account.json`. To pin a model, uncomment `MODEL_EXPERIMENT` (and optionally `MODEL_NAME`) in its `environment` section.
