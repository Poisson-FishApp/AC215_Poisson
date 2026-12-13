"""Tests for model_gate.py (stdlib unittest, so the deployment container needs nothing more):
    python -m unittest discover -s tests -v      (scripts/check.sh runs it, and CI runs check.sh)

The scores are the real ones published with each model (release_1794439034, run_1794104166 and the older
run_1794008496), so the tests also pin how the thresholds treat today's models."""

import contextlib
import copy
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import model_gate  # noqa: E402

# release_1794439034/release.json (the fields the gate reads)
ZERO_SHOT = {
    "release": "release_1794439034",
    "scores": {
        "source": "inaturalist",
        "images": 20825,
        "accuracy": 0.6893637454981992,
        "top_3_accuracy": 0.8525810324129652,
        "located": [
            {
                "tier": "all",
                "state prior accuracy": 0.7745367958925515,
                "state prior answered": 0.5753404271151127,
                "state prior right": 0.964692188308329,
            },
            {
                "tier": "elsewhere",
                "state prior accuracy": 0.25,
                "state prior answered": 0.0,
                "state prior right": math.nan,
            },
        ],
    },
}
# run_1794104166/metrics.json (production) and run_1794008496/metrics.json (the run before it)
DETECTOR = {"mAP50": 0.9153, "mAP50_95": 0.6775, "precision": 0.9029, "recall": 0.8465, "fraction": 1.0}
DETECTOR_OLDER = {"mAP50": 0.9098, "mAP50_95": 0.6239, "precision": 0.8952, "recall": 0.8421, "fraction": 1.0}


def zero_shot(**located):
    """ZERO_SHOT with some of its located "all" row replaced."""
    scores = copy.deepcopy(ZERO_SHOT)
    scores["scores"]["located"][0].update(located)
    return scores


def failed(checks):
    return sorted({c.metric for c in checks if not c.passed})


class ExtractTest(unittest.TestCase):
    def test_zero_shot_reads_the_located_all_row(self):
        metrics = model_gate.extract("zero-shot", ZERO_SHOT)
        self.assertAlmostEqual(metrics["located_accuracy"], 0.7745, places=4)
        self.assertAlmostEqual(metrics["located_right_when_answered"], 0.9647, places=4)
        self.assertEqual(metrics["test_images"], 20825)

    def test_zero_shot_without_scores_is_refused(self):
        with self.assertRaises(model_gate.ScoresError):
            model_gate.extract("zero-shot", {"release": "release_1"})

    def test_zero_shot_without_located_results_is_refused(self):
        scores = copy.deepcopy(ZERO_SHOT)
        del scores["scores"]["located"]
        with self.assertRaises(model_gate.ScoresError):
            model_gate.extract("zero-shot", scores)

    def test_unknown_model(self):
        with self.assertRaises(model_gate.ScoresError):
            model_gate.extract("cnn", {})


class ZeroShotGateTest(unittest.TestCase):
    def gate(self, candidate, production=None):
        return model_gate.check(
            "zero-shot",
            model_gate.extract("zero-shot", candidate),
            model_gate.extract("zero-shot", production) if production else None,
        )

    def test_production_release_passes(self):
        self.assertEqual(failed(self.gate(ZERO_SHOT)), [])

    def test_same_scores_as_production_pass(self):
        self.assertEqual(failed(self.gate(ZERO_SHOT, ZERO_SHOT)), [])

    def test_below_a_minimum_fails(self):
        self.assertEqual(
            failed(self.gate(zero_shot(**{"state prior right": 0.94}))), ["located_right_when_answered"]
        )

    def test_worse_than_production_fails_even_above_the_minimum(self):
        candidate = zero_shot(**{"state prior accuracy": 0.76})  # >= 0.75, but 1.45 points under production
        self.assertEqual(failed(self.gate(candidate)), [])
        self.assertEqual(failed(self.gate(candidate, ZERO_SHOT)), ["located_accuracy"])

    def test_small_drop_within_allowance_passes(self):
        self.assertEqual(failed(self.gate(zero_shot(**{"state prior accuracy": 0.7700}), ZERO_SHOT)), [])

    def test_a_sample_or_other_test_set_fails(self):
        scores = copy.deepcopy(ZERO_SHOT)
        scores["scores"].update(images=500, source="fishnet")
        self.assertEqual(failed(self.gate(scores)), ["test_images", "test_source"])

    def test_missing_or_nan_metric_fails(self):
        self.assertIn(
            "located_right_when_answered", failed(self.gate(zero_shot(**{"state prior right": math.nan})))
        )
        scores = copy.deepcopy(ZERO_SHOT)
        del scores["scores"]["top_3_accuracy"]
        self.assertEqual(failed(self.gate(scores)), ["top_3_accuracy"])


class DetectorGateTest(unittest.TestCase):
    def test_production_run_passes(self):
        self.assertEqual(failed(model_gate.check("fish-detector", DETECTOR)), [])

    def test_older_run_passes_minimums_but_not_production(self):
        self.assertEqual(failed(model_gate.check("fish-detector", DETECTOR_OLDER)), [])
        self.assertEqual(failed(model_gate.check("fish-detector", DETECTOR_OLDER, DETECTOR)), ["mAP50_95"])

    def test_smoke_run_fails(self):
        smoke = {"mAP50": 0.31, "mAP50_95": 0.12, "precision": 0.4, "recall": 0.35, "fraction": 0.05}
        self.assertEqual(failed(model_gate.check("fish-detector", smoke)), sorted(DETECTOR))


class MainTest(unittest.TestCase):
    def setUp(self):
        # main() prints its report; keep the test output to the results
        quiet = open(os.devnull, "w")
        self.addCleanup(quiet.close)
        for redirect in (contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet)):
            redirect.__enter__()
            self.addCleanup(redirect.__exit__, None, None, None)

    def write(self, data):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(data, f)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def test_exit_codes(self):
        self.assertEqual(model_gate.main(["fish-detector", self.write(DETECTOR)]), 0)
        self.assertEqual(
            model_gate.main(
                ["fish-detector", self.write(DETECTOR_OLDER), "--production", self.write(DETECTOR)]
            ),
            1,
        )
        self.assertEqual(model_gate.main(["zero-shot", self.write({"release": "x"})]), 2)
        self.assertEqual(model_gate.main(["cnn", self.write(DETECTOR)]), 2)
        self.assertEqual(model_gate.main(["fish-detector", "/nonexistent/metrics.json"]), 2)

    def test_production_without_scores_still_checks_the_thresholds(self):
        no_scores = self.write({"release": "release_1"})
        self.assertEqual(model_gate.main(["zero-shot", self.write(ZERO_SHOT), "--production", no_scores]), 0)
        weak = self.write(zero_shot(**{"state prior right": 0.9}))
        self.assertEqual(model_gate.main(["zero-shot", weak, "--production", no_scores]), 1)

    def test_thresholds_file_covers_both_models(self):
        thresholds = model_gate.load_thresholds()
        self.assertEqual(sorted(thresholds), ["fish-detector", "zero-shot"])
        for model in thresholds.values():
            self.assertIn(model["scores_file"], ("metrics.json", "release.json"))


if __name__ == "__main__":
    unittest.main()
