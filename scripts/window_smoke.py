# -*- coding: utf-8 -*-
"""Start the packaged Windows app and verify that its native window loaded.

The desktop host writes ZL_WINDOW_RESULT only after its WebView has rendered
the application and its desktop command bridge is ready. This test does not
rely on an open browser or on an HTTP /health response alone.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("ZHILUN_E2E_EXE") or ROOT / "dist" / "智论助手.exe").resolve()
sys.path.insert(0, str(ROOT))
from version import APP_VERSION


def verify_result(path: Path) -> tuple[bool, str]:
    if not path.is_file():
        return False, "窗口未写入就绪结果"
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        return False, f"窗口结果无法读取：{type(exc).__name__}"
    if not isinstance(result, dict) or result.get("ok") is not True:
        return False, f"窗口未确认就绪：{result!r}"
    if result.get("version") != APP_VERSION:
        return False, f"窗口版本不符：{result.get('version')!r} != {APP_VERSION!r}"
    duration = result.get("ready_ms")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration < 0:
        return False, f"无效的窗口就绪耗时：{duration!r}"
    return True, f"窗口加载完成，版本 {APP_VERSION}，耗时 {duration:g} ms"


def stop_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=15, check=False)
    else:
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def main() -> int:
    if os.name != "nt":
        print("[FAIL] 原生窗口检查仅支持 Windows")
        return 2
    if not EXE.is_file():
        print(f"[FAIL] 未找到新构建的程序：{EXE}")
        return 2

    with tempfile.TemporaryDirectory(prefix="zhilun-window-smoke-") as temp:
        result = Path(temp) / "window-result.json"
        console = Path(temp) / "console.log"
        env = dict(os.environ, ZL_WINDOW_SMOKE="1", ZL_WINDOW_RESULT=str(result),
                   ZL_NO_BROWSER="1", ZL_NO_UPDATE_CHECK="1",
                   PYTHONIOENCODING="utf-8")
        args = [str(EXE)]
        if "--import-csv" in sys.argv:
            sample = Path(temp) / "示例 成绩.csv"
            sample.write_text("组别,成绩\n" + "".join(
                f"{i % 2},{61+i}\n" for i in range(32)), encoding="utf-8-sig")
            args.append(str(sample))
        with console.open("wb") as output:
            proc = subprocess.Popen(args, cwd=str(ROOT), env=env,
                                    stdin=subprocess.DEVNULL, stdout=output,
                                    stderr=subprocess.STDOUT)
            try:
                code = proc.wait(timeout=180)
            except subprocess.TimeoutExpired:
                print("[FAIL] 原生窗口 180 秒内未完成加载检查")
                stop_tree(proc)
                code = -1
            finally:
                stop_tree(proc)
        ok, detail = verify_result(result)
        if code == 0 and ok:
            print(f"[PASS] {detail}")
            return 0
        print(f"[FAIL] 原生窗口检查失败，进程退出码 {code}。{detail}")
        if console.exists():
            print(console.read_bytes()[-8192:].decode("utf-8", "replace"))
        return 1


if __name__ == "__main__":
    sys.exit(main())
