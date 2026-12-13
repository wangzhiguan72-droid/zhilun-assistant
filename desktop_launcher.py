"""Windows desktop entry point. Each window owns a private loopback server."""
import contextlib
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from version import APP_TITLE, APP_VERSION

OPENABLE_EXT = {".csv", ".xlsx", ".xls"}
ROOT = Path(__file__).resolve().parent
FROZEN = getattr(sys, "frozen", False)
WINDOW = ROOT / ("window" if FROZEN else "build/window") / "DeskHost.exe"

# 两个源都跟随公开的正式 Release。main 可以领先于可下载的 Windows 构建。
_REPO_SLUG = "wangzhiguan72-droid/zhilun-assistant"
_UPDATE_RELEASES_URL = f"https://github.com/{_REPO_SLUG}/releases"
_UPDATE_SOURCES = (
    (f"https://api.github.com/repos/{_REPO_SLUG}/releases/latest", "release_api"),
    (f"{_UPDATE_RELEASES_URL}/latest/download/version.json", "manifest"),
)


def _parse_version(s: str) -> tuple[int, ...]:
    """'v2.55' → (2, 55)；解析不了就返回 () 表示不比。"""
    m = re.match(r"^v?(\d+(?:\.\d+)*)$", (s or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _local_version() -> str:
    return APP_TITLE.split()[-1]


def _fetch_remote_version(sources=None, timeout: float = 2.0) -> str | None:
    for url, kind in _UPDATE_SOURCES if sources is None else sources:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "zhilun-launcher"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(65536))
            if not isinstance(data, dict):
                continue
            if kind == "release_api":
                if data.get("draft") is not False or data.get("prerelease") is not False:
                    return None
                uploaded = {a["name"] for a in data.get("assets", [])
                            if isinstance(a, dict) and isinstance(a.get("name"), str)
                            and a.get("state") == "uploaded" and type(a.get("size")) is int
                            and a["size"] > 0}
                if not {"Zhilun-Windows.exe", "SHA256SUMS.txt"} <= uploaded:
                    return None
                tag = data.get("tag_name")
            else:
                tag = data.get("version")
            if isinstance(tag, str) and re.fullmatch(r"v[0-9]+(?:\.[0-9]+)*", tag):
                return tag
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            continue
    return None


def check_update_notice() -> str | None:
    """返回一句更新提示；没有新版 / 失败 / 被禁用 → None。绝不抛异常。"""
    if (os.environ.get("ZL_NO_UPDATE_CHECK") or "").strip().lower() in ("1", "true", "yes"):
        return None
    remote = _fetch_remote_version()
    if not remote:
        return None
    local = _local_version()
    rv, lv = _parse_version(remote), _parse_version(local)
    if rv and lv and rv > lv:
        return (f"[更新] 发现新版本 {remote}（当前 {local}）。"
                f"到 {_UPDATE_RELEASES_URL}/tag/{remote} 下载安装包并核对 SHA256。")
    return None


def _print_update_notice_async():
    """后台跑更新检查并打印结果，返回线程对象（便于测试 join）。

    放后台的原因：断网 / 慢网时双源各等 2s 会把启动横幅拖住最多 4s，
    而"发现新版"晚两三秒出现毫无影响。
    """
    def _worker():
        try:
            msg = check_update_notice()
        except Exception:  # noqa: BLE001 —— 双保险，worker 崩了不能带走主程序
            return
        if msg:
            print(msg, flush=True)

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    return t



def dropped_file() -> str | None:
    """拖拽到 exe 图标上的数据文件路径（sys.argv[1]，合法才返回）。"""
    if len(sys.argv) < 2:
        return None
    p = sys.argv[1].strip().strip('"')
    if not p or not Path(p).is_file():
        return None
    if Path(p).suffix.lower() not in OPENABLE_EXT:
        return None
    return str(Path(p).resolve())


class DesktopService:
    """Bind once on a system-selected port. Only the owning window can use it."""

    def __init__(self, token):
        self.token = token
        self.ready = threading.Event()
        self.app = None

    def __call__(self, environ, respond):
        supplied = environ.pop("HTTP_X_ZHILUN_DESKTOP", "")
        # A review link is its own capability. The share route checks that the
        # random token exists and has not expired before reading or annotating.
        review = (environ.get("REQUEST_METHOD") in ("GET", "POST")
                  and re.fullmatch(r"/s/[A-Za-z0-9_-]{12}", environ.get("PATH_INFO", "")))
        if (environ.get("HTTP_HOST") != "127.0.0.1:" + environ["SERVER_PORT"]
                or not (review or secrets.compare_digest(supplied.encode(), self.token.encode()))):
            respond("403 Forbidden", [("Content-Type", "text/plain")])
            return [b"Private desktop session"]
        if not self.ready.wait(90) or self.app is None:
            respond("503 Service Unavailable", [("Content-Type", "text/plain")])
            return [b"Startup failed"]
        return self.app(environ, respond)


def _load_backend():
    config = (Path(sys.executable).parent if FROZEN else ROOT) / ".env"
    if config.is_file():
        from env_loader import load_dotenv
        load_dotenv(str(config))
    # Both NumPy and SciPy can reserve large per-thread work buffers.
    # Set this before importing either library, respecting explicit overrides.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", str(min(4, os.cpu_count() or 1)))
    from app import app
    app.config["ZHILUN_DESKTOP"] = True
    return app


@contextlib.contextmanager
def _window(url, token):
    if not WINDOW.is_file():
        raise RuntimeError("缺少桌面窗口组件，请完整解压安装包。源码运行前请先执行 scripts/build_window.ps1。")
    profile = tempfile.mkdtemp(prefix="Zhilun-")
    try:
        # Model credentials and the path of a dropped paper stay in Python.
        env = {k: v for k, v in os.environ.items()
               if not k.upper().endswith(("_KEY", "_TOKEN", "_SECRET"))
               and not k.upper().startswith(("ZL_", "WEBVIEW2_"))}
        env.update(ZL_WINDOW_URL=url, ZL_WINDOW_TOKEN=token, ZL_WINDOW_TITLE=APP_TITLE,
                   ZL_WINDOW_PROFILE=profile, ZL_WINDOW_SMOKE=os.getenv("ZL_WINDOW_SMOKE", "0"))
        if env["ZL_WINDOW_SMOKE"] == "1" and os.getenv("ZL_WINDOW_CAPTURE"):
            env["ZL_WINDOW_CAPTURE"] = str(Path(os.environ["ZL_WINDOW_CAPTURE"]).resolve())
        proc = subprocess.Popen([str(WINDOW)], cwd=WINDOW.parent, env=env)
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
    finally:
        # WebView2 releases profile handles asynchronously on Windows.
        for _ in range(20):
            try:
                shutil.rmtree(profile)
                break
            except FileNotFoundError:
                break
            except OSError:
                time.sleep(.1)


def run_desktop():
    started = time.monotonic()
    from werkzeug.serving import make_server
    test_token = os.environ.pop("ZL_E2E_TOKEN", "")
    if test_token and not re.fullmatch("[0-9a-f]{64}", test_token):
        raise ValueError("Invalid verification token")
    service = DesktopService(test_token or secrets.token_hex(32))
    server = make_server("127.0.0.1", 5000 if test_token else 0, service, threaded=True)
    url = f"http://127.0.0.1:{server.server_port}/"
    path = dropped_file()
    if path:
        os.environ.update(ZL_DESKTOP_OPEN_FILE=path, ZL_DESKTOP_LOCAL_OPEN="1")
        url += "?localfile=1"
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
    worker.start()
    try:
        # Load native controls and the scientific stack concurrently.
        with (contextlib.nullcontext() if test_token else _window(url, service.token)) as host:
            service.app = _load_backend()
            service.ready.set()
            if test_token:
                worker.join()
                return 0
            rc = host.wait()
            if rc:
                raise RuntimeError(f"桌面窗口未能正常运行（代码 {rc}）。请检查 Microsoft Edge WebView2 运行时。")
            elapsed = round((time.monotonic() - started) * 1000)
            if os.getenv("ZL_WINDOW_SMOKE") == "1" and os.getenv("ZL_WINDOW_RESULT"):
                Path(os.environ["ZL_WINDOW_RESULT"]).write_text(json.dumps({
                    "ok": True, "version": APP_VERSION, "ready_ms": elapsed
                }), encoding="utf-8")
            return 0
    finally:
        service.ready.set()
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)


def main():
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
        elif hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    try:
        return run_desktop()
    except Exception as exc:
        message = f"智论助手启动失败\n{type(exc).__name__}: {exc}"
        print(message, file=sys.stderr)
        if os.name == "nt" and not (os.getenv("ZL_WINDOW_SMOKE") or os.getenv("ZL_NO_BROWSER")):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, APP_TITLE, 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(main())
