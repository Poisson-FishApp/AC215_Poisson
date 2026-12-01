#!/usr/bin/env python
"""
Backfill W&B runs for detector trainings that happened before train.py logged to
W&B. Reads each run's metrics.json (and, when a console log was kept, the
per-epoch losses and val mAP out of it) from GCS and recreates the run:

  WANDB_API_KEY=... uv run python wandb_backfill.py           # both known runs
  WANDB_MODE=offline uv run python wandb_backfill.py          # dry run, sync later

Safe to re-run: each W&B run is created fresh (duplicates are easy to delete in
the UI; nothing existing is modified).
"""

import argparse
import json
import os
import re

PROJECT_ID = os.environ.get("GCP_PROJECT", "ac215-poisson")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
WANDB_ENTITY = os.environ.get("WANDB_ENTITY", "amanjon-poisson")
WANDB_PROJECT = os.environ.get("WANDB_PROJECT", "ac215-poisson")
WANDB_SECRETS = os.environ.get("WANDB_SECRETS", "../../../secrets/wandb.txt")

# The trainings that predate W&B logging in train.py
RUNS = [
    {
        "name": "run_1794008496",
        "notes": "Fish detector v1: FishNet only. Strong on deck frames, failed on "
        "handheld angler photos (the reason for the iNaturalist pseudo-labels).",
        "log": None,  # no console log was kept; final metrics only
    },
    {
        "name": "run_1794104166",
        "notes": "Fish detector v2 (deployed): FishNet + iNaturalist pseudo-labels (YOLO-World, conf >= 0.35).",
        "log": "models/fish-detector/logs/gpu_run2_1794104170.log",
    },
]

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Final progress line of a training epoch: "  3/40  11.2G  1.23  0.85  1.01  57  640: 100%|..."
EPOCH = re.compile(r"^\s*(\d+)/(\d+)\s+\S+\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+\d+\s+\d+:\s+100%")
# Per-epoch val summary: "all  6710  10468  0.787  0.667  0.751  0.449"
VAL = re.compile(r"^\s*all\s+\d+\s+\d+\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$")


def parse_log(text):
    """Per-epoch history from an ultralytics console log. The progress bars use
    carriage returns, so split on both; only the 100% line of each epoch counts."""
    history = []  # one dict per epoch, in order
    for raw in re.split(r"[\r\n]+", text):
        line = ANSI.sub("", raw)
        m = EPOCH.match(line)
        if m:
            epoch = int(m.group(1))
            row = {
                "epoch": epoch,
                "train/box_loss": float(m.group(3)),
                "train/cls_loss": float(m.group(4)),
                "train/dfl_loss": float(m.group(5)),
            }
            # Resumed runs repeat earlier epochs; keep the latest occurrence
            history = [r for r in history if r["epoch"] < epoch]
            history.append(row)
            continue
        m = VAL.match(line)
        if m and history and "metrics/mAP50(B)" not in history[-1]:
            history[-1].update(
                {
                    "metrics/precision(B)": float(m.group(1)),
                    "metrics/recall(B)": float(m.group(2)),
                    "metrics/mAP50(B)": float(m.group(3)),
                    "metrics/mAP50-95(B)": float(m.group(4)),
                }
            )
    return history


def main(args):
    import wandb
    from google.cloud import storage

    key = os.environ.get("WANDB_API_KEY")
    if not key and os.path.exists(WANDB_SECRETS):
        with open(WANDB_SECRETS) as f:
            key = f.read().strip()
    if key:
        wandb.login(key=key)
    elif os.environ.get("WANDB_MODE") != "offline":
        raise SystemExit("No W&B key: set WANDB_API_KEY, add secrets/wandb.txt, or use WANDB_MODE=offline")

    bucket = storage.Client(project=PROJECT_ID).bucket(BUCKET)
    for spec in RUNS:
        if args.run and spec["name"] != args.run:
            continue
        gcs_dir = f"models/fish-detector/{spec['name']}"
        metrics = json.loads(bucket.blob(f"{gcs_dir}/metrics.json").download_as_text())
        summary = {k: metrics[k] for k in ("mAP50", "mAP50_95", "precision", "recall")}
        config = {k: metrics[k] for k in ("model", "epochs", "imgsz", "fraction")}
        config["gcs_model"] = f"gs://{BUCKET}/{gcs_dir}/best.onnx"

        run = wandb.init(
            entity=WANDB_ENTITY,
            project=WANDB_PROJECT,
            name=spec["name"],
            config=config,
            notes=spec["notes"],
            job_type="detector-training",
            tags=["fish-detector", "backfill"],
        )
        if spec["log"]:
            if args.log_file:
                with open(args.log_file, errors="replace") as f:
                    text = f.read()
            else:
                text = bucket.blob(spec["log"]).download_as_bytes().decode("utf-8", errors="replace")
            history = parse_log(text)
            for row in history:
                run.log(row, step=row.pop("epoch"))
            print(f"{spec['name']}: logged {len(history)} epochs")
        else:
            print(f"{spec['name']}: no console log kept; final metrics only")
        run.summary.update(summary)
        run.finish()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--run", help="backfill only this run (e.g. run_1794104166)")
    p.add_argument("--log-file", help="local console log to use instead of the GCS one")
    main(p.parse_args())
