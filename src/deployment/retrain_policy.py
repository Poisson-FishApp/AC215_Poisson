"""When new data should retrain the fish detector: the Retrain workflow's weekly check.

The detector's training photos (iNaturalist, in the bucket) aren't versioned with DVC, so no commit says they
changed. This compares how many there are now with how many trained the production version (the data.json the
pipeline publishes next to its weights), and retrains when they've grown by the policy's share and the
production run is old enough (model_thresholds.json, fish-detector.retrain; docs/ml-pipeline.md).

    python3 retrain_policy.py      (in the deployment container) prints the decision and writes
                                   .local/retrain-decision.json: {"retrain": bool, "reason": str, ...}
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
THRESHOLDS = HERE / "model_thresholds.json"
DECISION = HERE / ".local" / "retrain-decision.json"
DAY = 86400


def load_policy(path=THRESHOLDS):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["fish-detector"]["retrain"]


def decide(trained, photos_now, now, policy):
    """trained: the production run's data.json (or None). -> (retrain, reason)."""
    if not trained or not trained.get("inat_photos") or not trained.get("trained_at"):
        return False, (
            "the production version has no data.json (trained before the pipeline recorded its data), "
            "so there's nothing to compare with: retrain by hand once (Run workflow)"
        )
    growth = (photos_now - trained["inat_photos"]) / trained["inat_photos"]
    days = (now - trained["trained_at"]) / DAY
    share, wait = policy["min_new_data"], policy["min_days_between"]
    before = trained["inat_photos"]
    facts = f"{photos_now} photos now vs {before} at training ({growth:+.0%}), {days:.0f} days ago"
    if growth < share:
        return False, f"{facts}: under the {share:.0%} that warrants a retrain"
    if days < wait:
        return False, f"{facts}: the production run is under {wait} days old"
    return True, f"{facts}: at least {share:.0%} more data and {wait}+ days"


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def production_data():
    """The production detector's data.json, or None."""
    production = run(str(HERE / "scripts" / "models.sh"), "production", "fish-detector").split()
    folder = production[1].rstrip("/")
    try:
        return json.loads(run("gcloud", "storage", "cat", f"{folder}/data.json"))
    except subprocess.CalledProcessError:
        return None


def count_photos(uri):
    listing = run("gcloud", "storage", "ls", f"{uri.rstrip('/')}/**")
    return sum(1 for line in listing.splitlines() if line.lower().endswith(".jpg"))


def main():
    policy = load_policy()
    trained = production_data()
    photos_now = count_photos(trained["inat_images"]) if trained and trained.get("inat_images") else 0
    retrain, reason = decide(trained, photos_now, time.time(), policy)
    DECISION.parent.mkdir(exist_ok=True)
    DECISION.write_text(json.dumps({"retrain": retrain, "reason": reason, "photos_now": photos_now}))
    print(f"fish-detector: {'retrain' if retrain else 'no retrain'}: {reason}")
    return 0


if __name__ == "__main__":
    os.chdir(HERE)
    sys.exit(main())
