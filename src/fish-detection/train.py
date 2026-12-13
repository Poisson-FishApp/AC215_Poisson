#!/usr/bin/env python
"""
Fine-tune a nano YOLO to find fish (single class), export it to ONNX for
cnn-deploy, and optionally upload the weights to GCS.

  python train.py --data data/yolo/fish.yaml --epochs 50
  python train.py --data data/yolo/fish.yaml --epochs 50 --upload

--upload pushes best.pt, best.onnx and metrics.json to
gs://<GCS_BUCKET>/models/fish-detector/run_<timestamp>/ and prints the
DETECTOR_MODEL value to set in cnn-deploy. Nothing reads these weights until
that env var is set, so uploading is safe.
"""

import argparse
import glob
import json
import os
import time

PROJECT_ID = os.environ.get("GCP_PROJECT", "ac215-poisson")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
GCS_PREFIX = "models/fish-detector"

# Same W&B team, project and key file as cnn-training
WANDB_ENTITY = os.environ.get("WANDB_ENTITY", "amanjon-poisson")
WANDB_PROJECT = os.environ.get("WANDB_PROJECT", "ac215-poisson")
WANDB_SECRETS = os.environ.get("WANDB_SECRETS", "../../../secrets/wandb.txt")


def setup_wandb(run_name, config):
    """Start a W&B run when a key is available (WANDB_API_KEY, secrets/wandb.txt, or
    WANDB_MODE=offline); otherwise train without tracking. Ultralytics' own W&B callback
    then logs the per-epoch losses and mAP into this run."""
    import wandb
    from ultralytics import settings

    key = os.environ.get("WANDB_API_KEY")
    if not key and os.path.exists(WANDB_SECRETS):
        with open(WANDB_SECRETS) as f:
            key = f.read().strip()
    if not key and os.environ.get("WANDB_MODE") != "offline":
        print("No W&B key (WANDB_API_KEY or secrets/wandb.txt): not logging this run")
        settings.update({"wandb": False})
        return None
    if key:
        wandb.login(key=key)
    settings.update({"wandb": True})
    return wandb.init(
        entity=WANDB_ENTITY,
        project=WANDB_PROJECT,
        name=run_name,
        config=config,
        job_type="detector-training",
        tags=["fish-detector"],
    )


def main(args):
    from ultralytics import YOLO

    # Absolute path: ultralytics otherwise nests this under its global runs_dir
    runs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs")
    last = sorted(glob.glob(os.path.join(runs, "*", "weights", "last.pt")), key=os.path.getmtime)
    resuming = args.resume and last
    name = os.path.basename(os.path.dirname(os.path.dirname(last[-1]))) if resuming else f"fish_{int(time.time())}"
    wandb_run = setup_wandb(name, vars(args))

    if resuming:
        # Continue an interrupted run (e.g. spot VM preemption) with its saved args
        model = YOLO(last[-1])
        model.train(resume=True)
    else:
        model = YOLO(args.model)
        model.train(
            data=args.data,
            epochs=args.epochs,
            imgsz=args.imgsz,
            batch=args.batch,
            fraction=args.fraction,
            device=args.device or None,
            project=runs,
            name=name,
            single_cls=True,
        )
    best = model.trainer.best  # runs/<name>/weights/best.pt

    metrics = YOLO(best).val(data=args.data, imgsz=args.imgsz)
    summary = {
        "mAP50": float(metrics.box.map50),
        "mAP50_95": float(metrics.box.map),
        "precision": float(metrics.box.mp),
        "recall": float(metrics.box.mr),
        "model": args.model,
        "epochs": args.epochs,
        "imgsz": args.imgsz,
        "fraction": args.fraction,
    }
    print(json.dumps(summary, indent=2))

    # Fixed 640x640 input; cnn-deploy letterboxes to match
    onnx = YOLO(best).export(format="onnx", imgsz=args.imgsz, dynamic=False)

    metrics_path = os.path.join(os.path.dirname(best), "metrics.json")
    with open(metrics_path, "w") as f:
        json.dump(summary, f, indent=2)

    if args.upload:
        from google.cloud import storage

        run = f"{GCS_PREFIX}/run_{int(time.time())}"
        bucket = storage.Client(project=PROJECT_ID).bucket(BUCKET)
        for path in [best, onnx, metrics_path]:
            blob = f"{run}/{os.path.basename(path)}"
            bucket.blob(blob).upload_from_filename(path)
            print(f"Uploaded gs://{BUCKET}/{blob}")
        print(
            "\nTo version it in the Vertex AI Model Registry (src/deployment, in its container):\n"
            f"  ./scripts/models.sh register fish-detector gs://{BUCKET}/{run}/ [--promote]\n"
            f"To try it without registering: DETECTOR_MODEL={run}/best.onnx"
        )
        summary["gcs_model"] = f"gs://{BUCKET}/{run}/best.onnx"

    if wandb_run is not None:
        import wandb

        # Ultralytics' callback finishes the run when training ends; reopen it to
        # record the standalone val metrics (and the GCS path, when uploaded)
        with wandb.init(entity=WANDB_ENTITY, project=WANDB_PROJECT, id=wandb_run.id, resume="allow") as r:
            r.summary.update(summary)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/yolo/fish.yaml")
    p.add_argument("--model", default="yolo11n.pt", help="pretrained checkpoint to start from")
    p.add_argument("--epochs", type=int, default=50)
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--fraction", type=float, default=1.0, help="share of train data to use (smoke tests)")
    p.add_argument("--device", default="", help="e.g. 0 (CUDA), mps, cpu; default: auto")
    p.add_argument("--resume", action="store_true", help="continue the newest interrupted run if one exists")
    p.add_argument("--upload", action="store_true", help="push weights + metrics to GCS")
    main(p.parse_args())
