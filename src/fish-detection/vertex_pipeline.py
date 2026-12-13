#!/usr/bin/env python
"""Vertex AI pipeline for the fish detector: the whole workflow as one managed DAG.

  prepare_fishnet ──▶ pseudo_label_inat ──▶ train_detector ──▶ evaluate_detector ──▶ publish_detector
  (public FishNet     (YOLO-World boxes     (fine-tune nano    (mAP on the mixed     (only with --publish
   zip ▶ YOLO dataset)  for angler photos)    YOLO, W&B-logged)   val split, vs the     and if evaluation
                                                                  thresholds)           passed)

Each step runs the corresponding script from this folder in the pipeline image
(Dockerfile here, built by Cloud Build), passing the growing YOLO dataset between
steps as a Vertex artifact in gs://poisson-app/vertex-pipelines/.

  uv run --group vertex python vertex_pipeline.py --compile          # just write the JSON spec
  uv run --group vertex python vertex_pipeline.py --submit --smoke   # small CPU run (~400 frames, 1 epoch)
  ACCELERATOR=NVIDIA_TESLA_T4 uv run --group vertex python vertex_pipeline.py --submit  # the real thing

Defaults are the real training (every FishNet frame and iNaturalist photo,
35 epochs); --smoke shrinks every knob so the DAG runs end to end on CPU in
under an hour. The train step logs to W&B when the wandb-api-key secret exists
(Secret Manager), matching train.py's tracking everywhere else.

Validation: evaluate_detector checks the trained weights against the minimums
for fish-detector in src/deployment/model_thresholds.json (read when the
pipeline is compiled; docs/model-validation.md). With --publish, a run that
meets them is uploaded to gs://poisson-app/models/fish-detector/run_<ts>/; one
that doesn't is never uploaded. Uploaded weights are still inert: they serve only
once registered and promoted (src/deployment/scripts/models.sh, whose promote
also compares them with the production version).
"""

import argparse
import json
import os

from kfp import compiler, dsl
from kfp.dsl import Dataset, Input, Metrics, Model, Output

PROJECT = os.environ.get("GCP_PROJECT", "ac215-poisson")
REGION = os.environ.get("REGION", "us-central1")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
PIPELINE_ROOT = os.environ.get("PIPELINE_ROOT", f"gs://{BUCKET}/vertex-pipelines")
IMAGE = os.environ.get("PIPELINE_IMAGE", f"{REGION}-docker.pkg.dev/{PROJECT}/poisson/fish-detection-pipeline:latest")
# e.g. NVIDIA_TESLA_T4: compile-time, applies to the pseudo-label and train steps
ACCELERATOR = os.environ.get("ACCELERATOR", "")
# Where the compiled spec goes (PIPELINE_SPEC: elsewhere, e.g. when this folder is mounted read-only)
SPEC = os.environ.get("PIPELINE_SPEC") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "vertex_pipeline.json"
)

INAT_IMAGES = f"gs://{BUCKET}/inaturalist/beta/images/train"
MODELS_URI = f"gs://{BUCKET}/models/fish-detector"
REPO = os.environ.get("GITHUB_REPOSITORY", "Poisson-FishApp/Poisson")  # the publish step notifies it

# The deployment gate's minimums for the detector (the same file models.sh promote checks)
THRESHOLDS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "deployment", "model_thresholds.json")
with open(THRESHOLDS, encoding="utf-8") as f:
    MINIMUMS = {name: rule["min"] for name, rule in json.load(f)["fish-detector"]["metrics"].items() if "min" in rule}


@dsl.component(base_image=IMAGE)
def prepare_fishnet(frame_limit: int, dataset: Output[Dataset]):
    """FishNet frames + boxes (fetched from the public zip) -> single-class YOLO dataset."""
    import subprocess
    import sys

    sys.path.insert(0, "/app")
    from pipeline_utils import fetch_fishnet, upload_dir

    raw, out = "/tmp/fishnet", "/tmp/yolo"
    frames = fetch_fishnet(raw, frame_limit)
    subprocess.run([sys.executable, "/app/prepare_data.py", "--raw", raw, "--out", out], check=True)
    upload_dir(out, dataset.uri)
    dataset.metadata["fishnet_frames"] = frames


@dsl.component(base_image=IMAGE)
def pseudo_label_inat(
    base: Input[Dataset], photos_uri: str, photo_limit: int, conf: float, labeler: str, dataset: Output[Dataset]
):
    """Generate fish boxes for iNaturalist angler photos with YOLO-World and append them."""
    import subprocess
    import sys

    sys.path.insert(0, "/app")
    from pipeline_utils import download_prefix, upload_dir

    yolo, photos = "/tmp/yolo", "/tmp/inat"
    download_prefix(base.uri, yolo)
    found = download_prefix(photos_uri, photos, limit=photo_limit, suffix=".jpg")
    subprocess.run(
        [
            sys.executable,
            "/app/pseudo_label.py",
            "--images",
            photos,
            "--out",
            yolo,
            "--model",
            labeler,
            "--conf",
            str(conf),
        ],
        check=True,
        cwd="/tmp",  # labeler weights download to the cwd
    )
    upload_dir(yolo, dataset.uri)
    dataset.metadata["inat_photos"] = found


@dsl.component(base_image=IMAGE)
def train_detector(
    dataset: Input[Dataset],
    epochs: int,
    batch: int,
    imgsz: int,
    model: Output[Model],
    metrics: Output[Metrics],
):
    """Fine-tune the nano YOLO with train.py (its W&B logging included). Nothing is uploaded here:
    publish_detector does that, and only for weights that passed evaluate_detector."""
    import glob
    import json
    import os
    import shutil
    import subprocess
    import sys

    sys.path.insert(0, "/app")
    from pipeline_utils import download_prefix

    yolo = "/tmp/yolo"
    download_prefix(dataset.uri, yolo)
    with open(f"{yolo}/fish.yaml", "w") as f:
        f.write(f"path: {yolo}\ntrain: images/train\nval: images/val\nnames:\n  0: fish\n")

    env = dict(os.environ)
    try:  # W&B tracking if the key is in Secret Manager; train without it otherwise
        from google.cloud import secretmanager

        name = (
            f"projects/{os.environ.get('CLOUD_ML_PROJECT_ID', 'ac215-poisson')}/secrets/wandb-api-key/versions/latest"
        )
        response = secretmanager.SecretManagerServiceClient().access_secret_version(name=name)
        env["WANDB_API_KEY"] = response.payload.data.decode().strip()
    except Exception as error:
        print(f"No W&B key from Secret Manager ({error}); training untracked")

    cmd = [
        sys.executable,
        "/app/train.py",
        "--data",
        f"{yolo}/fish.yaml",
        "--epochs",
        str(epochs),
        "--batch",
        str(batch),
        "--imgsz",
        str(imgsz),
    ]
    subprocess.run(cmd, check=True, cwd="/app", env=env)

    best = max(glob.glob("/app/runs/*/weights/best.pt"), key=os.path.getmtime)
    os.makedirs(model.path, exist_ok=True)
    for name in ["best.pt", "best.onnx", "metrics.json"]:
        shutil.copy(os.path.join(os.path.dirname(best), name), model.path)
    for key, value in json.load(open(os.path.join(model.path, "metrics.json"))).items():
        if isinstance(value, (int, float)):
            metrics.log_metric(key, value)


@dsl.component(base_image=IMAGE)
def evaluate_detector(dataset: Input[Dataset], model: Input[Model], minimums: dict, metrics: Output[Metrics]) -> str:
    """Standalone evaluation of the trained weights on the mixed val split, checked against the
    deployment gate's minimums. Returns "pass" or "fail" (publish_detector runs only on "pass")."""
    import sys

    sys.path.insert(0, "/app")
    from pipeline_utils import download_prefix
    from ultralytics import YOLO

    yolo = "/tmp/yolo"
    download_prefix(dataset.uri, yolo)
    with open(f"{yolo}/fish.yaml", "w") as f:
        f.write(f"path: {yolo}\ntrain: images/train\nval: images/val\nnames:\n  0: fish\n")

    result = YOLO(f"{model.path}/best.pt").val(data=f"{yolo}/fish.yaml")
    scores = {
        "mAP50": float(result.box.map50),
        "mAP50_95": float(result.box.map),
        "precision": float(result.box.mp),
        "recall": float(result.box.mr),
    }
    for name, value in scores.items():
        metrics.log_metric(name, value)
    failures = [
        f"{name} {scores[name]:.4f} < {minimum}"
        for name, minimum in minimums.items()
        if name in scores and scores[name] < minimum
    ]
    metrics.log_metric("meets_thresholds", 0 if failures else 1)
    print("Meets the deployment thresholds" if not failures else "Below the thresholds: " + "; ".join(failures))
    return "fail" if failures else "pass"


@dsl.component(base_image=IMAGE)
def publish_detector(
    model: Input[Model],
    fishnet: Input[Dataset],
    labeled: Input[Dataset],
    inat_images: str,
    models_uri: str,
    repo: str,
    token_secret: str,
    notify: bool,
) -> str:
    """Upload weights that passed evaluation to <models_uri>/run_<ts>/ (best.pt, best.onnx, metrics.json, and
    data.json: how much data trained them, for the Retrain workflow's new-data check), as train.py --upload
    does. Then start the Promote workflow (model-published): register, gate vs production, promote, deploy."""
    import json
    import os
    import shutil
    import sys
    import time
    import urllib.request

    sys.path.insert(0, "/app")
    from pipeline_utils import upload_dir

    out = "/tmp/publish"
    shutil.copytree(model.path, out)
    data = {
        "fishnet_frames": fishnet.metadata.get("fishnet_frames"),
        "inat_photos": labeled.metadata.get("inat_photos"),
        "inat_images": inat_images,
        "trained_at": int(time.time()),
    }
    with open(os.path.join(out, "data.json"), "w") as f:
        json.dump(data, f, indent=2)
    folder = f"{models_uri.rstrip('/')}/run_{int(time.time())}"
    upload_dir(out, folder)
    print(f"Published {folder}/ ({json.dumps(data)})")

    if notify:
        from google.cloud import secretmanager

        project = os.environ.get("CLOUD_ML_PROJECT_ID", "ac215-poisson")
        name = f"projects/{project}/secrets/{token_secret}/versions/latest"
        token = (
            secretmanager.SecretManagerServiceClient().access_secret_version(name=name).payload.data.decode().strip()
        )
        body = {"event_type": "model-published", "client_payload": {"model": "fish-detector", "folder": f"{folder}/"}}
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/dispatches",
            data=json.dumps(body).encode(),
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 204:
                raise RuntimeError(f"GitHub answered {response.status} to repository_dispatch model-published")
        print(f"Notified {repo}: model-published, so the Promote workflow registers and gates it")
    else:
        print(
            f"Register it (src/deployment, in its container):\n  ./scripts/models.sh register fish-detector {folder}/"
        )
    return folder


@dsl.pipeline(
    name="fish-detector-training",
    description="FishNet prep -> iNaturalist pseudo-labels -> train -> evaluate -> publish if it meets the thresholds",
)
def fish_detector_pipeline(
    fishnet_frames: int = 0,  # 0 = every labeled frame (~86k)
    inat_photos: int = 0,  # 0 = every photo under inat_images
    inat_images: str = INAT_IMAGES,
    label_conf: float = 0.35,
    labeler: str = "yolov8x-worldv2.pt",
    epochs: int = 35,
    batch: int = 16,
    imgsz: int = 640,
    publish: bool = False,
    minimums: dict = MINIMUMS,
    models_uri: str = MODELS_URI,
    notify: bool = True,
    repo: str = REPO,
    token_secret: str = "rag-refresh-github-token",
):
    prep = prepare_fishnet(frame_limit=fishnet_frames)
    prep.set_cpu_limit("8").set_memory_limit("16G")

    labeled = pseudo_label_inat(
        base=prep.outputs["dataset"], photos_uri=inat_images, photo_limit=inat_photos, conf=label_conf, labeler=labeler
    )
    labeled.set_cpu_limit("8").set_memory_limit("16G")

    trained = train_detector(dataset=labeled.outputs["dataset"], epochs=epochs, batch=batch, imgsz=imgsz)
    trained.set_cpu_limit("8").set_memory_limit("32G")

    evaluated = evaluate_detector(dataset=labeled.outputs["dataset"], model=trained.outputs["model"], minimums=minimums)
    evaluated.set_cpu_limit("8").set_memory_limit("16G")

    # Only weights that meet the thresholds ever reach the bucket; publishing (and notifying) is never cached
    with dsl.If(publish == True, name="publish-requested"):  # noqa: E712 (a pipeline condition, not Python)
        with dsl.If(evaluated.outputs["Output"] == "pass", name="meets-thresholds"):
            published = publish_detector(
                model=trained.outputs["model"],
                fishnet=prep.outputs["dataset"],
                labeled=labeled.outputs["dataset"],
                inat_images=inat_images,
                models_uri=models_uri,
                repo=repo,
                token_secret=token_secret,
                notify=notify,
            )
            published.set_caching_options(False)

    if ACCELERATOR:  # GPU for the two model-heavy steps
        for step in (labeled, trained):
            step.set_accelerator_type(ACCELERATOR).set_accelerator_limit(1)


SMOKE = {  # small enough to finish on CPU, big enough to exercise every step
    "fishnet_frames": 400,
    "inat_photos": 150,
    "labeler": "yolov8s-worldv2.pt",
    "epochs": 1,
    "batch": 8,
}


def main(args):
    compiler.Compiler().compile(fish_detector_pipeline, SPEC)
    print(f"Compiled {SPEC}")
    if not args.submit:
        return

    from google.cloud import aiplatform

    aiplatform.init(project=PROJECT, location=REGION)
    params = dict(SMOKE) if args.smoke else {}
    if args.publish:
        params["publish"] = True
    if args.no_notify:
        params["notify"] = False
    job = aiplatform.PipelineJob(
        display_name="fish-detector-training",
        template_path=SPEC,
        pipeline_root=PIPELINE_ROOT,
        parameter_values=params,
        enable_caching=not args.no_cache,
    )
    job.submit(service_account=os.environ.get("PIPELINE_SERVICE_ACCOUNT") or None)
    print(f"\nSubmitted. Watch it at:\n{job._dashboard_uri()}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--compile", action="store_true", help="only write vertex_pipeline.json")
    p.add_argument("--submit", action="store_true", help="compile, then run on Vertex AI")
    p.add_argument("--smoke", action="store_true", help="small CPU run to prove the DAG")
    p.add_argument("--publish", action="store_true", help="upload the weights if they meet the thresholds")
    p.add_argument("--no-notify", action="store_true", help="don't start the Promote workflow after publishing")
    p.add_argument("--no-cache", action="store_true", help="rerun every step even if inputs match")
    main(p.parse_args())
