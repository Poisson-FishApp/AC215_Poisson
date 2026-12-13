# Detector Service

Serves the single-class fish detector trained by [`fish-detection`](../fish-detection/README.md) on port 8004, as its own small container (onnxruntime on CPU, no TensorFlow or torch). It powers the app's confirm-crop step and never classifies anything itself.

## What it does

After a photo is uploaded, the frontend calls `/detect` (through `api-service`), draws the boxes on the photo, and asks the angler to confirm the first one (they can drag it, or pick another fish). If they confirm, the frontend crops client-side and sends the crop to the classifier; if not, or if this service is disabled, the full photo is classified. The other boxes are offered afterwards as "identify the next fish too?".

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `{"status": "ok", "enabled": true, "model": ...}` (`model` is `null` when disabled) |
| `POST /detect` | Form field `file`: the image | `{"enabled", "found", "width", "height", "boxes"}`, plus `box` and `confidence` when a fish is found. `400` if the file is empty or not an image. Disabled: `{"enabled": false, "found": false, "width": 0, "height": 0, "boxes": []}` |

`boxes` is every fish found, most confident first, each `{"box": [x1, y1, x2, y2], "confidence"}`; `box` and `confidence` repeat the first one. Boxes overlapping a more confident one by more than `DETECTOR_NMS_IOU` are dropped (non-maximum suppression), and at most `DETECTOR_MAX_BOXES` are returned. Each box is expanded by `DETECTOR_MARGIN`, in pixels of the stored image (EXIF rotation ignored, matching the frontend's `imageOrientation: 'none'` crop). Boxes smaller than 8 px count as no fish.

## Running it

It starts with the app (`docker compose up --build`). To turn the feature off for a session:

```bash
DETECTOR_ENABLED=false docker compose up
```

Without Docker, from `src/detector-service`:

```bash
uv sync
GOOGLE_APPLICATION_CREDENTIALS=../../../secrets/data-service-account.json uv run python detector_service.py detect path/to/fish.jpg
```

`serve` instead of `detect path/to/fish.jpg` runs the server.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DETECTOR_ENABLED` | `true` | `false` (or `0`, `no`) loads nothing and `/detect` answers `enabled: false`, so the app skips the crop step |
| `DETECTOR_MODEL` | `models/fish-detector/run_1794104166/best.onnx` | A blob in `GCS_BUCKET`, or a local path |
| `DETECTOR_CONF` | `0.30` | Below this, report no fish (the app then skips the crop step) |
| `DETECTOR_MARGIN` | `0.15` | Box expansion on each side, as a fraction of the box (FishNet boxes are loose) |
| `DETECTOR_MAX_BOXES` | `5` | At most this many fish per photo |
| `DETECTOR_NMS_IOU` | `0.5` | Boxes overlapping a more confident one by more than this (intersection over union) are the same fish |
| `GCS_BUCKET` | `poisson-app` | |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-detector` (the system temp folder outside Docker) | Download cache (the `detector-cache` volume in Compose) |
| `PORT` | `8004` | Server port (also `--port`); Cloud Run sets it to 8080 |

## Tests

```bash
uv run pytest
# or, as CI does:
docker build --target test -t poisson-detector-service:test . && docker run --rm poisson-detector-service:test
```

The ONNX session is stubbed (`tests/helpers.py`), so no model is downloaded. `tests/unit/` covers the letterbox mapping back to image pixels, clipping, the confidence cutoff, margin expansion, decoding, and loading the model from a file or the bucket; `tests/integration/` covers the HTTP endpoints, the `DETECTOR_ENABLED=false` switch and input validation. More in [docs/testing.md](../../docs/testing.md).

## Deployment

`./deploy.sh detector-service` builds the `Dockerfile` and deploys it to Cloud Run (us-central1) with 1 CPU and 1 GiB, private: only `api-service` calls it, with an ID token. It runs as its own `detector-service` service account, with read-only access to `gs://poisson-app`. See the root README's [Deploying to Cloud Run](../../README.md#deploying-to-cloud-run).
