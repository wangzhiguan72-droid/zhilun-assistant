"""缓存域隔离离线测试：BYOK 身份不同 → 结果缓存互不命中；无据叙述不进缓存。

全离线、零 LLM、零网络。
"""
from __future__ import annotations

import threading
import unittest
from unittest.mock import patch

import agents
import audit_chat
import llm_audit
import llm_enhance
from agents.router import Router
from llm_cache import LLMCache, llm_cache


class _Router:
    """最小 Router 替身：固定身份（scope）+ 固定回答。"""

    def __init__(self, scope: str, text: str):
        self.task_policy = None
        self._last_usage = {}
        self._resolved = {}
        self.calls = 0
        self._scope = scope
        self._text = text

    def cache_scope(self):
        return self._scope

    def _get_agent(self, _state):
        return type("Agent", (), {"model_name": "fixture"})()

    def last_invocation(self):
        return {}

    def complete(self, state, prompt, **kwargs):
        self.calls += 1
        return self._text


class ScopeKeyTest(unittest.TestCase):
    def test_scope_participates_in_key(self):
        args = ("m", "v1", "paper_check", {"a": 1})
        shared = LLMCache.make_key(*args)
        self.assertEqual(shared, LLMCache.make_key(*args, scope=""))
        self.assertNotEqual(shared, LLMCache.make_key(*args, scope="byok-a"))
        self.assertEqual(LLMCache.make_key(*args, scope="byok-a"),
                         LLMCache.make_key(*args, scope="byok-a"))

    def test_scope_is_empty_without_byok_and_fingerprints_identity(self):
        router = Router()
        self.assertEqual(router.cache_scope(), "")
        router.set_user_key("zhipu", "sk-user-A")
        scope_a = router.cache_scope()
        self.assertEqual(len(scope_a), 16)
        self.assertNotIn("sk-user-A", scope_a)
        self.assertEqual(scope_a, router.cache_scope())
        router.set_user_key("zhipu", "sk-user-B")
        self.assertNotEqual(scope_a, router.cache_scope())
        router.set_user_key("zhipu", "")
        self.assertEqual(router.cache_scope(), "")

    def test_custom_provider_has_its_own_scope(self):
        custom = Router()
        custom.set_custom_providers([{"base_url": "https://example.test/v1",
                                      "key": "sk-custom", "models": "m1"}])
        plain = Router()
        plain.set_user_key("custom1", "sk-custom")
        self.assertTrue(custom.cache_scope())
        self.assertNotEqual(custom.cache_scope(), plain.cache_scope())

    def test_scope_does_not_leak_across_requests(self):
        router = Router()
        router.set_user_key("zhipu", "sk-user-A")
        seen: dict[str, str] = {}
        thread = threading.Thread(target=lambda: seen.update(scope=router.cache_scope()))
        thread.start()
        thread.join()
        self.assertEqual(seen["scope"], "")


class CrossIdentityCacheTest(unittest.TestCase):
    def setUp(self):
        llm_cache.clear()
        self.addCleanup(llm_cache.clear)

    def test_paper_review_cache_never_crosses_identities(self):
        audit = {"comparisons": [{"status": "mismatch", "paper": "t=2.50", "real": "t=2.31"}]}
        traced = "据 [C001]，t=2.31 与论文不符，请核对。"
        with patch.object(agents, "get_router", return_value=_Router("byok-a", traced)):
            _, error, meta = llm_audit.audit_paper_with_llm("自造论文 t=2.50", audit, "")
        self.assertIsNone(error)
        self.assertFalse(meta["cached"])

        other = _Router("byok-b", traced)
        with patch.object(agents, "get_router", return_value=other):
            _, error, meta = llm_audit.audit_paper_with_llm("自造论文 t=2.50", audit, "")
        self.assertIsNone(error)
        self.assertFalse(meta["cached"])
        self.assertEqual(other.calls, 1, "另一个身份必须真调，不能读走 A 的结果")

        shared = _Router("", traced)
        with patch.object(agents, "get_router", return_value=shared):
            _, error, meta = llm_audit.audit_paper_with_llm("自造论文 t=2.50", audit, "")
        self.assertFalse(meta["cached"])
        self.assertEqual(shared.calls, 1, "项目方 Key 的共享域同样读不到 BYOK 结果")

        same = _Router("byok-a", "不应被调用")
        with patch.object(agents, "get_router", return_value=same):
            _, error, meta = llm_audit.audit_paper_with_llm("自造论文 t=2.50", audit, "")
        self.assertTrue(meta["cached"])
        self.assertEqual(same.calls, 0)

    def test_enhance_blocks_untraced_numbers_and_flags_them(self):
        router = _Router("", "t 值约 9.99，差异显著。")
        with patch.object(agents, "get_router", return_value=router):
            section, error, meta = llm_enhance.enhance_analysis(
                "independent_t", {"t": -2.31, "p": 0.041}, "独立样本 T 检验")
        self.assertIsNone(error)
        self.assertFalse(meta["claims"]["ok"])
        self.assertIn("未溯源主张（待验证）", section)
        self.assertIn("9.99", section)
        self.assertIn("不判定造假", section)
        self.assertEqual(llm_cache.stats()["entries"], 0)

    def test_enhance_caches_traced_numbers(self):
        text = "t=-2.31，p=0.041，差异具有统计学意义。"
        first = _Router("", text)
        with patch.object(agents, "get_router", return_value=first):
            section, error, meta = llm_enhance.enhance_analysis(
                "independent_t", {"t": -2.31, "p": 0.041}, "独立样本 T 检验")
        self.assertIsNone(error)
        self.assertTrue(meta["claims"]["ok"])
        self.assertNotIn("未溯源主张", section)
        second = _Router("", "不应被调用")
        with patch.object(agents, "get_router", return_value=second):
            section2, error2, meta2 = llm_enhance.enhance_analysis(
                "independent_t", {"t": -2.31, "p": 0.041}, "独立样本 T 检验")
        self.assertIsNone(error2)
        self.assertTrue(meta2["cached"])
        self.assertEqual(section2, section)
        self.assertEqual(second.calls, 0)

    def test_chat_blocks_untraced_numbers_and_flags_them(self):
        summary = {"method_cn": "独立样本 T 检验", "paper": 2.50, "real": 2.31,
                   "status_cn": "不一致"}
        router = _Router("", "论文写的 t=2.50 与实算 9.99 不一致，请核对。")
        with patch.object(agents, "get_router", return_value=router):
            answer, error, meta = audit_chat.explain_comparison(summary, "为什么对不上？")
        self.assertIsNone(error)
        self.assertFalse(meta["claims"]["ok"])
        self.assertIn("未溯源主张（待验证）", answer)
        self.assertEqual(llm_cache.stats()["entries"], 0)

    def test_chat_caches_traced_numbers(self):
        summary = {"method_cn": "独立样本 T 检验", "paper": 2.50, "real": 2.31,
                   "status_cn": "不一致"}
        text = "论文写的 t=2.50 与实算 2.31 不一致，请核对。"
        first = _Router("", text)
        with patch.object(agents, "get_router", return_value=first):
            answer, error, meta = audit_chat.explain_comparison(summary, "为什么对不上？")
        self.assertIsNone(error)
        self.assertTrue(meta["claims"]["ok"])
        second = _Router("", "不应被调用")
        with patch.object(agents, "get_router", return_value=second):
            answer2, error2, meta2 = audit_chat.explain_comparison(summary, "为什么对不上？")
        self.assertIsNone(error2)
        self.assertTrue(meta2["cached"])
        self.assertEqual(answer2, answer)
        self.assertEqual(second.calls, 0)


if __name__ == "__main__":
    unittest.main()
