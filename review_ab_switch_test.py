"""严格复核（run_review_ab）接入生产的开关测试 · 纯本地，零 API。

P0-8 的两条验收：
  1. 开关**默认关闭** —— 不打开就一次复核都不跑（也不多花 token）。
  2. 复核方拿不到原始数据行 —— 它只看得到论文摘录、规则摘要里的**聚合统计量**、
     本地工具证据与报告草稿。

跑法：.venv/Scripts/python.exe review_ab_switch_test.py
"""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("RATE_LIMIT_DISABLE", "1")

import agents  # noqa: E402
import llm_audit  # noqa: E402
from research_review import REVIEW_CHECKS  # noqa: E402

ROOT = Path(__file__).resolve().parent


class _Router:
    """研究审阅 + 复核共用的假传输层：按 system 路由回复，并记录全部 prompt。"""

    task_policy = None
    _resolved = {"paper_check": ("custom_primary", "fixture")}

    def __init__(self, fail_review: bool = False):
        self.prompts: list[str] = []
        self.systems: list[str] = []
        self._last_usage = None
        self._fail_review = fail_review

    def cache_scope(self):
        return ""

    def _get_agent(self, _state):
        return type("Agent", (), {"model_name": "fixture"})()

    def last_invocation(self):
        return {"actual_model": "custom_primary/fixture"}

    def complete(self, state, prompt, **kwargs):
        system = kwargs.get("system", "")
        self.prompts.append(prompt)
        self.systems.append(system)
        self._last_usage = {"prompt_tokens": 10, "completion_tokens": 5}
        if "验收员" in system:
            if self._fail_review:
                raise RuntimeError("复核调用失败")
            return json.dumps({"decision": "pass",
                               "checks": {key: "pass" for key in REVIEW_CHECKS},
                               "issues": []}, ensure_ascii=False)
        if "仅返回" in system:
            return '{"done":true}'
        return "依据 [T001] 与本地证据，需核对。"


class ReviewSwitchTest(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        os.environ.pop("ZHILUN_REVIEW_AB", None)
        os.environ["ZHILUN_AUDIT_LOG"] = "0"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _run(self, router, paper="方法\nt(30)=2.0, p=.001。\n结论\n需核对。", audit=None):
        with patch.object(agents, "get_router", return_value=router):
            return llm_audit.audit_paper_with_llm(paper, audit or {}, "", research_tools=True)

    def test_switch_is_off_by_default(self):
        self.assertFalse(llm_audit.review_ab_enabled())
        router = _Router()
        text, error, meta = self._run(router)
        self.assertIsNone(error)
        self.assertNotIn("review_ab", meta)
        self.assertEqual(len(router.prompts), 2)          # 规划 + 最终审阅，没有复核
        self.assertNotIn("严格复核", text)

    def test_switch_on_runs_review_and_labels_it_as_model_opinion(self):
        os.environ["ZHILUN_REVIEW_AB"] = "1"
        self.assertTrue(llm_audit.review_ab_enabled())
        router = _Router()
        text, error, meta = self._run(router)
        self.assertIsNone(error)
        self.assertEqual(meta["review_ab"]["status"], "passed")
        self.assertEqual(len(router.prompts), 3)          # 多出的那一次就是复核
        self.assertIn("严格复核", text)
        self.assertIn("不等于人工验收", text)
        # 复核也是真调用：用量必须合并，不能只报研究阶段那两次
        self.assertEqual(meta["input_tokens"], 30)
        self.assertEqual(meta["output_tokens"], 15)

    def test_failed_review_call_keeps_baseline_report(self):
        os.environ["ZHILUN_REVIEW_AB"] = "1"
        router = _Router(fail_review=True)
        text, error, meta = self._run(router)
        self.assertIsNone(error)
        self.assertEqual(meta["review_ab"]["status"], "human")
        self.assertEqual(meta["review_ab"]["failure_reason"], "invalid_review_or_call")
        self.assertIn("需核对", text)

    def test_unexpected_review_crash_keeps_baseline_report(self):
        os.environ["ZHILUN_REVIEW_AB"] = "1"
        router = _Router()
        with patch("research_review.run_review_ab", side_effect=RuntimeError("炸")):
            text, error, meta = self._run(router)
        self.assertIsNone(error)
        self.assertEqual(meta["review_ab"]["status"], "error")
        self.assertIn("需核对", text)

    def test_no_raw_rows_reach_the_reviewer(self):
        """复核方看得到聚合统计量，看不到原始数据行。"""
        os.environ["ZHILUN_REVIEW_AB"] = "1"
        import pandas as pd

        import app as application
        from audit import build_audit_report
        from extract_paper import (extract_methods, extract_quantities,
                                   extract_variables)

        paper = (ROOT / "examples" / "sample_paper.md").read_text(encoding="utf-8")
        df = pd.read_csv(ROOT / "examples" / "student_scores.csv")
        # 原始行里的全精度值：任何聚合统计量都不会原样出现
        raw_value = str(df.loc[0, "reaction_time_ms"])

        claims = {"methods": extract_methods(paper),
                  "quantities": extract_quantities(paper),
                  "variables": extract_variables(paper),
                  "raw_text": paper, "raw_text_excerpt": paper[:1500],
                  "raw_text_length": len(paper)}
        columns = [application._summarize_column(df[c]) for c in df.columns]
        audit = build_audit_report(claims, df, columns, directive="")

        router = _Router()
        text, error, meta = self._run(router, paper=paper, audit=audit)
        self.assertIsNone(error)
        self.assertEqual(meta["review_ab"]["status"], "passed")
        self.assertTrue(any("验收员" in s for s in router.systems), "复核调用没发生")
        sent = "\n".join(router.prompts)
        self.assertNotIn(raw_value, sent)
        self.assertIn("本地核查证据", sent)


if __name__ == "__main__":
    unittest.main()
