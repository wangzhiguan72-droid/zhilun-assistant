"""claim_check 离线测试：数字/编号回查 + 误报护栏。全离线、零 LLM。"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name} {detail}")


import claim_check as cc  # noqa: E402

DIGEST = (
    "本地核查证据（编号仅本次请求有效）：\n"
    "- [C001] 论文声称 t=2.50；本次上传数据实算不一致：t=2.31\n"
    "- [C002] 论文声称 p < 0.05；本次上传数据实算一致：p=0.041\n"
    "- [S001] 规则建议（待核对）：补报效应量\n"
)
PAPER = "本研究采用独立样本 t 检验，样本量 n=120，效应量 d=0.62。"

print("[1] 有据数字不报")
r = cc.check_claims("据 [C001]，t 值应为 2.31，p=0.041。", DIGEST, PAPER,
                    allowed_refs={"C001", "C002", "S001"})
check("全部有据 → ok", r["ok"], str(r))
check("统计到数字", r["numbers_checked"] >= 2, str(r["numbers_checked"]))
check("无误报", not r["unsupported_numbers"], str(r["unsupported_numbers"]))

print("[2] 四舍五入仍算有据")
r = cc.check_claims("t 值约 2.3。", DIGEST, PAPER)
check("2.3 是 2.31 的正确四舍五入", r["ok"], str(r))
r = cc.check_claims("t 值约 2.4。", DIGEST, PAPER)
check("2.4 不是 2.31 的四舍五入 → 待验证", not r["ok"], str(r))

print("[3] 无据数字被标出")
r = cc.check_claims("据 [C001]，t 值为 2.99。", DIGEST, PAPER)
check("2.99 被标出", len(r["unsupported_numbers"]) == 1, str(r))
check("标出的是 2.99", r["unsupported_numbers"][0]["value"] == "2.99",
      str(r["unsupported_numbers"]))
check("片段带上下文", "t 值为 2.99" in r["unsupported_numbers"][0]["snippet"],
      str(r["unsupported_numbers"]))

print("[4] 引用编号回查")
r = cc.check_claims("见 [C001] 与 [C009]。", DIGEST, PAPER,
                    allowed_refs=cc.ledger_refs(DIGEST))
check("C009 被标为不存在", r["unknown_refs"] == ["C009"], str(r["unknown_refs"]))
check("C001 不被标", "C001" not in r["unknown_refs"], str(r["unknown_refs"]))
r = cc.check_claims("见 [C001]。", DIGEST, PAPER,
                    allowed_refs=cc.ledger_refs(DIGEST))
check("编号全存在 → ok", r["ok"], str(r))
check("ledger_refs 抽出全部编号",
      cc.ledger_refs(DIGEST) == {"C001", "C002", "S001"}, str(cc.ledger_refs(DIGEST)))

print("[5] 误报护栏：非统计数字不参与校验")
for text, why in [
    ("本文从 3 个方面展开。", "中文计数"),
    ("1. 第一点\n2. 第二点", "有序列表"),
    ("该研究发表于 2024 年。", "年份"),
    ("见 1.2 节。", "章节号"),
    ("### 2 方法", "标题序号"),
]:
    r = cc.check_claims(text, DIGEST, PAPER)
    check(f"不误报：{why}", r["ok"], f"{text!r} → {r}")

print("[6] 统计语境的整数仍要校验")
r = cc.check_claims("样本量 n=999。", DIGEST, PAPER)
check("n=999 无据被标出", not r["ok"], str(r))
r = cc.check_claims("样本量 n=120。", DIGEST, PAPER)
check("n=120 有据", r["ok"], str(r))

print("[7] 常规阈值白名单")
r = cc.check_claims("显著性水平取 p<0.05。", DIGEST, PAPER)
check("0.05 属常规阈值不报", r["ok"], str(r))

print("[8] 百分数与小数互认")
r = cc.check_claims("检出率为 62%。", DIGEST, "检出率 0.62")
check("62% 认 0.62", r["ok"], str(r))
r = cc.check_claims("检出率为 73%。", DIGEST, "检出率 0.62")
check("73% 无据被标出", not r["ok"], str(r))

print("[9] 报告措辞守红线②")
md = cc.render_markdown({"ok": False,
                         "unsupported_numbers": [{"value": "2.99", "snippet": "t 值为 2.99"}],
                         "unknown_refs": ["C009"]})
check("有标题", "未溯源主张（待验证）" in md, md)
check("含请核对", "请自行核对" in md, md)
check("含不判定造假", "不判定造假" in md, md)
check("列出数字", "2.99" in md, md)
check("列出编号", "C009" in md, md)
check("全部有据时返回空串", cc.render_markdown({"ok": True}) == "")

print("[10] 边界")
check("空文本安全", cc.check_claims("", DIGEST)["ok"])
check("空台账 + 有数字 → 标出",
      not cc.check_claims("t=2.31。", "")["ok"])
check("超长清单截断",
      "另有" in cc.render_markdown(
          {"ok": False,
           "unsupported_numbers": [{"value": str(i), "snippet": "x"}
                                   for i in range(cc.MAX_LISTED + 3)],
           "unknown_refs": []}))

print()
print(f"结果:{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
