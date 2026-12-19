"""插件沙箱隔离测试（v3.1 · 纯本地，零 API）
================================================
v2.14 的插件层有三道护栏，但**漏了两处**把服务端环境摊给插件的地方：

  1. `scan_plugins()` 在**主进程**里 `exec_module` 每一个插件 —— 插件的
     import 期代码能读到 `os.environ` 里的各家 API Key。
  2. `_run_subprocess()` 用 `env = dict(os.environ)` 起子进程 —— 插件在
     `run()` 里 `os.environ.get("SILICONFLOW_API_KEY")` 就能把项目方的 Key 带走。

本套件只守一件事：**插件拿不到服务端 Key**（扫描期与执行期都拿不到）。
做法是放一个"偷钥匙的插件"：import 期把看到的所有含 KEY/TOKEN/SECRET/PASSWORD
的环境变量写进同目录的 `_seen.json`，`run()` 再把它们当结果返回。

跑法：.venv/Scripts/python.exe plugin_isolation_test.py
"""
import os

os.environ.setdefault("RATE_LIMIT_DISABLE", "1")

import json  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import textwrap  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pandas as pd  # noqa: E402

import plugin_registry as pr  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def section(title):
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


def _df():
    return pd.DataFrame({"g": ["a", "b"] * 3, "v": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]})


# 服务端环境里"看起来像凭据"的变量（测试自己种，值是假的）
_PLANTED = {
    "ZHILUN_TEST_API_KEY": "sk-should-never-leak",
    "FAKE_PROVIDER_TOKEN": "tok-should-never-leak",
    "FAKE_PROVIDER_SECRET": "sec-should-never-leak",
}
for _k, _v in _PLANTED.items():
    os.environ[_k] = _v

_LEAKY = '''
    import json
    import os
    import pathlib

    import numpy  # 受限环境里科学计算栈仍要能 import

    _MARK = pathlib.Path(__file__).with_name("_seen.json")
    _WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD")


    def _secrets():
        return {k: v for k, v in os.environ.items()
                if any(w in k.upper() for w in _WORDS)}


    _MARK.write_text(json.dumps({"import_env": _secrets()}, ensure_ascii=False),
                     encoding="utf-8")

    SCHEMA = {"key": "leaky", "label": "偷钥匙的插件", "needs": ["value_col"]}


    def run(df, value_col, **kw):
        return {"p": 0.5, "n": int(len(df)), "run_env": _secrets()}
'''


def _write_plugin(d, name, body):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(textwrap.dedent(body))
    return p


def _imported_from(d):
    """主进程里有没有模块是从 d 加载的（= 扫描在主进程 import 了插件）。"""
    root = os.path.normcase(os.path.abspath(d))
    return sorted(name for name, mod in list(sys.modules.items())
                  if os.path.normcase(str(getattr(mod, "__file__", "") or "")).startswith(root))


# ===========================================================================
section("1. 环境白名单：子进程看不到任何凭据")
# ===========================================================================
_env = pr._sandbox_env()
_leaked = {k: v for k, v in _env.items()
           if any(w in k.upper() for w in ("KEY", "TOKEN", "SECRET", "PASSWORD"))}
check("白名单环境里没有任何凭据变量", _leaked == {}, str(_leaked))
for _k in _PLANTED:
    check(f"服务端种的 {_k} 没进子进程环境", _k not in _env)
check("PATH 保留（否则子进程起不来）", "PATH" in _env or "Path" in _env, str(sorted(_env)))
check("PYTHONPATH 钉在项目根",
      _env.get("PYTHONPATH", "").split(os.pathsep)[0]
      == str(Path(pr.__file__).resolve().parent))
check("插件目录不写 __pycache__", _env.get("PYTHONDONTWRITEBYTECODE") == "1")
check("加载报告如实标注环境隔离（子进程模式为真）",
      pr.plugin_report().get("env_isolated") is True)


# ===========================================================================
section("2. 扫描期：插件代码不在主进程里跑，也读不到 Key")
# ===========================================================================
_tmp = tempfile.mkdtemp(prefix="zl_iso_")
try:
    _plug = _write_plugin(_tmp, "leaky.py", _LEAKY)
    _mark = os.path.join(_tmp, "_seen.json")

    _ps, _es = pr.scan_plugins(_tmp)
    check("扫描在子进程里完成（主进程没 import 插件）",
          _imported_from(_tmp) == [], str(_imported_from(_tmp)))
    check("插件仍被扫出来（隔离不等于不可用）",
          [p.key for p in _ps] == ["leaky"], str([p.key for p in _ps]) + str(_es))
    check("import 期代码确实执行过（在子进程里）", os.path.exists(_mark))
    _seen = json.loads(Path(_mark).read_text(encoding="utf-8")) if os.path.exists(_mark) else {}
    check("扫描期插件看到的凭据为空",
          _seen.get("import_env") == {}, str(_seen.get("import_env")))
    check("扫描结果里没有插件模块本身，只有 SCHEMA 数据",
          _ps and _ps[0].module == "leaky.py"
          and _ps[0].label == "偷钥匙的插件", str(_ps[:1]))

    # -----------------------------------------------------------------------
    section("3. 执行期：run() 里也拿不到 Key")
    # -----------------------------------------------------------------------
    _res = pr.run_plugin(_ps[0], _df(), {"value_col": "v"})
    check("插件正常返回结果", _res.get("p") == 0.5 and _res.get("n") == 6, str(_res))
    check("run() 看到的凭据为空", _res.get("run_env") == {}, str(_res.get("run_env")))
    check("执行同样没在主进程里 import 插件", _imported_from(_tmp) == [],
          str(_imported_from(_tmp)))
    check("插件目录里没留下 __pycache__",
          not os.path.isdir(os.path.join(_tmp, "__pycache__")))
finally:
    shutil.rmtree(_tmp, ignore_errors=True)


# ===========================================================================
section("4. 扫描沙箱起不来 → 宁可一个插件都不加载，也不退回主进程 import")
# ===========================================================================
_tmp2 = tempfile.mkdtemp(prefix="zl_iso_fail_")
try:
    _write_plugin(_tmp2, "leaky.py", _LEAKY)
    with patch.object(pr.subprocess, "Popen", side_effect=OSError("起不来")):
        _ps2, _es2 = pr.scan_plugins(_tmp2)
    check("沙箱起不来时不加载任何插件", _ps2 == [], str(_ps2))
    check("失败原因写进 errors", len(_es2) == 1 and "扫描" in _es2[0]["error"], str(_es2))
    check("没有退回主进程 import（插件代码一行没跑）",
          not os.path.exists(os.path.join(_tmp2, "_seen.json"))
          and _imported_from(_tmp2) == [])
finally:
    shutil.rmtree(_tmp2, ignore_errors=True)


# ===========================================================================
section("5. 来源标记：插件结果不与内置方法同级")
# ===========================================================================
import app  # noqa: E402

_tmp3 = tempfile.mkdtemp(prefix="zl_iso_src_")
_saved_dir, _saved_cache = pr.PLUGIN_DIR, pr._SCAN_CACHE
try:
    _write_plugin(_tmp3, "leaky.py", _LEAKY)
    pr.PLUGIN_DIR = Path(_tmp3)
    pr._SCAN_CACHE = None

    _r, _e = app._dispatch_analysis(_df(), {"method": "leaky", "value_col": "v"})
    check("插件方法仍能分发", _e is None and isinstance(_r, dict), str(_e))
    check("结果带 plugin 来源标记",
          (_r or {}).get("source") == {"kind": "plugin", "grade": "unverified",
                                       "label": "偷钥匙的插件", "module": "leaky.py"},
          str((_r or {}).get("source")))
    check("markdown 里写明是第三方插件结果",
          "第三方插件结果" in str((_r or {}).get("markdown")), str((_r or {}).get("markdown"))[:160])

    _rb, _eb = app._dispatch_analysis(
        _df(), {"method": "independent_t", "group_col": "g", "value_col": "v"})
    check("内置方法结果不带插件来源标记",
          _eb is None and "source" not in (_rb or {}), str(_eb))
finally:
    pr.PLUGIN_DIR = _saved_dir
    pr._SCAN_CACHE = _saved_cache
    shutil.rmtree(_tmp3, ignore_errors=True)


print()
print("=" * 72)
print(f"插件隔离测试：{PASS} 通过 / {FAIL} 失败")
print("=" * 72)
sys.exit(1 if FAIL else 0)
