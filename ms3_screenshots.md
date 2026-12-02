# Milestone 3 — Screenshots

## Vertex AI Pipeline

![Vertex AI pipeline run](screenshots/vertexai_pipeline_crop.png)

The fish-detector training pipeline on Vertex AI Pipelines, all four steps succeeded, the node details panel shows the evaluation step's scalar metrics. On this run the two preprocessing steps were Vertex cache hits (arrow icons) because their inputs were unchanged, so only training and evaluation re-ran.

## Experiment Tracking (Weights & Biases)

![W&B run list](screenshots/wandb_runs.png)

The W&B project tracks every detector training run. `run_1794008496` / `run_1794104166` are the v1 and v2 detector trainings (v2 is the model deployed), these predate the pipeline and ran on a GPU Compute Engine VM, so their metrics were backfilled into W&B from the saved training logs. `fish_1794506388` was logged live by the Vertex pipeline's train step, which is how all training runs are tracked going forward.

![W&B training curves](screenshots/wandb_metrics.png)

Per-epoch validation metrics for `run_1794104166`, the deployed v2 detector (35 epochs, YOLO11n on FishNet + iNaturalist pseudo-labeled with YOLO-World): precision, recall, mAP50, and mAP50-95, converging to ≈0.90 precision / 0.85 recall / 0.91 mAP50 on the held-out validation split.

## Deployed Service API

![Frontend in action](screenshots/MS3_API1.png)![](screenshots/MS3_API2.png)![](screenshots/MS3_API3.png)

The above screenshots show the workflow of the user experience from image upload to identification and chatting in the browser.

![Chat curl example](screenshots/API_chat_example.png)

API curl functionality for the deployed RAG with an example chat.
