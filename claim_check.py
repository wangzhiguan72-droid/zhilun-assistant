"""LLM 叙述段的 claim 级后置校验（零 LLM、纯本地）。

为什么需要这层
--------------
规则引擎算出的数字有台账（C/S/P/T 编号 + 论文值/实算值），但 LLM 叙述段
以前只查「非空」就进报告、还进共享缓存。模型只要把一个没跑过的数字写进
结论，下游（用户、导师、协作审阅）就再也分不清哪些数字有本地证据。
事后追责不可靠（定位错误步骤的准确率只有一成多），所以必须在**出报告前**
把叙述里的每个数字和引用编号回查台账。

判定口径（只有两档，不做第三档）
--------------------------------
    有据     —— 能在本次给模型的材料里找到（数值相等，或是对台账值的正确
                四舍五入）。
    待验证   —— 找不到。**只提示「请核对」，永不判定造假**（红线②）：
                模型可能只是换算、引用了未提供的材料、或写了常规阈值。

「给模型的材料」= 规则摘要 + 本次提供的论文文本 + 工具证据 + 统计量 JSON。
不在材料里的数字不等于错，但必须由人确认后才能当结论用。

不做的事
--------
    - 不调 LLM、不联网、不落盘。
    - 不判断数字「对不对」，只判断「有没有出处」。
    - 不把统计显著性与研究真实性挂钩（那是规则引擎和人的事）。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

#: 引用编号：C/S 来自规则摘要，T 来自工具证据，P 来自论文摘录
REF_RE = re.compile(r"\[([CSTP])(\d{1,4})\]")

#: 数字：支持 2.31 / .05 / 1e-8 / 41% / -2.31
_NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])[-+]?(?:\d+\.\d+|\.\d+|\d+)(?:[eE][-+]?\d+)?%?")

#: 统计语境关键词：整数只有在这些词旁边才算统计量（避免把「3 个方面」当统计量）
_STAT_CONTEXT = re.compile(
    r"(?:(?<![A-Za-z0-9_])(?:p|t|f|r|n|df|dof|or|ci|rr|beta|alpha)\s*[=<>≈~≤≥]"
    r"|(?:p|t|f|r|n|df|dof|or|ci)\s*值"
    r"|样本量|自由度|效应量|显著性|相关系数|回归系数|均值|标准差|方差|卡方"
    r"|置信区间|百分比|检出率|发生率|比例|占比|中位数|四分位)",
    re.IGNORECASE,
)

#: 常规阈值白名单：模型写「p<0.05」这类通用表述不算无据
_CONVENTIONAL = {0.05, 0.01, 0.001, 0.1, 0.5, 1.96, 2.58, 95.0, 99.0, 90.0}

#: 交叉引用语境：「见 1.2 节」「第 3 章」「表 2」里的数字是编号不是统计量
_REF_PREFIX = re.compile(r"(?:第|图|表|式|附录|附表)\s*$")
_REF_SUFFIX = re.compile(r"^\s*(?:节|章|部分|条|图|表|款|段|页|式|节次)")

#: 年份（1900–2100 的四位整数）不参与校验：模型写「2024 年」与证据无关
_YEAR_LO, _YEAR_HI = 1900, 2100

#: 报告里最多列出多少条待验证项（避免刷屏；完整清单在 meta / 审计日志里）
MAX_LISTED = 12


def _canon(raw: str) -> float | None:
    """把数字串规范化成 float；百分号按原值保留（41% → 41.0）。"""
    s = raw.strip()
    if not s:
        return None
    try:
        return float(s[:-1]) if s.endswith("%") else float(s)
    except ValueError:
        return None


def _decimals(raw: str) -> int:
    """叙述里这个数字写了几位小数（用于判断「是否为台账值的正确四舍五入」）。"""
    s = raw.strip().rstrip("%")
    if "e" in s.lower():
        return 0
    if "." in s:
        return len(s.split(".", 1)[1])
    return 0


def _allowed_numbers(texts: Iterable[str]) -> set[float]:
    out: set[float] = set()
    for text in texts:
        if not text:
            continue
        for m in _NUM_RE.finditer(text):
            v = _canon(m.group(0))
            if v is not None:
                out.add(v)
                # 「41%」与「0.41」互相认作有据
                if m.group(0).endswith("%"):
                    out.add(v / 100.0)
    return out


def _traced(value: float, decimals: int, allowed: set[float]) -> bool:
    """叙述值是否有据：精确相等，或是对某个台账值的正确四舍五入。"""
    if value in allowed:
        return True
    for a in allowed:
        if round(a, decimals) == round(value, decimals):
            return True
    return False


def _is_list_marker(text: str, start: int, end: int) -> bool:
    """Markdown 有序列表 / 标题序号（行首的 "1." "2)" ）不算统计量。"""
    line_start = text.rfind("\n", 0, start) + 1
    prefix = text[line_start:start].strip()
    if prefix and prefix not in {"#", "##", "###", "####", "-", "*", ">", "**"}:
        return False
    tail = text[end:end + 2]
    return tail.startswith(". ") or tail.startswith(") ") or tail == ".\n"


def _is_cross_reference(text: str, start: int, end: int) -> bool:
    """「见 1.2 节」「第 3 章」「表 2」里的数字是编号，不参与溯源。"""
    before = text[max(0, start - 4):start]
    after = text[end:end + 4]
    return bool(_REF_PREFIX.search(before) or _REF_SUFFIX.match(after))


def _snippet(text: str, start: int, end: int, span: int = 24) -> str:
    left = max(0, start - span)
    right = min(len(text), end + span)
    return text[left:right].replace("\n", " ").strip()


def check_claims(text: str, *ledgers: str,
                 allowed_refs: Iterable[str] | None = None) -> dict[str, Any]:
    """回查叙述段里的数字与引用编号。

    ledgers      —— 本次提供给模型的全部材料（规则摘要、论文摘录、工具证据、
                    统计量 JSON…）。数字必须能在其中找到。
    allowed_refs —— 本次真实存在的编号集合，如 {"C001","S002","P003","T001"}；
                    传 None 表示不校验编号。

    返回 dict：
        ok                  是否全部有据
        numbers_checked     参与校验的数字个数
        unsupported_numbers [{value, snippet}]（未找到出处的数字）
        refs_checked        参与校验的引用编号个数
        unknown_refs        [编号]（本次材料里不存在的编号）
    """
    text = text or ""
    allowed = _allowed_numbers(ledgers) | _CONVENTIONAL
    unsupported: list[dict[str, str]] = []
    checked = 0

    for m in _NUM_RE.finditer(text):
        raw = m.group(0)
        start, end = m.span()
        if _is_list_marker(text, start, end) or _is_cross_reference(text, start, end):
            continue
        value = _canon(raw)
        if value is None:
            continue
        # 年份不校验
        if "." not in raw and "e" not in raw.lower() and not raw.endswith("%") \
                and _YEAR_LO <= value <= _YEAR_HI:
            continue
        # 整数只有在统计语境里才算统计量（"3 个方面" 不是）
        if "." not in raw and "e" not in raw.lower() and not raw.endswith("%"):
            window = text[max(0, start - 8):min(len(text), end + 8)]
            if not _STAT_CONTEXT.search(window):
                continue
        checked += 1
        decimals = _decimals(raw)
        candidates = [(value, decimals)]
        # 叙述写「62%」而台账写「0.62」时按小数认；小数位要跟着 +2，
        # 否则 0.73 与 0.62 都被 round 到 1.0 而假性有据。
        if raw.endswith("%"):
            candidates.append((value / 100.0, decimals + 2))
        if not any(_traced(v, d, allowed) for v, d in candidates):
            unsupported.append({"value": raw,
                                "snippet": _snippet(text, start, end)})

    unknown_refs: list[str] = []
    refs_checked = 0
    if allowed_refs is not None:
        known = set(allowed_refs)
        for m in REF_RE.finditer(text):
            ref = f"{m.group(1)}{int(m.group(2)):03d}"
            refs_checked += 1
            if ref not in known:
                unknown_refs.append(ref)

    return {
        "ok": not unsupported and not unknown_refs,
        "numbers_checked": checked,
        "unsupported_numbers": unsupported,
        "refs_checked": refs_checked,
        "unknown_refs": sorted(set(unknown_refs)),
    }


def ledger_refs(*ledgers: str) -> set[str]:
    """从材料里抽出真实存在的引用编号（摘要行、工具记录、摘录列表）。"""
    out: set[str] = set()
    for text in ledgers:
        if not text:
            continue
        for m in REF_RE.finditer(text):
            out.add(f"{m.group(1)}{int(m.group(2)):03d}")
    return out


def render_markdown(result: dict[str, Any]) -> str:
    """把校验结果渲染成报告里的一段本地提示；全部有据时返回空串。

    措辞固定为「待验证 / 请核对」——这是红线②：本工具永不判定造假。
    """
    if result.get("ok"):
        return ""
    lines = ["\n\n#### 未溯源主张（待验证）\n",
             "以下内容在本次提供给 AI 的材料里找不到出处，**请自行核对**；"
             "本工具只提示「需要核对」，不判定对错，也不判定造假。\n"]
    refs = result.get("unknown_refs") or []
    if refs:
        lines.append("- 引用了本次不存在的证据编号：" + "、".join(refs))
    for item in (result.get("unsupported_numbers") or [])[:MAX_LISTED]:
        lines.append(f"- 数字 `{item['value']}` 未在本地材料中找到：…{item['snippet']}…")
    total = len(result.get("unsupported_numbers") or [])
    if total > MAX_LISTED:
        lines.append(f"- 另有 {total - MAX_LISTED} 条未列出（完整清单见审计记录）")
    return "\n".join(lines) + "\n"
