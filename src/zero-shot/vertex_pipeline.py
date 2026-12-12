#!/usr/bin/env python
"""Vertex AI pipeline for the zero-shot fish identifier: rebuild, evaluate and publish a release.

  checkout ──▶ build_classes ──▶ evaluate_release ──┬─▶ publish_release   (publish, passed, classes unchanged)
  (the repo at    (dvc pull, then     (BioCLIP 2 on the   │   upload the release, then start the Promote
   a commit)       gbif_pools.py:      test bundle, and    │   workflow (gate vs production, deploy)
                   classes.csv)        the gate's          └─▶ propose_classes   (publish, passed, classes changed)
                                       thresholds)             upload the new classes.csv, then start the
                                                               Classes refresh workflow (a pull request)

Every step runs the code of one commit (`--commit`, default: this checkout's HEAD), cloned by `checkout`, so
a run is exactly reproducible from its commit, its DVC data versions and the test bundle. The image
(Dockerfile.pipeline) holds only the dependencies, on CPU.

  uv run --no-project --with kfp==2.18.3 --with google-cloud-aiplatform python vertex_pipeline.py --compile
  ... python vertex_pipeline.py --submit                      # evaluate only: nothing is published
  ... python vertex_pipeline.py --submit --publish            # publish if it passes the thresholds

The Retrain workflow (.github/workflows/retrain.yml) submits it; docs/ml-pipeline.md has the whole flow.
New classes (changed data) are never published straight away: they go to a pull request, and merging it
runs the pipeline again on the new commit, which then publishes them.
"""

import argparse
import os
import subprocess

from kfp import compiler, dsl
from kfp.dsl import Artifact, Input, Metrics, Output

PROJECT = os.environ.get("GCP_PROJECT", "ac215-poisson")
REGION = os.environ.get("REGION", "us-central1")
BUCKET = os.environ.get("GCS_BUCKET", "poisson-app")
PIPELINE_ROOT = os.environ.get("PIPELINE_ROOT", f"gs://{BUCKET}/vertex-pipelines")
IMAGE = os.environ.get("PIPELINE_IMAGE", f"{REGION}-docker.pkg.dev/{PROJECT}/poisson/zero-shot-pipeline:latest")
REPO = os.environ.get("GITHUB_REPOSITORY", "Poisson-FishApp/Poisson")
# Where the compiled spec goes (PIPELINE_SPEC: elsewhere, e.g. when this folder is mounted read-only)
SPEC = os.environ.get("PIPELINE_SPEC") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "vertex_pipeline.json"
)


@dsl.component(base_image=IMAGE)
def checkout(repo: str, commit: str, token_secret: str, source: Output[Artifact]):
    """Clone `repo` at `commit` (src/zero-shot, src/deployment, src/image-preprocessing and the DVC config;
    tags for release.py) and pass it on as a tarball, so every step runs the same code."""
    import base64
    import os
    import subprocess

    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    if not commit:
        raise ValueError("commit is required: the pipeline runs one commit's code")
    credentials, project = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    project = os.environ.get("CLOUD_ML_PROJECT_ID") or project
    url = f"https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{token_secret}/versions/latest:access"
    response = AuthorizedSession(credentials).get(url, timeout=30)
    response.raise_for_status()
    token = base64.b64decode(response.json()["payload"]["data"]).decode().strip()

    def git(*args, cwd="/tmp/repo"):
        subprocess.run(["git", *args], cwd=cwd, check=True)

    remote = f"https://x-access-token:{token}@github.com/{repo}.git"
    git("clone", "--filter=blob:none", "--no-checkout", remote, "/tmp/repo", cwd="/tmp")
    # src/image-preprocessing: evaluate.py reads its beta_species.csv (the test set's species names)
    git("sparse-checkout", "set", "--cone", ".dvc", "src/zero-shot", "src/deployment", "src/image-preprocessing")
    git("checkout", "--detach", commit)
    git("remote", "set-url", "origin", f"https://github.com/{repo}.git")  # no token left in the tarball
    os.makedirs(os.path.dirname(source.path), exist_ok=True)
    subprocess.run(["tar", "-czf", source.path, "-C", "/tmp", "repo"], check=True)
    source.metadata["commit"] = commit


@dsl.component(base_image=IMAGE)
def build_classes(source: Input[Artifact], classes: Output[Artifact]) -> bool:
    """dvc pull the commit's data versions, then gbif_pools.py: classes.csv. Returns whether it differs
    from the commit's classes.csv (new data: a pull request instead of a release)."""
    import shutil
    import subprocess
    import sys

    subprocess.run(["tar", "-xzf", source.path, "-C", "/tmp"], check=True)
    here = "/tmp/repo/src/zero-shot"
    subprocess.run([sys.executable, "cli.py", "--pull-data", "--pools"], cwd=here, check=True)
    changed = subprocess.run(["git", "diff", "--quiet", "--", "classes.csv"], cwd=here).returncode != 0
    shutil.copy(f"{here}/classes.csv", classes.path)
    classes.metadata["changed"] = changed
    print("classes.csv differs from the commit's" if changed else "classes.csv is the commit's")
    return changed


@dsl.component(base_image=IMAGE)
def evaluate_release(
    source: Input[Artifact],
    classes: Input[Artifact],
    test_bundle: str,
    results: Output[Artifact],
    metrics: Output[Metrics],
) -> str:
    """evaluate.py on the test bundle with these classes (cli.py --evaluate: all classes, real locations),
    then the deployment gate's thresholds. Returns "pass" or "fail"."""
    import json
    import shutil
    import subprocess
    import sys

    subprocess.run(["tar", "-xzf", source.path, "-C", "/tmp"], check=True)
    here = "/tmp/repo/src/zero-shot"
    sys.path.insert(0, here)
    import pipeline_steps

    shutil.copy(classes.path, f"{here}/classes.csv")
    n = pipeline_steps.download_prefix(test_bundle, f"{here}/data/combined_latest_test")
    print(f"Test bundle: {n} files from {test_bundle}")
    subprocess.run([sys.executable, "cli.py", "--fetch-model", "--evaluate"], cwd=here, check=True)

    out = f"{here}/results/combined_latest_test_inaturalist_all_classes"
    with open(f"{out}/summary.json") as f:
        summary = json.load(f)
    passed, gate_metrics, report = pipeline_steps.gate(summary)
    for name, value in gate_metrics.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            metrics.log_metric(name, value)
    metrics.log_metric("meets_thresholds", int(passed))
    print(("Meets" if passed else "Below") + " the deployment thresholds:\n" + report)
    shutil.copytree(out, results.path)
    return "pass" if passed else "fail"


@dsl.component(base_image=IMAGE)
def publish_release(
    source: Input[Artifact], results: Input[Artifact], repo: str, token_secret: str, notify: bool
) -> str:
    """release.py --publish with the evaluation's scores, then start the Promote workflow (model-published),
    which registers the release, runs the gate against production, promotes and deploys."""
    import shutil
    import subprocess
    import sys

    subprocess.run(["tar", "-xzf", source.path, "-C", "/tmp"], check=True)
    here = "/tmp/repo/src/zero-shot"
    sys.path.insert(0, here)
    import pipeline_steps

    shutil.copytree(results.path, f"{here}/results/combined_latest_test_inaturalist_all_classes")
    subprocess.run([sys.executable, "cli.py", "--fetch-model", "--pull-data"], cwd=here, check=True)
    run = subprocess.run(
        [sys.executable, "-c", "import release; print(release.publish())"],
        cwd=here,
        capture_output=True,
        text=True,
    )
    print(run.stdout + run.stderr)  # release.py's log, for the step's logs in Vertex
    run.check_returncode()
    folder = run.stdout.strip().splitlines()[-1]  # publish() returns the release's folder, printed last
    print(f"Published {folder}")
    if notify:
        token = pipeline_steps.read_secret(token_secret)
        pipeline_steps.notify(repo, token, "model-published", {"model": "zero-shot", "folder": folder})
    return folder


@dsl.component(base_image=IMAGE)
def propose_classes(
    source: Input[Artifact],
    classes: Input[Artifact],
    results: Input[Artifact],
    candidates: str,
    repo: str,
    token_secret: str,
    notify: bool,
) -> str:
    """New classes from new data: upload classes.csv and its scores to <candidates>/<commit>_<time>/, then
    start the Classes refresh workflow (classes-changed), which opens a pull request with them."""
    import os
    import shutil
    import subprocess
    import sys
    import time

    subprocess.run(["tar", "-xzf", source.path, "-C", "/tmp"], check=True)
    here = "/tmp/repo/src/zero-shot"
    sys.path.insert(0, here)
    import pipeline_steps

    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=here, check=True, capture_output=True, text=True)
    folder = f"{candidates.rstrip('/')}/{commit.stdout.strip()[:12]}_{int(time.time())}"
    shutil.copy(classes.path, "/tmp/classes.csv")
    pipeline_steps.upload_files(["/tmp/classes.csv", os.path.join(results.path, "summary.json")], folder)
    print(f"Proposed {folder}/classes.csv")
    if notify:
        token = pipeline_steps.read_secret(token_secret)
        pipeline_steps.notify(repo, token, "classes-changed", {"folder": f"{folder}/", "commit": commit.stdout.strip()})
    return folder


@dsl.pipeline(
    name="zero-shot-release",
    description="Checkout -> classes from the versioned data -> evaluate -> publish if it meets the thresholds",
)
def zero_shot_pipeline(
    commit: str,
    publish: bool = False,
    notify: bool = True,
    repo: str = REPO,
    token_secret: str = "rag-refresh-github-token",
    test_bundle: str = f"gs://{BUCKET}/eval/combined_latest_test",
    candidates: str = f"gs://{BUCKET}/models/zero-shot/candidates",
):
    src = checkout(repo=repo, commit=commit, token_secret=token_secret)
    src.set_cpu_limit("2").set_memory_limit("4G")

    built = build_classes(source=src.outputs["source"])
    built.set_cpu_limit("4").set_memory_limit("16G")

    evaluated = evaluate_release(
        source=src.outputs["source"], classes=built.outputs["classes"], test_bundle=test_bundle
    )
    evaluated.set_cpu_limit("8").set_memory_limit("32G")

    # Only a run that meets the thresholds publishes anything; publishing (and notifying) is never cached
    with dsl.If(publish == True, name="publish-requested"):  # noqa: E712 (a pipeline condition, not Python)
        with dsl.If(evaluated.outputs["Output"] == "pass", name="meets-thresholds"):
            with dsl.If(built.outputs["Output"] == False, name="classes-unchanged"):  # noqa: E712
                published = publish_release(
                    source=src.outputs["source"],
                    results=evaluated.outputs["results"],
                    repo=repo,
                    token_secret=token_secret,
                    notify=notify,
                )
                published.set_cpu_limit("4").set_memory_limit("16G").set_caching_options(False)
            with dsl.If(built.outputs["Output"] == True, name="classes-changed"):  # noqa: E712
                proposed = propose_classes(
                    source=src.outputs["source"],
                    classes=built.outputs["classes"],
                    results=evaluated.outputs["results"],
                    candidates=candidates,
                    repo=repo,
                    token_secret=token_secret,
                    notify=notify,
                )
                proposed.set_caching_options(False)


def main(args):
    compiler.Compiler().compile(zero_shot_pipeline, SPEC)
    print(f"Compiled {SPEC} (image {IMAGE})")
    if not args.submit:
        return
    commit = (
        args.commit
        or subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    )

    from google.cloud import aiplatform

    aiplatform.init(project=PROJECT, location=REGION)
    job = aiplatform.PipelineJob(
        display_name="zero-shot-release",
        template_path=SPEC,
        pipeline_root=PIPELINE_ROOT,
        parameter_values={"commit": commit, "publish": args.publish, "notify": not args.no_notify},
        enable_caching=not args.no_cache,
    )
    job.submit(service_account=os.environ.get("PIPELINE_SERVICE_ACCOUNT") or None)
    print(
        f"\nSubmitted zero-shot-release for {commit[:12]} (publish={args.publish}). Watch it at:\n{job._dashboard_uri()}"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--compile", action="store_true", help="only write vertex_pipeline.json")
    p.add_argument("--submit", action="store_true", help="compile, then run on Vertex AI")
    p.add_argument("--commit", help="the commit to run (default: this checkout's HEAD; it must be pushed)")
    p.add_argument("--publish", action="store_true", help="publish if it passes (default: evaluate only)")
    p.add_argument("--no-notify", action="store_true", help="don't start the GitHub workflows after publishing")
    p.add_argument("--no-cache", action="store_true", help="rerun every step even if inputs match")
    main(p.parse_args())
