# 智论助手 · Windows 桌面端（v3.0）

**求稳建议使用 [v2.65](https://github.com/wangzhiguan72-droid/zhilun-assistant/releases/tag/v2.65)，想尝试独立桌面窗口可使用 [v3.0](https://github.com/wangzhiguan72-droid/zhilun-assistant/releases/tag/v3.0)。** v3.0 处于过渡阶段。欢迎把功能、速度、界面和兼容性反馈发到 [fanshuoxingkewang@qq.com](mailto:fanshuoxingkewang@qq.com)。请先去除论文、数据和日志中的个人信息。

v3.0 使用 Windows 原生 WinForms 窗口和嵌入式 Microsoft Edge WebView2。双击程序后直接进入桌面窗口，不打开系统浏览器，也不依赖托盘。窗口内仍使用同一套本地 Flask 后端和统计、论文核查能力。

## 使用与退出

打开 [v3.0 下载页](https://github.com/wangzhiguan72-droid/zhilun-assistant/releases/tag/v3.0)，日常使用推荐完整解压 `Zhilun-Desktop.zip`，双击其中的 `Zhilun.exe`。也可下载单文件版 `Zhilun-Windows.exe`。从源码构建时，两种程序的位置如下：

| 产物 | 用法 |
| --- | --- |
| `dist/Zhilun-Desktop/Zhilun.exe` | 快速启动版。分发时保留整个 `Zhilun-Desktop` 文件夹及其中的 `_internal`，不能单独复制 exe。 |
| `dist/智论助手.exe` | 单文件版。适合单文件传递，首次运行需要解包。 |

双击任一 exe 打开独立窗口，关闭窗口即结束本次后端服务。把受支持的数据文件拖到 exe 图标上，仍可在启动后自动加载并进行数据体检。目标机器需要 Windows 和 Microsoft Edge WebView2 Runtime；缺少运行时时窗口会给出错误提示。核心统计、数据体检和规则核查在本机运行，可选 AI 功能仍需要对应模型服务。

桌面启动器在 `127.0.0.1` 上使用系统分配的临时端口，并为每次启动生成私有会话令牌。窗口对本地请求附带令牌，其他本机页面不能直接访问该会话。WebView2 每次使用临时用户配置目录，关闭后清理；在窗口的模型设置中输入的 Key 只保留在这次桌面会话的临时配置内。服务端 Key 仍可通过系统环境变量或 exe 同目录的 `.env` 配置，不打进安装包。

桌面端默认最多使用 4 个 OpenBLAS 计算线程，以减少多核机器上每个窗口的内存开销。已配置的 `OPENBLAS_NUM_THREADS` 优先。

主动生成的协作审阅链接可以在本机浏览器单独打开，访问范围仅限链接对应的报告和批注。关闭原工作窗口后链接失效。向其他设备发送前，请下载离线快照并检查是否包含敏感信息。

## 从源码构建

使用 64 位 Windows 和 Python 3.12.10，在干净的源码目录中安装构建依赖：

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-windows-build.txt
.venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe build_desktop.py
```

`build_desktop.py` 先做资源预检，再自动调用 `scripts/build_window.ps1` 编译 WinForms 宿主，最后通过 PyInstaller 生成两种产物。窗口构建需要 Windows 自带的 .NET Framework 4 x64 编译器；首次构建会下载并校验固定版本的 WebView2 SDK。仅需重新编译窗口宿主时可运行：

```powershell
powershell -NoProfile -NonInteractive -File scripts/build_window.ps1
```

新增本地 Python 模块后，仍需把资源加入 `desktop.spec` 的 `datas`。预检会在打包前报告缺失模块。紧急情况下可用 `--no-preflight` 跳过，但跳过后必须重新验证产物。

## 构建后验证

在 Windows 上针对**刚构建的产物**运行：

```powershell
.venv/Scripts/python.exe scripts/window_smoke.py
.venv/Scripts/python.exe scripts/exe_e2e.py
.venv/Scripts/python.exe scripts/regress_run.py --public-fixtures
```

`window_smoke.py` 真正启动 exe，检查原生窗口中的 WebView2 已加载页面和桌面命令桥；仅有 `/health` 响应不足以通过。`exe_e2e.py` 检查打包程序的功能链路，`regress_run.py` 汇总公开夹具回归。需要单独检查快速启动版时，将 `ZHILUN_E2E_EXE` 指向 `dist/Zhilun-Desktop/Zhilun.exe` 再运行窗口检查。若验证失败，先看进程退出码和脚本打印的窗口/控制台诊断。

v2.65 曾出现 GitHub Windows 构建与本地 Windows 构建测试结果不同；发布的 v2.65 文件已核对为通过本地公开数据回归的那份。v3.0 的新桌面形态须以构建后的窗口检查和公开数据回归结果为准，不能把源码测试通过当成发布验证。

## 开发入口与发布

`python app.py` 仍可在源码目录启动 Flask 开发服务，供开发和调试使用。开发者可在浏览器中访问本机页面，**不是面向用户推荐的 Windows 桌面启动方式**。桌面端应运行上述 exe。

下载和校验以相应 GitHub Release 所附的文件名及 `SHA256SUMS.txt` 为准。维护者可用 `Get-FileHash -Algorithm SHA256 <下载文件>` 与发布的校验值比对。快速启动版须完整解压 ZIP，再运行其中的 `Zhilun.exe`。

| 文件 | 作用 |
| --- | --- |
| `desktop_launcher.py` | 创建私有回环服务、启动原生窗口，并在窗口退出时关闭服务 |
| `native/DesktopHost.cs` | WinForms 与 WebView2 窗口宿主 |
| `scripts/build_window.ps1` | 编译窗口宿主及准备 WebView2 SDK 组件 |
| `desktop.spec` | 两种 PyInstaller 产物和资源清单 |
| `build_desktop.py` | 预检、窗口编译、打包入口 |
| `scripts/window_smoke.py` | 打包后的原生窗口就绪检查 |
| `scripts/exe_e2e.py` / `scripts/regress_run.py` | 功能链路与公开夹具回归 |
