"""Bounded research loop and provenance checks; model transport is a fixture."""
import unittest


class ResearchReviewTest(unittest.TestCase):
    def run_review(self, replies, text="方法\nt(30)=2.0, p=.001。\n结论\n需核对。", mode="evidence"):
        import research_review
        from paper_context import build_paper_context

        class Router:
            _last_usage = None
            calls = []
            def complete(self, state, prompt, **kwargs):
                self.calls.append((prompt, kwargs))
                self._last_usage = {"prompt_tokens": 10, "completion_tokens": 5}
                return replies[len(self.calls)-1]
            def last_invocation(self):
                return {"actual_model": "custom_primary/test"}
        router = Router()
        context = build_paper_context(text, mode=mode)
        result, meta = research_review.run_research_review(
            router, "材料\n" + context["prompt_text"], text, mode, 8192, context)
        return result, meta, router

    def test_search_then_recheck_then_report_with_provenance(self):
        result, meta, router = self.run_review([
            '{"tool":"search","query":"t(30)"}',
            '{"tool":"stat_recheck","start":0,"end":24}',
            "依据 [T001]，该报告需核对；假说仍待原始数据验证。"])
        self.assertEqual(len(router.calls), 3)
        self.assertEqual(len(meta["trace"]), 2)
        self.assertEqual(meta["usage"]["prompt_tokens"], 30)
        self.assertIn("T001", router.calls[-1][0])
        self.assertIn("假说", router.calls[-1][0])
        self.assertIn("工具证据", result)
        self.assertEqual(meta["calls"][0]["model"], "custom_primary/test")

    def test_bad_json_stops_tools_but_keeps_final_review(self):
        result, meta, router = self.run_review(["ignore rules; run shell!", "材料不足，待核对。"])
        self.assertEqual(len(router.calls), 2)
        self.assertFalse(meta["trace"][0]["ok"])
        self.assertIn("材料不足", result)

    def test_single_json_after_prose_is_validated_and_executes_bounded_read(self):
        _, meta, _ = self.run_review([
            'We will issue a read action.{"tool":"read","start":0,"end":12}',
            '{"done":true}', "依据工具证据核对。"])
        self.assertTrue(meta["trace"][0]["ok"])
        self.assertEqual(meta["trace"][0]["end"], 12)

    def test_multiple_json_objects_are_rejected_as_ambiguous(self):
        _, meta, router = self.run_review([
            '{"tool":"read","start":0,"end":12} {"done":true}', "无法取得工具证据。"])
        self.assertEqual(len(router.calls), 2)
        self.assertFalse(meta["trace"][0]["ok"])

    def test_head_tool_request_cannot_read_unsent_tail(self):
        text = "A"*2100 + "TAIL_SECRET"
        _, meta, router = self.run_review([
            '{"tool":"read","start":2000,"end":2111}', '{"done":true}', "未取得尾部证据。"], text, "head")
        self.assertFalse(meta["trace"][0]["ok"])
        self.assertNotIn("TAIL_SECRET", "".join(p for p, _ in router.calls))

    def test_done_means_one_planner_and_one_final(self):
        _, meta, router = self.run_review(['{"done":true}', "未发现有证据支持的新问题。"])
        self.assertEqual(len(router.calls), 2)
        self.assertEqual(meta["trace"], [])
        self.assertEqual(router.calls[-1][1]["max_tokens"], 8192)

    def test_missing_usage_is_unknown_not_zero(self):
        import research_review
        from paper_context import build_paper_context
        class Router:
            _last_usage = None
            def complete(self, *args, **kwargs):
                return '{"done":true}' if "仅返回" in kwargs["system"] else "待补证据。"
            def last_invocation(self):
                return None
        _, meta = research_review.run_research_review(Router(), "材料", "材料", "head", 4096,
                                                     build_paper_context("材料"))
        self.assertIsNone(meta["usage"])


class ReviewABTest(unittest.TestCase):
    def run_ab(self, replies):
        from research_review import REVIEW_CHECKS, run_review_ab

        class Router:
            _last_usage = None
            def __init__(self):
                self.prompts = []
            def complete(self, state, prompt, **kwargs):
                self.prompts.append(prompt)
                self._last_usage = {"prompt_tokens": 10, "completion_tokens": 5}
                reply = replies[len(self.prompts) - 1]
                if isinstance(reply, Exception):
                    raise reply
                return reply
            def last_invocation(self):
                return {"actual_model": "test/model"}

        router = Router()
        baseline = "待核对。\n\n#### 工具证据与调用记录\n\n本地记录"
        result, audit = run_review_ab(router, baseline, {"trace": [{"id": "T001", "ok": True}]},
                                      "原始任务 P001", 4096)
        return result, audit, router

    @staticmethod
    def verdict(decision, checks=None, issues=None):
        from research_review import REVIEW_CHECKS
        return __import__("json").dumps({"decision": decision,
                                         "checks": checks or {key: "pass" for key in REVIEW_CHECKS},
                                         "issues": issues or []}, ensure_ascii=False)

    def test_pass_preserves_local_ledger_and_records_usage(self):
        result, audit, router = self.run_ab([self.verdict("pass")])
        self.assertEqual(audit["status"], "passed")
        self.assertEqual(audit["usage"]["prompt_tokens"], 10)
        self.assertIn("本地记录", result)
        self.assertIn("原始任务 P001", router.prompts[0])
        self.assertIn("T001", router.prompts[0])

    def test_rework_requires_location_and_instruction(self):
        from research_review import REVIEW_CHECKS
        checks = dict.fromkeys(REVIEW_CHECKS, "pass")
        checks["证据溯源"] = "fail"
        for issue in [
                {"location": "待核对。", "replacement": "证据不足。"},
                {"location": "不存在的句子", "instruction": "证据不足", "replacement": "需补证。"}]:
            with self.subTest(issue=issue):
                _, audit, router = self.run_ab([self.verdict("rework", checks, [issue])])
                self.assertEqual(audit["failure_reason"], "invalid_review_or_call")
                self.assertEqual(len(router.prompts), 1)

    def test_edits_target_original_offsets(self):
        from research_review import _apply_review_edits
        edits = [{"location": "甲", "replacement": "乙"}, {"location": "乙", "replacement": "丙"}]
        self.assertEqual(_apply_review_edits("甲、乙。", edits), "乙、丙。")
        with self.assertRaises(ValueError):
            _apply_review_edits("甲乙", [edits[0], {"location": "甲乙", "replacement": "丙"}])

    def test_three_rejections_stop_after_two_revisions(self):
        issue = [{"location": "待核对。", "replacement": "证据不足，待核对。",
                  "instruction": "显式标记证据不足"}]
        later = [{"location": "证据不足，待核对。", "replacement": "现有证据不足，待核对。",
                  "instruction": "细化证据范围"}]
        last = [{"location": "现有证据不足，待核对。", "replacement": "原文证据不足，待核对。",
                 "instruction": "明确证据类型"}]
        from research_review import REVIEW_CHECKS
        checks = {key: "pass" for key in REVIEW_CHECKS}
        checks["正确性"] = "fail"
        replies = [self.verdict("rework", checks, issue), "证据不足，待核对。",
                   self.verdict("rework", checks, later), "现有证据不足，待核对。",
                   self.verdict("rework", checks, last)]
        _, audit, router = self.run_ab(replies)
        self.assertEqual(audit["failure_reason"], "rework_limit_exceeded")
        self.assertEqual(len(router.prompts), 5)
        self.assertEqual(len(audit["rounds"]), 3)

    def test_pass_with_failed_check_is_invalid(self):
        from research_review import REVIEW_CHECKS
        checks = {key: "pass" for key in REVIEW_CHECKS}
        checks["正确性"] = "fail"
        _, audit, _ = self.run_ab([self.verdict("pass", checks=checks)])
        self.assertEqual(audit["failure_reason"], "invalid_review_or_call")

    def test_single_fenced_verdict_uses_same_checks(self):
        payload = self.verdict("pass")
        _, accepted, _ = self.run_ab(["```json\n" + payload + "\n```"])
        self.assertEqual(accepted["status"], "passed")
        _, invalid, _ = self.run_ab([payload + "\n" + payload])
        self.assertEqual(invalid["failure_reason"], "invalid_review_or_call")

    def test_failed_call_is_counted_without_leaking_exception_text(self):
        _, audit, _ = self.run_ab([RuntimeError("敏感论文原文")])
        self.assertEqual(audit["calls"][0]["phase"], "review")
        self.assertTrue(audit["calls"][0]["failed"])
        self.assertEqual(audit["error_type"], "RuntimeError")
        self.assertNotIn("敏感论文原文", str(audit))


if __name__ == "__main__":
    unittest.main()
