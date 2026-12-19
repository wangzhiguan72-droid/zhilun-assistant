"""统一审计日志离线测试：只落元数据、绝不落正文；开关与异常都不拖垮主流程。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agents
import audit_log
import llm_audit


class _Router:
    task_policy = None
    _last_usage = {}
    _resolved = {}

    def cache_scope(self):
        return "byok-a"

    def _get_agent(self, _state):
        return type("Agent", (), {"model_name": "fixture"})()

    def last_invocation(self):
        return {}

    def complete(self, state, prompt, **kwargs):
        return "据 [C001]，t=2.31 与论文不符，请核对。"


class AuditLogTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "ai_calls.jsonl"
        env = patch.dict(os.environ, {audit_log.ENV_PATH: str(self.path),
                                      audit_log.ENV_SWITCH: "1"})
        env.start()
        self.addCleanup(env.stop)

    def _rows(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in
                self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_record_call_persists_model_usage_fingerprint_and_claims(self):
        meta = {"cached": False, "model": "deepseek-flash", "input_tokens": 120,
                "output_tokens": 30, "cost_estimate": 0.0012,
                "claims": {"ok": False, "numbers_checked": 3, "refs_checked": 1,
                           "unsupported_numbers": [
                               {"value": "9.99", "snippet": "论文原文片段 t 值为 9.99"}],
                           "unknown_refs": ["C009"]}}
        self.assertTrue(audit_log.record_call("paper_check", meta, inputs=("论文正文", "指令")))
        (row,) = self._rows()
        self.assertEqual(row["task"], "paper_check")
        self.assertEqual(row["model"], "deepseek-flash")
        self.assertEqual(row["input_tokens"], 120)
        self.assertEqual(row["output_tokens"], 30)
        self.assertEqual(row["cost_estimate"], 0.0012)
        self.assertEqual(row["outcome"], "ok")
        self.assertEqual(len(row["input_fingerprint"]), 32)
        self.assertEqual(row["claims"]["ok"], False)
        self.assertEqual(row["claims"]["unsupported_values"], ["9.99"])
        self.assertEqual(row["claims"]["unknown_refs"], ["C009"])

    def test_log_never_contains_paper_text_or_snippets(self):
        secret_text = "这是一段绝不能落盘的论文正文"
        meta = {"claims": {"ok": False, "unsupported_numbers": [
            {"value": "9.99", "snippet": secret_text}]}}
        audit_log.record_call("paper_check", meta, inputs=(secret_text, ""))
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn(secret_text, raw)
        self.assertNotIn("snippet", raw)

    def test_unknown_fields_are_dropped_and_error_is_redacted(self):
        self.assertTrue(audit_log.record({
            "task": "paper_check", "paper_text": "正文不该进来",
            "error": "调用失败：sk-live-SECRET-0123456789 " + "x" * 500}))
        (row,) = self._rows()
        self.assertNotIn("paper_text", row)
        self.assertLessEqual(len(row["error"]), audit_log.MAX_TEXT + 1)
        self.assertNotIn("sk-live-SECRET-0123456789", row["error"])

    def test_kill_switch_writes_nothing(self):
        with patch.dict(os.environ, {audit_log.ENV_SWITCH: "0"}):
            self.assertFalse(audit_log.record_call("paper_check", {"model": "m"}))
        self.assertEqual(self._rows(), [])

    def test_write_failure_never_raises(self):
        with patch.dict(os.environ, {audit_log.ENV_PATH: self._tmp.name}):
            self.assertFalse(audit_log.record_call("paper_check", {"model": "m"}))

    def test_paper_review_call_is_logged_end_to_end(self):
        audit = {"comparisons": [{"status": "mismatch", "paper": "t=2.50", "real": "t=2.31"}]}
        with patch.object(agents, "get_router", return_value=_Router()):
            text, error, meta = llm_audit.audit_paper_with_llm("自造论文 t=2.50", audit, "")
        self.assertIsNone(error)
        self.assertTrue(text)
        (row,) = self._rows()
        self.assertEqual(row["task"], "paper_check")
        self.assertEqual(row["scope"], "byok-a")
        self.assertEqual(row["claims"]["ok"], True)
        self.assertNotIn("自造论文", self.path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
