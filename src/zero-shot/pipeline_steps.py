"""Helpers for the zero-shot Vertex AI pipeline's steps (vertex_pipeline.py), loaded from the checked-out
commit inside each step. Nothing here imports torch, so the tests run anywhere:
    python -m unittest discover -s tests
"""

import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
DEPLOYMENT = os.path.join(REPO_ROOT, "src", "deployment")  # model_gate.py and model_thresholds.json
# The keys of evaluate.py's summary.json that release.py copies into release.json's "scores"
SCORE_KEYS = ("data_dir", "source", "images", "accuracy", "top_3_accuracy", "macro_accuracy", "thresholds", "located")


def release_scores(summary):
    """release.json's "scores" from evaluate.py's summary.json, as release.py's scores() writes them."""
    return {key: summary[key] for key in SCORE_KEYS if key in summary}


def gate(summary):
    """-> (passed, metrics, report): the deployment gate's thresholds (src/deployment/model_thresholds.json,
    at this commit) applied to an evaluation's summary.json. No comparison with production here: promotion
    (scripts/models.sh promote) does that."""
    sys.path.insert(0, DEPLOYMENT)
    import model_gate

    metrics = model_gate.extract("zero-shot", {"scores": release_scores(summary)})
    checks = model_gate.check("zero-shot", metrics, None, model_gate.load_thresholds())
    return all(c.passed for c in checks), metrics, model_gate.report(checks)


def dispatch_request(repo, token, event_type, payload):
    """The GitHub API request that starts the workflows listening for `event_type` (repository_dispatch)."""
    return urllib.request.Request(
        f"https://api.github.com/repos/{repo}/dispatches",
        data=json.dumps({"event_type": event_type, "client_payload": payload}).encode(),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="POST",
    )


def notify(repo, token, event_type, payload):
    """Start the GitHub workflows for `event_type` (promote-model.yml, classes-refresh.yml)."""
    with urllib.request.urlopen(dispatch_request(repo, token, event_type, payload), timeout=30) as response:
        if response.status != 204:
            raise RuntimeError(f"GitHub answered {response.status} to repository_dispatch {event_type}")
    print(f"Notified {repo}: {event_type} {json.dumps(payload)}")


def read_secret(name, project=None):
    """The latest version of a Secret Manager secret, as the step's service account."""
    import base64

    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, default_project = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    project = project or os.environ.get("CLOUD_ML_PROJECT_ID") or default_project
    url = f"https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{name}/versions/latest:access"
    response = AuthorizedSession(credentials).get(url, timeout=30)
    response.raise_for_status()
    return base64.b64decode(response.json()["payload"]["data"]).decode().strip()


def split_uri(uri):
    bucket, _, prefix = uri.removeprefix("gs://").partition("/")
    return bucket, prefix.rstrip("/")


def download_prefix(uri, dest, workers=32):
    """Every object under gs://bucket/prefix into dest, keeping relative paths. -> file count."""
    from google.cloud import storage
    from google.cloud.storage import transfer_manager

    bucket_name, prefix = split_uri(uri)
    bucket = storage.Client().bucket(bucket_name)
    names = [b.name for b in bucket.list_blobs(prefix=f"{prefix}/") if not b.name.endswith("/")]
    relative = [os.path.relpath(name, prefix) for name in names]
    for rel in relative:
        os.makedirs(os.path.dirname(os.path.join(dest, rel)) or dest, exist_ok=True)
    results = transfer_manager.download_many_to_path(
        bucket, relative, destination_directory=dest, blob_name_prefix=f"{prefix}/", max_workers=workers
    )
    failed = [rel for rel, result in zip(relative, results) if isinstance(result, Exception)]
    if failed:
        raise RuntimeError(f"{len(failed)} of {len(relative)} downloads from {uri} failed, e.g. {failed[:3]}")
    return len(relative)


def upload_files(paths, uri):
    """Upload local files to gs://bucket/prefix/<file name>."""
    from google.cloud import storage

    bucket_name, prefix = split_uri(uri)
    bucket = storage.Client().bucket(bucket_name)
    for path in paths:
        bucket.blob(f"{prefix}/{os.path.basename(path)}").upload_from_filename(path)
