# Detector service (auto-crop preview)

Serves the single-class fish detector trained by [`fish-detection`](../fish-detection/)
as its own tiny container (onnxruntime on CPU — no TensorFlow or torch), so the
app's confirm-crop step works without starting `cnn-deploy`.

After a photo is uploaded, the frontend calls `/detect` (through the API
service), previews the proposed crop, and asks the angler to confirm. If they
do, the frontend crops client-side and sends the crop to whichever classifier
the app is running; if not — or if this service is disabled — the full photo is
classified. This service never classifies anything itself.

> Measured 2026-11: crops tend to *lower* BioCLIP's accuracy versus the full
> photo, so the crop is never applied silently — the angler always chooses,
> and the full photo is the default path.

## Endpoints

- `GET /health` — `{status, enabled, model}`
- `POST /detect` (form field `file`) —
  `{enabled, found, width, height, box?, confidence?}` where `box` is
  `[x1, y1, x2, y2]`, margin-expanded, in pixels of the stored image (EXIF
  rotation ignored — matching the frontend's `imageOrientation: 'none'` crop).

## Configuration

```sh
DETECTOR_ENABLED=true    # the off switch: false serves {"enabled": false} and loads nothing
DETECTOR_MODEL=models/fish-detector/run_1794104166/best.onnx  # blob in GCS_BUCKET, or a local path
DETECTOR_CONF=0.30       # below this, report no fish (the app then skips the crop step)
DETECTOR_MARGIN=0.15     # box expansion on each side
```

Turn the feature off for a session with:

```sh
DETECTOR_ENABLED=false docker compose up
```

## Run locally

```sh
cd src/detector-service
uv sync
GOOGLE_APPLICATION_CREDENTIALS=../../../secrets/data-service-account.json \
  uv run python detector_service.py detect path/to/fish.jpg
```
