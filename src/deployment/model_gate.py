"""The deployment gate: a model version becomes production only if the scores published with it meet the
thresholds in model_thresholds.json, and, when there is a production version, aren't worse than its
scores by more than each metric allows. docs/model-validation.md explains the metrics and thresholds.

    python model_gate.py MODEL CANDIDATE_SCORES [--production PRODUCTION_SCORES]

MODEL is fish-detector or zero-shot. The scores files are what each pipeline publishes next to the model
(model_thresholds.json's scores_file): metrics.json from fish-detection's train.py, release.json from
zero-shot's release.py. scripts/models.sh runs this before it moves the "production" alias.
Exit status: 0 passes, 1 fails, 2 bad input (unknown model, unreadable scores).
"""

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

THRESHOLDS = Path(__file__).with_name("model_thresholds.json")


class ScoresError(ValueError):
    """The scores file doesn't hold what the gate reads."""


@dataclass
class Check:
    metric: str
    rule: str
    value: object
    passed: bool


def load_thresholds(path=THRESHOLDS):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def extract(model, scores):
    """The gate's metrics from a published scores file (parsed JSON)."""
    if model == "zero-shot":
        summary = scores.get("scores")
        if not summary:
            raise ScoresError(
                "release.json has no scores: evaluate.py wasn't run for these classes and this model"
            )
        located = next((row for row in summary.get("located") or [] if row.get("tier") == "all"), None)
        if located is None:
            raise ScoresError("release.json's scores have no located results (evaluate.py --locations)")
        return {
            "located_accuracy": located.get("state prior accuracy"),
            "located_right_when_answered": located.get("state prior right"),
            "located_answered": located.get("state prior answered"),
            "top_3_accuracy": summary.get("top_3_accuracy"),
            "test_images": summary.get("images"),
            "test_source": summary.get("source"),
        }
    if model == "fish-detector":
        return {key: scores.get(key) for key in ("mAP50", "mAP50_95", "precision", "recall", "fraction")}
    raise ScoresError(f"unknown model {model!r}")


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isnan(value)


def check(model, candidate, production=None, thresholds=None):
    """-> one Check per rule. A metric that's missing or not a number fails its rules; a production metric
    that's missing skips only the comparison with production."""
    rules = (thresholds or load_thresholds())[model]["metrics"]
    checks = []
    for metric, rule in rules.items():
        value = candidate.get(metric)
        if "equals" in rule:
            checks.append(Check(metric, f"= {rule['equals']}", value, value == rule["equals"]))
        if "min" in rule:
            checks.append(
                Check(metric, f">= {rule['min']}", value, is_number(value) and value >= rule["min"])
            )
        if "max_drop" in rule and production is not None and is_number(production.get(metric)):
            floor = production[metric] - rule["max_drop"]
            checks.append(
                Check(
                    metric,
                    f">= production {production[metric]:.4f} - {rule['max_drop']}",
                    value,
                    is_number(value) and value >= floor,
                )
            )
    return checks


def report(checks):
    width = max(len(c.metric) for c in checks)
    lines = []
    for c in checks:
        value = f"{c.value:.4f}" if is_number(c.value) else str(c.value)
        lines.append(f"  {'pass' if c.passed else 'FAIL'}  {c.metric:<{width}}  {value:>10}  {c.rule}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("model")
    parser.add_argument("candidate", help="the candidate version's scores file")
    parser.add_argument("--production", help="the production version's scores file, to compare with")
    parser.add_argument("--thresholds", default=THRESHOLDS, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        thresholds = load_thresholds(args.thresholds)
        if args.model not in thresholds:
            raise ScoresError(f"unknown model {args.model!r}: {', '.join(thresholds)}")
        with open(args.candidate, encoding="utf-8") as f:
            candidate = extract(args.model, json.load(f))
    except (OSError, json.JSONDecodeError, ScoresError) as error:
        print(f"gate: {error}", file=sys.stderr)
        return 2
    production = None
    if args.production:
        try:
            with open(args.production, encoding="utf-8") as f:
                production = extract(args.model, json.load(f))
        except (OSError, json.JSONDecodeError, ScoresError) as error:
            # The candidate still has to meet the thresholds; there's just nothing to compare it with
            print(f"gate: not comparing with production ({error})", file=sys.stderr)
    checks = check(args.model, candidate, production, thresholds)
    passed = all(c.passed for c in checks)
    compared = "the thresholds and the production version" if production else "the thresholds"
    print(f"{args.model}: {'passes' if passed else 'FAILS'} {compared}\n{report(checks)}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
