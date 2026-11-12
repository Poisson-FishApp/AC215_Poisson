# Milestone 3 — Screenshots

## Vertex AI Pipeline

![Vertex AI pipeline run](screenshots/vertexai_pipeline_crop.png)

*The fish-detector training pipeline on Vertex AI Pipelines, all four steps succeeded: `prepare-fishnet` (FishNet frames + labels from S3 into a YOLO dataset), `pseudo-label-inat` (YOLO-World bounding boxes for iNaturalist angler photos), `train-detector`, and `evaluate-detector`. Artifacts (datasets, model, metrics) are shown flowing between steps; the node details panel shows the evaluation step's scalar metrics. On this run the two preprocessing steps were Vertex cache hits (arrow icons) because their inputs were unchanged, so only training and evaluation re-ran.*

## Experiment Tracking (Weights & Biases)

![W&B run list](screenshots/wandb_runs.png)

*The `ac215-poisson` W&B project tracks every detector training run: `fish_1794506388` was logged live from the Vertex pipeline's train step, and `run_1794008496` / `run_1794104166` are the v1 and v2 detector trainings (v2 is the model deployed in `detector-service`), backfilled from their training logs.*

![W&B training curves](screenshots/wandb_metrics.png)

*Per-epoch validation metrics for `run_1794104166`, the deployed v2 detector (35 epochs, YOLOv8 on FishNet + pseudo-labeled iNaturalist): precision, recall, mAP50, and mAP50-95, converging to ≈0.90 precision / 0.85 recall / 0.91 mAP50 on the held-out validation split.*
