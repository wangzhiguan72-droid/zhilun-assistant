"""统一 AI 调用审计日志（v3.1）

为什么需要
----------
模型叙述段以前只有「非空」这一道检查，出报告、进共享缓存都没有留痕。
一旦下游质疑「这个结论是哪次调用、哪个模型、凭什么数字得出的」，只能靠
回忆。事后追责不可靠，所以把**每次 AI 调用的元数据**落成一条 JSONL：
模型、usage、输入指纹、输出 claim 表。

红线③（用户数据全内存）怎么守
----------------------------
日志只写元数据，**绝不写论文正文、原始数据行、模型叙述原文**：
    - 输入只留 sha256 指纹（不可逆，且截断到 32 位）；
    - claim 表只留计数 + 未溯源数字的字面值 + 不存在的引用编号，
      不留 claim_check 的 snippet（那是论文原文片段）；
    - 错误信息过 secrets_guard 擦除后再截断。
字段走白名单：不在白名单里的键直接丢弃，防止调用方误传正文进来。

开关
----
    ZHILUN_AUDIT_LOG=0|off|false|no   关闭（默认开启）
    ZHILUN_AUDIT_LOG_PATH=<文件路径>   改落盘位置（默认 <程序目录>/.audit_log/ai_calls.jsonl）

任何写入失败都静默返回 False——审计不能拖垮主流程。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

ENV_SWITCH = "ZHILUN_AUDIT_LOG"
ENV_PATH = "ZHILUN_AUDIT_LOG_PATH"
DIR_NAME = ".audit_log"
FILE_NAME = "ai_calls.jsonl"

MAX_TEXT = 200
MAX_ITEMS = 20

_LOCK = threading.Lock()
_OFF = {"0", "off", "false", "no"}


def enabled() -> bool:
    return os.environ.get(ENV_SWITCH, "1").strip().lower() not in _OFF


def log_path() -> Path:
    raw = (os.environ.get(ENV_PATH) or "").strip()
    if raw:
        return Path(raw)
    base = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent)
    return base / DIR_NAME / FILE_NAME


def fingerprint(*parts: object) -> str:
    """输入指纹：只留不可逆的 sha256 前 32 位，输入内容本身不进日志。"""
    digest = hashlib.sha256()
    for part in parts:
        digest.update(str(part).encode("utf-8", "replace"))
        digest.update(b"\x1f")
    return digest.hexdigest()[:32]


def _redact(text: str) -> str:
    try:
        from agents.secrets_guard import redact
        return redact(text)
    except Exception:  # noqa: BLE001 - 擦除层不可用时宁可丢弃错误详情
        return ""


def _short(value: object, limit: int = MAX_TEXT) -> str:
    text = str(value or "").replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _claims_row(claims: object) -> dict[str, Any] | None:
    """claim 表只留可核对的元数据：计数 + 无据数字的字面值 + 不存在的编号。"""
    if not isinstance(claims, dict):
        return None
    unsupported = claims.get("unsupported_numbers") or []
    refs = claims.get("unknown_refs") or []
    return {
        "ok": bool(claims.get("ok")),
        "numbers_checked": _int(claims.get("numbers_checked")) or 0,
        "refs_checked": _int(claims.get("refs_checked")) or 0,
        "unsupported_total": len(unsupported),
        "unsupported_values": [_short(item.get("value"), 40)
                               for item in unsupported[:MAX_ITEMS]
                               if isinstance(item, dict)],
        "unknown_refs": [_short(ref, 16) for ref in list(refs)[:MAX_ITEMS]],
    }


def _scope() -> str:
    """当前请求的缓存域指纹（BYOK 身份）；拿不到就留空。"""
    try:
        from agents import get_router
        return get_router().cache_scope()
    except Exception:  # noqa: BLE001
        return ""


def record_call(task: str, meta: dict[str, Any] | None, *,
                error: str | None = None, inputs: tuple = ()) -> bool:
    """把一次 AI 调用记成一行。meta 直接取各模块的返回 meta。"""
    meta = meta if isinstance(meta, dict) else {}
    return record({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "task": task,
        "model": meta.get("model"),
        "scope": _scope(),
        "cached": bool(meta.get("cached")),
        "input_tokens": meta.get("input_tokens"),
        "output_tokens": meta.get("output_tokens"),
        "cost_estimate": meta.get("cost_estimate"),
        "input_fingerprint": fingerprint(*inputs),
        "claims": meta.get("claims"),
        "outcome": "error" if error else "ok",
        "error": error or "",
    })


def record(event: dict[str, Any]) -> bool:
    """追加一条审计记录：白名单字段 + 截断 + 擦除 + JSONL。任何异常都吞掉。"""
    if not enabled():
        return False
    try:
        cost = event.get("cost_estimate")
        row = {
            "ts": _short(event.get("ts"), 40),
            "task": _short(event.get("task"), 40),
            "model": _short(event.get("model"), 80),
            "scope": _short(event.get("scope"), 32),
            "cached": bool(event.get("cached")),
            "input_tokens": _int(event.get("input_tokens")),
            "output_tokens": _int(event.get("output_tokens")),
            "cost_estimate": cost if isinstance(cost, (int, float)) else None,
            "input_fingerprint": _short(event.get("input_fingerprint"), 64),
            "claims": _claims_row(event.get("claims")),
            "outcome": _short(event.get("outcome"), 16),
            "error": _short(_redact(str(event.get("error") or ""))),
        }
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(row, ensure_ascii=False, sort_keys=True)
        with _LOCK:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return True
    except Exception:  # noqa: BLE001 - 审计失败不许影响主流程
        return False
