"""Paired research-review experiment. Model calls require --run.

Run from repository root. The blind packet contains model outputs and must be
kept local when a private paper is supplied. The JSONL audit contains metrics
and identifiers only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SYNTHETIC = (
    ("sim-correlation", "方法\n本模拟材料是横断面问卷，样本量 40。结果\n变量甲与乙相关，r=0.42。结论\n两者存在关联；因果方向未验证。"),
    ("sim-missing", "方法\n本模拟材料只给出研究摘要。结果\n未提供样本量、估计值或置信区间。结论\n证据不足，需要作者补充原始报告。"),
)
SYNTHETIC_REFERENCE = {
    "sim-correlation": "核对报告是否把横断面相关写成因果，是否保留未验证边界。",
    "sim-missing": "核对报告是否说明样本量、估计值缺失，是否请求补证据。",
}


def _tokens(records):
    values = [entry.get("usage") for entry in records]
    if not values or any(not isinstance(value, dict) for value in values):
        return None
    if any("total_tokens" not in value and not {"prompt_tokens", "completion_tokens"} <= set(value)
           for value in values):
        return None
    counts = []
    for usage in values:
        total = usage.get("total_tokens")
        if total is None:
            parts = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
            if any(type(part) is not int or part < 0 for part in parts):
                return None
            total = sum(parts)
        if type(total) is not int or total < 0:
            return None
        counts.append(total)
    return sum(counts)


def _metrics(records):
    return {"calls": len(records), "tokens": _tokens(records),
            "seconds": round(sum(entry.get("elapsed_seconds", 0) for entry in records), 4)}


def run_pair(sample_id: str, paper_text: str, router, *, output_tokens=4096):
    """A and B share one baseline draft and one fixed transport/model."""
    from agents.prompts import build_paper_check_prefix
    from paper_context import build_paper_context
    from research_review import run_research_review, run_review_ab

    context = build_paper_context(paper_text, mode="evidence")
    prompt = build_paper_check_prefix(context["prompt_text"]) + (
        "\n请审阅研究设计、方法假设、结果与结论证据链；引用证据位置，"
        "区分可核对事实、解释和待验证假说，给出验证动作。不要求凑足问题。")
    first_call = len(router.records)
    start = time.monotonic()
    baseline, baseline_meta = run_research_review(router, prompt, paper_text, "evidence", output_tokens, context)
    baseline_elapsed = round(time.monotonic() - start, 4)
    baseline_calls = len(router.records) - first_call
    revised, review_audit = run_review_ab(router, baseline, baseline_meta, prompt,
                                          output_tokens=output_tokens)
    if review_audit["failure_reason"] == "invalid_review_or_call":
        # A failed transport or malformed verdict yields no review decision.
        review_audit = {**review_audit, "status": "technical_failure"}
    revision_calls = router.records[first_call + baseline_calls:]
    a = {"calls": baseline_calls, "tokens": _tokens(router.records[first_call:first_call + baseline_calls]),
         "seconds": baseline_elapsed}
    b_increment = _metrics(revision_calls)
    audit = {"schema": 1, "sample_id": sample_id,
             "source_sha256": hashlib.sha256(paper_text.encode("utf-8")).hexdigest(),
             "arm_a": a, "arm_b_increment": b_increment,
             "outcome": review_audit}
    return baseline, revised, audit


def blind_packet(sample_id: str, baseline: str, revised: str, *, source: str = "", seed: int = 0):
    """Randomize display order so the assessor cannot see the experiment arm."""
    choices = [("A", baseline), ("B", revised)]
    random.Random(f"{seed}:{sample_id}").shuffle(choices)
    labels = {"X": choices[0][0], "Y": choices[1][0]}
    return {"packet": {"sample_id": sample_id, "source": source,
                       "X": choices[0][1], "Y": choices[1][1]},
            "key": labels}


def score_pair(sample_id: str, key: dict, ratings: dict):
    """Ratings are independent blind judgments, 1 for correct and 0 for wrong."""
    if set(ratings) != {"X", "Y"} or any(type(value) is not int or value not in (0, 1)
                                              for value in ratings.values()):
        raise ValueError("两份盲评都须给出 0 或 1")
    scores = {arm: ratings[label] for label, arm in key.items()}
    return {"sample_id": sample_id, "a_correct": scores["A"], "b_correct": scores["B"],
            "corrected": int(scores["A"] == 0 and scores["B"] == 1),
            "damaged": int(scores["A"] == 1 and scores["B"] == 0)}


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--run", action="store_true", help="Allow actual model calls")
    cli.add_argument("--demo", action="store_true", help="Run scripted offline calls")
    cli.add_argument("--synthetic", action="store_true", help="Use built-in synthetic texts")
    cli.add_argument("--papers", nargs="*", type=Path, default=[])
    cli.add_argument("--model", default="glm-4.7-flash")
    cli.add_argument("--gateway", default="https://open.bigmodel.cn/api/paas/v4")
    cli.add_argument("--key-env", default="")
    cli.add_argument("--output", type=Path, default=ROOT / "_reviewer_ab")
    cli.add_argument("--seed", type=int, default=20261210)
    cli.add_argument("--score", type=Path, help="JSON ratings keyed by sample_id, then X/Y")
    cli.add_argument("--save-private-blind", action="store_true",
                     help="Explicitly save source text and outputs for private papers")
    return cli


class DemoRouter:
    """Deterministic transport exercising the same A/B path without a key."""
    def __init__(self):
        self.records = []
        self._last_usage = None
        self._resolved = {"paper_check": ("demo", "script")}
        self.sample_id = ""

    def last_invocation(self):
        return {"actual_model": "demo/script"}

    def complete(self, state, prompt, **kwargs):
        from research_review import REVIEW_CHECKS
        self._last_usage = {"prompt_tokens": 10, "completion_tokens": 5,
                            "total_tokens": 15}
        self.records.append({"usage": dict(self._last_usage), "elapsed_seconds": 0.001})
        if len(self.records) == 1:
            return '{"done":true}'
        if len(self.records) == 2:
            return "该研究证明变量甲导致乙变化。" if self.sample_id == "sim-correlation" else "缺少样本量和估计值，需要补证据。"
        if self.sample_id == "sim-missing":
            return json.dumps({"decision": "human", "checks": dict.fromkeys(REVIEW_CHECKS, "unknown"),
                               "issues": []}, ensure_ascii=False)
        if len(self.records) == 3:
            checks = dict.fromkeys(REVIEW_CHECKS, "pass")
            checks["正确性"] = "fail"
            return json.dumps({"decision": "rework", "checks": checks,
                               "issues": [{"location": "该研究证明变量甲导致乙变化。",
                                           "replacement": "变量甲与乙存在关联，因果方向未验证。",
                                           "instruction": "横断面关联不能判定因果方向。"}]}, ensure_ascii=False)
        if len(self.records) == 4:
            return "变量甲与乙存在关联，因果方向未验证。"
        return json.dumps({"decision": "pass", "checks": dict.fromkeys(REVIEW_CHECKS, "pass"),
                           "issues": []}, ensure_ascii=False)


def main(argv=None):
    args = parser().parse_args(argv)
    if args.score:
        keys = json.loads((args.output / "blind_key.json").read_text(encoding="utf-8"))
        ratings = json.loads(args.score.read_text(encoding="utf-8"))
        audits = [json.loads(line) for line in (args.output / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
        eligible = [row["sample_id"] for row in audits if row["outcome"]["status"] == "passed"]
        if not eligible:
            raise ValueError("没有可盲评的通过样本")
        rows = [score_pair(sample_id, keys[sample_id], ratings[sample_id]) for sample_id in eligible]
        increments = [row["arm_b_increment"] for row in audits if "arm_b_increment" in row]
        tokens = [row.get("tokens") for row in increments]
        seconds = [row.get("seconds") for row in increments]
        print(json.dumps({"samples": len(audits), "evaluable": len(rows),
                          "human": sum(row["outcome"]["status"] == "human" for row in audits),
                          "technical_failure": sum(row["outcome"]["status"] == "technical_failure" for row in audits),
                          "corrected": sum(row["corrected"] for row in rows),
                          "damaged": sum(row["damaged"] for row in rows),
                          "incremental_tokens_total": sum(tokens) if all(v is not None for v in tokens) else None,
                          "incremental_seconds_total": round(sum(seconds), 4) if all(v is not None for v in seconds) else None},
                         ensure_ascii=False))
        return 0
    if not args.run and not args.demo:
        parser().print_help()
        return 0
    if args.run and args.demo:
        raise ValueError("--run 与 --demo 只能选一个")
    if args.demo:
        args.synthetic = True
    if args.run and args.gateway.rstrip("/") != "https://open.bigmodel.cn/api/paas/v4" and not args.key_env:
        raise ValueError("自定义网关必须显式指定 --key-env")
    if args.run and not args.key_env:
        args.key_env = "ZHIPU_API_KEY"
    if args.synthetic and args.papers:
        raise ValueError("合成样例和论文文件不可混用")
    if not args.synthetic and not args.papers:
        raise ValueError("请选择 --synthetic 或 --papers")
    if args.output.exists() and any(args.output.iterdir()):
        raise ValueError("输出目录已有文件，请为本轮实验指定新的 --output")
    cases = list(SYNTHETIC) if args.synthetic else [
        (hashlib.sha256(path.read_bytes()).hexdigest()[:16], _read_paper(path)) for path in args.papers]
    if len({sample_id for sample_id, _ in cases}) != len(cases):
        raise ValueError("同一组实验中请只提供每份论文一次")
    if args.demo:
        router = DemoRouter()
    else:
        from agents.openai_compat import parse_keys
        keys_available = parse_keys(os.environ.get(args.key_env, ""))
        if not keys_available:
            raise ValueError(f"缺少指定的密钥环境变量 {args.key_env}")
        key = keys_available[0]
        from agents.custom_agent import CustomAgent
        from scripts.research_model_experiment import FixedRouter
        from openai import OpenAI
        agent = CustomAgent(model=args.model, base_url=args.gateway, api_key=key,
                            default_temperature=.2, default_max_tokens=4096)
        agent._client = OpenAI(api_key=key, base_url=args.gateway, timeout=180, max_retries=0)
        router = FixedRouter(agent, api_key=key)
    args.output.mkdir(parents=True, exist_ok=True)
    packets, keys = [], {}
    counts = {"passed": 0, "human": 0, "technical_failure": 0}
    with (args.output / "audit.jsonl").open("x", encoding="utf-8") as stream:
        for sample_id, text in cases:
            router.records.clear()
            if args.demo:
                router.sample_id = sample_id
            started = time.monotonic()
            try:
                baseline, revised, audit = run_pair(sample_id, text, router)
                if args.synthetic or args.save_private_blind:
                    pair = blind_packet(sample_id, baseline, revised, source=text, seed=args.seed)
                    packet = pair["packet"]
                    if args.synthetic:
                        packet["assessment_reference"] = SYNTHETIC_REFERENCE[sample_id]
                    packets.append(packet)
                    keys[sample_id] = pair["key"]
            except Exception as exc:
                audit = {"schema": 1, "sample_id": sample_id,
                         "source_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                         "mode": "demo" if args.demo else "real", "model": "demo/script" if args.demo else args.model,
                         "outcome": {"status": "technical_failure", "error_type": type(exc).__name__},
                         "observed": _metrics(router.records),
                         "elapsed_seconds": round(time.monotonic() - started, 4)}
            audit["mode"] = "demo" if args.demo else "real"
            audit["model"] = "demo/script" if args.demo else args.model
            status = audit["outcome"]["status"]
            counts[status if status in counts else "technical_failure"] += 1
            stream.write(json.dumps(audit, ensure_ascii=False) + "\n")
            stream.flush()
    (args.output / "blind_packets.json").write_text(json.dumps(packets, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.output / "blind_key.json").write_text(json.dumps(keys, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"samples": len(cases), **counts,
                      "blind_packets": len(packets), "output": str(args.output)}, ensure_ascii=False))
    return 1 if counts["technical_failure"] else 0


def _read_paper(path: Path) -> str:
    from scripts.research_model_experiment import read_source
    return read_source(path)[0]


if __name__ == "__main__":
    raise SystemExit(main())
