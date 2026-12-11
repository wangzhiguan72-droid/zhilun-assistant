"""Offline checks for the paired experiment and private audit surface."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.reviewer_ab import _tokens, blind_packet, main, run_pair, score_pair, SYNTHETIC
from research_review import REVIEW_CHECKS


class FakeRouter:
    def __init__(self):
        self.records = []
        self._last_usage = None
        self._resolved = {"paper_check": ("fixed", "fake")}

    def last_invocation(self):
        return {"actual_model": "fixed/fake"}

    def complete(self, state, prompt, **kwargs):
        self._last_usage = {"prompt_tokens": 10, "completion_tokens": 5,
                            "total_tokens": 15}
        self.records.append({"usage": dict(self._last_usage), "elapsed_seconds": 0.25})
        if len(self.records) == 1:
            return '{"done":true}'
        if len(self.records) == 2:
            return "材料不足，需补证据。"
        return json.dumps({"decision": "pass", "checks": dict.fromkeys(REVIEW_CHECKS, "pass"),
                           "issues": []}, ensure_ascii=False)


class ReviewerABTest(unittest.TestCase):
    def test_shared_baseline_and_numeric_audit(self):
        router = FakeRouter()
        baseline, revised, audit = run_pair(*SYNTHETIC[0], router)
        self.assertEqual(baseline, revised)
        self.assertEqual(audit["arm_a"]["calls"], 2)
        self.assertEqual(audit["arm_b_increment"]["calls"], 1)
        self.assertEqual(audit["arm_b_increment"]["tokens"], 15)
        self.assertEqual(audit["outcome"]["status"], "passed")
        self.assertNotIn("横断面", json.dumps(audit, ensure_ascii=False))

    def test_blind_scores_count_correction_and_damage(self):
        first = blind_packet("sample-1", "原报告", "修订报告", seed=1)
        inverse = {arm: label for label, arm in first["key"].items()}
        ratings = {inverse["A"]: 0, inverse["B"]: 1}
        self.assertEqual(score_pair("sample-1", first["key"], ratings)["corrected"], 1)
        ratings = {inverse["A"]: 1, inverse["B"]: 0}
        self.assertEqual(score_pair("sample-1", first["key"], ratings)["damaged"], 1)
        with self.assertRaises(ValueError):
            score_pair("sample-1", first["key"], {"X": 1})

    def test_demo_score_and_failure_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "demo"
            self.assertEqual(main(["--demo", "--output", str(output)]), 0)
            audits = [json.loads(line) for line in (output / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([row["outcome"]["status"] for row in audits], ["passed", "human"])
            self.assertEqual([row["outcome"]["rounds"][0]["decision"] for row in audits], ["rework", "human"])
            self.assertEqual([round_["decision"] for round_ in audits[0]["outcome"]["rounds"]],
                             ["rework", "pass"])
            ratings = {"sim-correlation": {"X": 1, "Y": 0}}
            rating_file = Path(directory) / "ratings.json"
            rating_file.write_text(json.dumps(ratings), encoding="utf-8")
            self.assertEqual(main(["--score", str(rating_file), "--output", str(output)]), 0)
            failed = Path(directory) / "failed"
            with patch("scripts.reviewer_ab.run_pair", side_effect=RuntimeError("secret sample text")):
                self.assertEqual(main(["--demo", "--output", str(failed)]), 1)
            self.assertEqual(len((failed / "audit.jsonl").read_text(encoding="utf-8").splitlines()), 2)
            self.assertNotIn("secret sample text", (failed / "audit.jsonl").read_text(encoding="utf-8"))
            with self.assertRaisesRegex(ValueError, "没有可盲评"):
                main(["--score", str(rating_file), "--output", str(failed)])

    def test_missing_usage_and_gateway_key_boundary(self):
        self.assertIsNone(_tokens([{"usage": {"prompt_tokens": 10}}]))
        with self.assertRaisesRegex(ValueError, "显式指定 --key-env"):
            main(["--run", "--synthetic", "--gateway", "https://example.com/v1"])


if __name__ == "__main__":
    unittest.main()
