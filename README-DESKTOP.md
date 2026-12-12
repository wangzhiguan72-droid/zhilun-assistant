# 智论助手 · 桌面端（内测版）

> 单文件 exe，双击即用，**无需安装 Python**。仅本机内测使用。

桌面端在后台查询正式 Release。发现新版时，启动器会显示对应标签的下载页。断网仍可启动，设置环境变量 `ZL_NO_UPDATE_CHECK=1` 可以关闭检查。参赛交付版本以当次材料包的 SHA256 识别。

## 一、快速开始

1. 双击 `dist/智论助手.exe`
2. 控制台窗口出现后，浏览器会自动打开 `http://127.0.0.1:5000`
3. **退出走右下角托盘图标**（右键 → 退出）；没看到托盘图标时，关闭控制台窗口也可停止服务

**注意**：控制台窗口是后端服务本体，用托盘期间请**最小化**它，不要点 ×。

> 🆕 **拖拽启动**：把 `.csv / .xlsx` 数据文件直接拖到 `智论助手.exe` 图标上，
> 应用打开后自动加载该文件并立刻出「数据体检」报告。

## 二、它做了什么

启动器（`desktop_launcher.py`）在同一个进程里：

1. 检测 5000 端口
   - 如果已有本应用在跑 → 直接打开浏览器复用，不重复启动
   - 如果被别的程序占用 → 自动顺延到 5001、5002… 并提示实际地址
2. 拉起 Flask 后端（`app.py`）
3. 延迟 2 秒自动打开浏览器

四个页面功能都在：

- **📊 数据分析**：12种内置统计方法（T检验、ANOVA、相关、卡方、配对T、Mann-Whitney、Wilcoxon、线性回归、Logistic、Cronbach's α、双因素ANOVA、重复测量ANOVA），以及插件扩展方法如TOST等价性检验；上传后本地数据体检、生成图表并可导出结果。
- **🔍 论文排查**：上传论文 + 数据 → 识别方法/统计量/变量 → 逐项比对（含 docx **表格交叉核查**、GRIM/GRIMMER 取证）→ **写作模板化自查**（无需数据）→ 协作审阅分享链接 → 可导出 Word
- **🧭 论文副驾驶**：六阶段流水线（调研→综述→设计→分析→核查→撰写）+ 证据约束写作 + 可选 LLM 润色
- **托盘常驻**：右下角图标，双击打开页面、右键退出；pystray 未安装时自动退回控制台模式

## 三、重新打包

要复现 Windows 发布环境，请在独立的干净源码目录使用 **64 位 Python 3.12.10**。保留日常开发用的虚拟环境和已有的 `dist` 产物。先确认 `python --version`，再依次执行以下命令。

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-windows-build.txt
.venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe build_desktop.py
.venv/Scripts/python.exe scripts/regress_run.py --public-fixtures
```

产物在 `dist/智论助手.exe`。发布依赖清单包含通用的 `requirements.txt`，并固定 Windows 打包工具、运行库和间接依赖版本。升级时从全新虚拟环境重新导出版本清单，保留第一行依赖引用，并复跑打包和公开数据回归。

### 正式发布与下载校验

推送到 `main` 或在 Actions 手动运行 **Verified Windows release** 时，任务只构建和验证，不创建或修改 Release。回归失败时，在该次运行的 Artifacts 中打开 `windows-diagnostics-*`，先查 `_tmp_reg.txt` 定位套件，再看 `_regress_*.log`。exe 检查失败时会记录启动退出码或健康检查超时，以及控制台末尾输出。诊断附件保留 7 天。

维护者推送与 `version.py` 中 `APP_VERSION` 一致的版本标签后，Windows 发布任务会重新构建，运行公开数据回归，并从启动后的 exe 页面核对版本。公开环境用合成 PDF 验证论文上传和文本提取，两套依赖本机版权论文的回放仍由本地全量回归执行。通过后，任务向草稿上传安装包、校验文件和版本清单，再下载这三个附件逐一对比 SHA256。全部一致才公开。上传中断可以重新运行该标签的任务，已公开的同标签版本受到保护。[发布工作流](.github/workflows/release.yml)

用户可在对应 Release 下载 `Zhilun-Windows.exe` 和 `SHA256SUMS.txt`，在下载目录运行下面的命令，对照两者的哈希值。

```powershell
Get-FileHash -Algorithm SHA256 .\Zhilun-Windows.exe
Get-Content .\SHA256SUMS.txt
```

| 文件 | 作用 |
| --- | --- |
| `build_desktop.py` | 一键打包入口（含打包前预检） |
| `desktop.spec` | PyInstaller 配置（资源清单 + 隐藏导入） |
| `desktop_launcher.py` | 桌面启动器（端口检测 + 拉起 Flask + 开浏览器） |
| `make_icon.py` | 生成 `assets/icon.ico` / `icon.png` |
| `scripts/exe_e2e.py` | **打包后**的功能验证（启动 exe 跑完整链路） |
| `scripts/regress_run.py` | 全量回归入口（单元测试 + 上面这项，已收编） |

### ⚠️ 打包前预检（必须理解这一条）

**新增任何模块后，必须回 `desktop.spec` 的 `datas` 列表补一行。**

漏掉的后果不是"少个功能"，而是**双击直接闪退** —— ImportError 发生在 Flask 启动之前，
用户只看到窗口一闪，自己完全查不出原因。

> **真实事故**：2026-09-11 那次打包漏了 `datacheck` / `table_check` / `grimmer` /
> `access_guard` / `paper_writer` / `defense_pack` / `security_guard` / `cross_platform` /
> `methods_registry` / `tone_guide` 等十余个模块，产出的 93.9MB exe 是**完全不可用的**。
> 当时没有人跑过一次，所以没人发现。

所以 `build_desktop.py` 现在会**先做静态预检**：解析入口可达的全部本地 import
（含函数内的延迟 import），与 spec 的 `datas` 求差集，缺任何一项就**退出码 2 并列出清单**，
不浪费 2–3 分钟做一次注定失败的构建。

```bash
# 预检失败的样子
[预检失败] desktop.spec 的 datas 清单缺少以下本地模块：
    - datacheck                   (被 audit.py 引用)
  修法：打开 desktop.spec，在 datas 列表里补上对应条目
```

紧急情况下可用 `--no-preflight` 跳过（不推荐）。

### 打包后请跑一次功能验证

构建成功 ≠ 功能可用（预检只保证"模块都进去了"）。`scripts/exe_e2e.py` 会**真的启动 exe**，
走完 12 步完整链路再关掉：

```bash
# 单独跑
.venv/Scripts/python.exe scripts/exe_e2e.py

# 或走统一回归入口，包含本地论文夹具
.venv/Scripts/python.exe scripts/regress_run.py
```

覆盖：启动就绪 → 首页 → 上传 → 数据体检 → 清洗副本 → T 检验 → 方法知识图谱
→ 论文核查（含表格交叉核查）→ 流水线阶段 → 答辩准备包 → 示例数据 → 门禁零干扰。

确认输出包含 `exe 端到端` 的汇总、通过数大于零且失败数为零。检查会逐字节比对关键前端资源，也会用合成参考文献核对 DOI 查重所需的条目编号和原文。

> `scripts/regress_run.py` 默认已经把 exe 验证包含在内。
> 改完普通代码想快点跑，加 `--fast` 跳过；只验打包链路用 `--only exe`。


## 四、LLM 功能说明

数据分析的「AI 深度解读」需要 API Key（环境变量）：

```
ZHIPU_API_KEY / DASHSCOPE_API_KEY / DEEPSEEK_API_KEY / SILICONFLOW_API_KEY / KIMI_API_KEY / MIMO_API_KEY
```
（共 7 家平台；也可以在页面右上角「⚙️ 模型设置」里填自己的 Key，只存本机浏览器。）

没有 Key 时会**静默降级**为规则化输出，其余功能不受影响。
（结果缓存命中时甚至完全不需要 Key。）

> 桌面版目前读取系统环境变量；如需在 exe 内配置 Key，可在启动器里补一个设置界面（后续迭代）。

## 五、为什么不用 Tauri

最初计划用 Tauri（包体 5–10 MB）。但 Tauri 需要 MSVC 编译工具链，本机
Visual Studio Build Tools 安装失败，Rust 的 GNU 工具链又缺 `dlltool`，
导致构建卡住。

PyInstaller 方案包体 94.6 MB，但**零额外依赖、构建稳定**，对「本机内测」场景
完全够用。

## 六、当前版本状态

| 项 | 值 |
| --- | --- |
| 产物 | `dist/智论助手.exe` |
| 体积 | 约 95 MB（单文件，免装 Python） |
| 版本 | 以根目录 `version.py` 为准（单一真源；页面角标与启动器横幅同源） |
| 构建校验 | `python build_desktop.py` → 预检通过 + rc=0 |
| **功能验证** | **`python scripts/regress_run.py` → 25 项全绿（24 单元测试 + exe 12 步）** |
| 打包模块 | 以 `build_desktop.py` 预检为准（预检 rc=0 = 全部就位） |

exe 已验证可用路由：`/` · `/health` · `/api/upload` · `/api/datacheck` ·
`/api/datacheck/fix` · `/api/analyze` · `/api/methods_graph` · `/api/check_paper` ·
`/api/copilot/phases` · `/api/defense_pack` · `/api/sample/*` · `/unlock` · `/logout`

## 七、已知问题

- 首次启动解压到临时目录，约需 5–10 秒才打开浏览器，属正常
- 未做代码签名，Windows SmartScreen 可能提示「未知发布者」，选择「仍要运行」
- 端口 5000 若被占用会自动顺延，请以控制台打印的地址为准
- **exe 是 Windows 专用的**：同学得用 Windows。Mac / Linux 用户请走
  `python app.py` 本地跑——本软件**没有公网在线版**，「浏览器版」同样是
  各跑各的本机服务，不存在一个可以转发的网页链接

## 八、发给同学怎么发

exe 单文件 94.6 MB，微信/QQ 传文件都行（超过 100MB 才需要压缩）。

**建议一并说明**：
1. 双击后**不要关黑色控制台窗口**，它就是服务本体
2. 若 Windows 弹「未知发布者」→ 点「更多信息」→「仍要运行」
3. 首次打开慢 5–10 秒是正常的（在解压）
4. 数据不出本机 —— 不上传服务器，分析完全地跑在这台电脑上

> 嫌 94.6 MB 太大？让同学从 GitHub 拉源码 `python app.py` 本机跑（要先装
> Python），同样是浏览器打开本机界面，只是省掉了 94.6 MB 的传输。
> 两条腿走路的取舍见 `部署上手指南.md` §12。

