"""Tests for pipeline_steps.py, the zero-shot Vertex AI pipeline's helpers (stdlib unittest; no torch, no GCP):
    python -m unittest discover -s tests      (src/deployment/scripts/check.sh runs them in CI)
The evaluation is the committed results/ of the production release, so the gate is checked on real scores."""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import pipeline_steps  # noqa: E402

SUMMARY = json.loads((HERE / "results" / "combined_latest_test_inaturalist_all_classes" / "summary.json").read_text())


class ScoresTest(unittest.TestCase):
    def test_release_scores_match_release_py(self):
        scores = pipeline_steps.release_scores(SUMMARY)
        self.assertEqual(set(scores), set(pipeline_steps.SCORE_KEYS) & set(SUMMARY))
        self.assertNotIn("descriptions", scores)  # summary.json's bulky fields stay out of release.json

    def test_gate_passes_the_production_evaluation(self):
        passed, metrics, report = pipeline_steps.gate(SUMMARY)
        self.assertTrue(passed, report)
        self.assertAlmostEqual(metrics["located_accuracy"], 0.7745, places=3)

    def test_gate_fails_a_weaker_evaluation(self):
        weaker = json.loads(json.dumps(SUMMARY))
        for row in weaker["located"]:
            if row["tier"] == "all":
                row["state prior right"] = 0.9
        passed, _, report = pipeline_steps.gate(weaker)
        self.assertFalse(passed)
        self.assertIn("FAIL  located_right_when_answered", report)


class GitHubTest(unittest.TestCase):
    def test_dispatch_request(self):
        payload = {"model": "zero-shot", "folder": "gs://poisson-app/models/zero-shot/release_1/"}
        request = pipeline_steps.dispatch_request("Org/Repo", "secret-token", "model-published", payload)
        self.assertEqual(request.full_url, "https://api.github.com/repos/Org/Repo/dispatches")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.headers["Authorization"], "Bearer secret-token")
        body = json.loads(request.data)
        self.assertEqual(body, {"event_type": "model-published", "client_payload": payload})


class UriTest(unittest.TestCase):
    def test_split_uri(self):
        self.assertEqual(pipeline_steps.split_uri("gs://b/a/b/"), ("b", "a/b"))
        self.assertEqual(pipeline_steps.split_uri("gs://b/eval/x"), ("b", "eval/x"))


if __name__ == "__main__":
    unittest.main()
