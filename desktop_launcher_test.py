"""Desktop session isolation, lifecycle and release discovery."""
from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import desktop_launcher as dl  # noqa: E402

PASS = 0
FAIL = 0
_LINES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        _LINES.append(f"  [PASS] {name}")
    else:
        FAIL += 1
        _LINES.append(f"  [FAIL] {name}" + (f"  {detail}" if detail else ""))


def section(title: str) -> None:
    _LINES.append("")
    _LINES.append("=" * 72)
    _LINES.append(title)
    _LINES.append("=" * 72)


# ---------------------------------------------------------------------------
# 本机 stub 服务
# ---------------------------------------------------------------------------
def make_server(payload: bytes, status: int = 200, sleep: float = 0.0):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if sleep:
                time.sleep(sleep)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


def j(body: dict) -> bytes:
    return json.dumps(body).encode("utf-8")


# ---------------------------------------------------------------------------

from unittest.mock import patch
import tempfile
from pathlib import Path
import urllib.request
import urllib.error

section("1. 桌面会话隔离与窗口生命周期")
with patch.dict(os.environ), patch.object(dl, "ROOT", Path("missing")), patch.object(
        dl, "FROZEN", False), patch.dict(sys.modules, {"app": types.SimpleNamespace(
            app=types.SimpleNamespace(config={}))}), patch.object(os, "cpu_count", return_value=16):
    os.environ.pop("OPENBLAS_NUM_THREADS", None)
    dl._load_backend()
    check("桌面端限制默认计算线程", os.getenv("OPENBLAS_NUM_THREADS") == "4")
    os.environ["OPENBLAS_NUM_THREADS"] = "6"
    dl._load_backend()
    check("保留用户指定计算线程数", os.getenv("OPENBLAS_NUM_THREADS") == "6")
opened = []
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def request(url, token="", host=None):
    headers = {"X-Zhilun-Desktop": token}
    if host:
        headers["Host"] = host
    try:
        with client.open(urllib.request.Request(url, headers=headers), timeout=3) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def backend(env, respond):
    check("窗口令牌不传给业务路由", "HTTP_X_ZHILUN_DESKTOP" not in env)
    respond("200 OK", [("Content-Type", "text/plain")])
    return [b"desktop"]


@contextlib.contextmanager
def fake_window(url, token):
    opened.append((url, token))
    check("回环地址不含令牌", url.startswith("http://127.0.0.1:") and token not in url)
    def wait():
        check("普通浏览器不能访问", request(url)[0] == 403)
        share = url.split("?")[0] + "s/abcDEF1234_-"
        check("持有审阅链接可在本机打开报告", request(share)[0] == 200)
        check("审阅链接不能访问列表", request(url.split("?")[0] + "api/review/list")[0] == 403)
        check("不放行审阅链接下的任意路径", request(share + "/other")[0] == 403)
        check("不放行短审阅码", request(url.split("?")[0] + "s/abc")[0] == 403)
        check("其他会话不能访问", request(url, "x" * 64)[0] == 403)
        check("拒绝不同主机", request(url, token, "localhost:1234")[0] == 403)
        check("窗口请求正常", request(url, token) == (200, b"desktop"))
        return 0
    yield types.SimpleNamespace(wait=wait)


with patch.dict(os.environ, {"ZL_E2E_TOKEN":"", "ZL_WINDOW_SMOKE":"0"}), patch.object(
        dl, "_load_backend", return_value=backend), patch.object(dl, "_window", fake_window):
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "中文数据.csv"
        file.write_text("x", encoding="utf-8")
        with patch.object(sys, "argv", ["app", str(file)]):
            check("启动窗口并正常结束", dl.run_desktop() == 0)
            check("拖入的数据文件只经进程环境传递", opened[0][0].endswith("/?localfile=1")
                  and os.environ["ZL_DESKTOP_OPEN_FILE"] == str(file.resolve()))
        with patch.object(sys, "argv", ["app", "missing.csv"]):
            check("无效文件不触发拖入", dl.dropped_file() is None)
            check("再次启动成功", dl.run_desktop() == 0)
    check("不同窗口的令牌独立", opened[0][1] != opened[1][1])
    try:
        request(*opened[-1])
        check("退出后释放监听端口", False)
    except urllib.error.URLError:
        check("退出后释放监听端口", True)

with patch.object(dl, "WINDOW", Path(__file__)), patch.dict(os.environ, {"API_KEY":"dummy"}), patch.object(
        dl.subprocess, "Popen") as start:
    with dl._window("http://127.0.0.1:5555/", "t" * 64):
        child = start.call_args.kwargs["env"]
        profile = Path(child["ZL_WINDOW_PROFILE"])
        check("临时配置目录存在", profile.is_dir())
        check("凭据不传给窗口", "API_KEY" not in child)
    check("退出时清理临时配置", not profile.exists())

probe = subprocess.run(
    [sys.executable, "-c", "import desktop_launcher as d; "
     "d.run_desktop=lambda:print('中文启动'); d.main()"],
    cwd=os.path.dirname(os.path.abspath(__file__)),
    env=dict(os.environ, PYTHONIOENCODING="cp1252:strict", ZL_NO_UPDATE_CHECK="1"),
    capture_output=True, timeout=20)
check("cp1252 管道可读取 UTF-8 启动信息",
      probe.returncode == 0 and "中文启动".encode() in probe.stdout, repr(probe.stderr[-240:]))
# 只认可已经发布并附带可用产物的版本。使用本地 HTTP 服务跑实际解析。
section("2. 已发布版本更新提示")
check("版本号按数字比较", dl._parse_version("v2.55.1") == (2, 55, 1))
check("非法版本不参与比较", dl._parse_version("beta") == ())

tag = "v9.99"
assets = [{"name": name, "state": "uploaded", "size": 128}
          for name in ("Zhilun-Windows.exe", "SHA256SUMS.txt")]
published = {"tag_name": tag, "draft": False, "prerelease": False, "assets": assets}
saved_sources = dl._UPDATE_SOURCES
check("主源和备用源都是正式发布入口", saved_sources == (
    ("https://api.github.com/repos/wangzhiguan72-droid/zhilun-assistant/releases/latest", "release_api"),
    ("https://github.com/wangzhiguan72-droid/zhilun-assistant/releases/latest/download/version.json",
     "manifest"),
))


# Users may have disabled startup checks. Exercise the enabled path first,
# then explicitly verify the disabled path below.
enabled_updates = patch.dict(os.environ, {"ZL_NO_UPDATE_CHECK": "0"})
enabled_updates.start()

def check_notice(payload, kind="release_api", status=200):
    srv, port = make_server(payload, status=status)
    try:
        with patch.object(dl, "_UPDATE_SOURCES", [(f"http://127.0.0.1:{port}/release", kind)]):
            return dl.check_update_notice()
    finally:
        srv.shutdown()
        srv.server_close()


note = check_notice(j(published))
check("新版本指向对应标签", bool(note and f"/releases/tag/{tag}" in note), str(note))
for label, changes in [
        ("草稿", {"draft": True}), ("预发布", {"prerelease": True}),
        ("无安装包", {"assets": []}), ("缺校验文件", {"assets": assets[:1]}),
        ("未上传成功", {"assets": [assets[0], dict(assets[1], state="new")]}),
        ("空安装包", {"assets": [dict(assets[0], size=0), assets[1]]}),
        ("同版", {"tag_name": dl._local_version()}), ("旧版", {"tag_name": "v0.1"})]:
    check(label + "静默", check_notice(j(dict(published, **changes))) is None)
check("非法清单静默", check_notice(b'APP_VERSION = "v9.99"', "manifest") is None)
check("异常响应静默", check_notice(b"missing", status=404) is None)
srv_api, port_api = make_server(b"rate limit", status=403)
srv_asset, port_asset = make_server(j({"version": tag}))
try:
    sources = [(f"http://127.0.0.1:{port_api}/latest", "release_api"),
               (f"http://127.0.0.1:{port_asset}/version.json", "manifest")]
    with patch.object(dl, "_UPDATE_SOURCES", sources):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            thread = dl._print_update_notice_async()
            thread.join(timeout=10)
        check("API限流后后台读取发行附件", tag in buf.getvalue() and thread.daemon)
finally:
    for server in (srv_api, srv_asset):
        server.shutdown()
        server.server_close()

with patch.dict(os.environ, {"ZL_NO_UPDATE_CHECK": "1"}), patch.object(dl, "_fetch_remote_version") as fetch:
    check("禁用更新时不发请求", dl.check_update_notice() is None and not fetch.called)
enabled_updates.stop()

out_txt = "\n".join(_LINES)
sys.stdout.buffer.write(out_txt.encode("utf-8"))
sys.stdout.buffer.write(
    f"\n\ndesktop_launcher_test: {PASS} 通过 / {FAIL} 失败\n".encode("utf-8"))
sys.exit(1 if FAIL else 0)
