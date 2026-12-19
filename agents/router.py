"""
多 Provider Router（v0.4.1）
============================
按 ROADMAP §5.4 的状态机实现，支持**两个独立平台**：

    硅基流动（SiliconFlow）：
        - deepseek-ai/DeepSeek-V4-Pro     ★★★ 顶级质量（付费，缓存命中 ¥1/M）
        - deepseek-ai/DeepSeek-V4-Flash   ★★☆ 轻量快档
            ⚠️ 官方公告 2026-09-01 起分时段收费（闲时 2-8 点输入 ¥1.5/M，
               忙时 ¥3/M，输出 ¥4.5-9/M），"完全免费"已成历史
        - THUDM/GLM-Z1-9B-0414            ★☆☆ 免费小模型

    智谱 BigModel（bigmodel.cn，GLM 官方入口）：
        - glm-4.7-flash                   ★★☆ **永久免费**，200K 上下文，混合思考 30B/A3B
        - glm-4.7                         ★★★ GLM-4.7 旗舰（付费）

路由表（状态 → 容灾链，顺序 = 优先级）：

    recommend     → zhipu/glm-4.7-flash → sf/glm-z1-9b → dashscope/qwen3.7-flash
                    → maas/qwen-plus-2025-07-28 → mimo/mimo-v2.6-flash
    analyze       → 不调 LLM（Python 算就够了）
    paper_check   → deepseek/deepseek-flash → sf/deepseek-v4-pro
                    → zhipu/glm-4.7-flash → maas/glm-5
                    → kimi/kimi-k2.6（v1.8 长上下文备胎）→ mimo/mimo-v2.6-pro
    write_text    → zhipu/glm-4.7-flash → sf/deepseek-v4-flash
                    → dashscope/qwen3.7-flash → maas/qwen-plus-2025-07-28
                    → mimo/mimo-v2.6-flash（v1.8）

    （maas = 百炼 MaaS 私有工作空间端点，v0.5.4 新增，恒为尾位兜底；
      kimi / mimo = v1.8 新增的两家付费档平台，BYOK 用户自带 Key 即插即用）

档位（v0.5.3，区分免费用户 / 会员）：
    free（默认）：只走 FREE_MODELS 白名单里的零成本模型，付费候选自动跳过
                 （报错串里标注"免费档跳过"）。产品面向免费用户，故为出厂默认。
    pro（会员）  ：不限制，链上所有模型都可用（含 deepseek-* / v4-pro）。
    切换方式：Router(tier="pro") / router.set_tier("pro") / 环境变量 LLM_TIER=pro

懒加载：只有真正调到时才实例化 Agent。

v0.4.1 新增：**运行时容灾 + 429 冷却**
    - 旧版只在"缺 Key"（实例化失败）时走容灾链；运行时 429/5xx 直接抛错退模板
    - 现在：运行时调用失败 → 该 Agent 冷却（默认 60s，429 带 Retry-After
      则按平台说的冷却，封顶 600s）→ 自动试容灾链下一个
      （智谱免费档限 1 并发，429 是常态，这层必须有）
    - 冷却按 (provider, model) 粒度，过期自动恢复

v0.5 新增（FreeLLMAPI 式推广）：
    - deepseek 官方 provider 注册（不在默认链，有 Key 可手动加入容灾链）
    - 多 Key 轮转下沉到 Agent 层：429 先轮 Key，全 Key 限流才轮模型

前缀缓存（v0.4.1 实测验证，见 agents/prompts.py 文档字符串）：
    - 硅基流动透传 DeepSeek 缓存计费，冻结前缀重复调用全量命中（价差 10 倍）
    - 所有 paper_check 调用必须走 agents/prompts.py 的冻结前缀契约

省钱原则（用户核心诉求）：
    - 免费档（默认）只走零成本模型：智谱 glm-4.7-flash / 百炼 qwen3.7-flash / GLM-Z1-9B
    - 付费模型（deepseek-* / V4-Pro）只在会员档（tier=pro）启用
    - 容灾链：首选缺 Key 或运行时失败，自动试下一个，不中断服务
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import os
import threading
import time
from copy import deepcopy
from typing import Any
from urllib.parse import urlparse

from .base import AgentError, BaseAgent
from .custom_agent import CustomAgent
from .deepseek_agent import DeepSeekAgent
from .kimi_agent import KimiAgent
from .maas_agent import MaasAgent
from .mimo_agent import MimoAgent
from .qwen_agent import QwenAgent
from .siliconflow_agent import SiliconFlowAgent
from .zhipu_agent import ZhipuAgent
from .task_policy import parse_task_policy, selected_for


# provider 前缀 → Agent 类（七个平台全部登记）
# 不在 STATE_TO_MODEL 里的平台就是备用：懒加载，不进链就不会实例化，
# 没 Key 零影响
_PROVIDERS = {
    "sf":        SiliconFlowAgent,   # 硅基流动
    "zhipu":     ZhipuAgent,         # 智谱 BigModel（bigmodel.cn）
    "deepseek":  DeepSeekAgent,      # DeepSeek 官方（api.deepseek.com）
    "dashscope": QwenAgent,          # 阿里云百炼（dashscope.aliyuncs.com）
    "maas":      MaasAgent,          # 百炼 MaaS 专属工作空间（私有端点）
    "kimi":      KimiAgent,          # Kimi 开放平台（月之暗面，v1.8）
    "mimo":      MimoAgent,          # 小米 MiMo 开放平台（v1.8）
    "custom":    CustomAgent,        # 自定义 OpenAI 兼容端点（v2.31）
}

# 状态 → 容灾链 [(provider, 模型友好名, 默认温度), ...]
# 列表顺序 = 优先级；第一个失败（缺 Key / 运行时 429 等）自动试下一个
STATE_TO_MODEL: dict[str, list[tuple[str, str, float]]] = {
    "recommend": [
        ("zhipu",     "glm-4.7-flash", 0.5),   # ★★☆ 免费：智谱永久免费，200K，混合思考
        ("sf",        "glm-z1-9b",     0.5),   # ★☆☆ 免费：硅基流动免费档（智谱没 Key 时退回这）
        ("dashscope", "qwen3.7-flash", 0.5),   # ★★☆ 免费：百炼免费额度，缓存实测 92.5%
        ("maas",      "qwen-plus-2025-07-28", 0.5),  # v0.5.4 私有端点尾位兜底
        ("mimo",      "mimo-v2.6-flash", 0.5),  # ★★☆ v1.8 BYOK 尾位：轻量快档
    ],
    "paper_check": [
        # 付费档（会员）优先：deepseek-flash 官方直连，缓存命中价差最大；
        # v4-pro 是付费档备胎。免费档（tier=free）会把这两个跳过，
        # 直接落到下面免费档做基础审计（质量降级但不花钱）。
        ("deepseek", "deepseek-flash", 0.3),
        ("sf",       "deepseek-v4-pro", 0.3),
        ("zhipu",    "glm-4.7-flash",  0.3),   # ★★☆ 免费兜底：审计质量够用的最低成本档
        ("sf",       "glm-z1-9b",      0.3),   # ★☆☆ v2.50 免费备胎：智谱空内容/限时轮转
        ("dashscope", "qwen3.7-flash", 0.3),   # ★★☆ v2.50 免费尾位：百炼免费额度
        ("maas",     "glm-5",          0.3),   # ★★★ v0.5.4 私有端点：GLM 旗舰审计兜底
        ("kimi",     "kimi-k2.6",      0.3),   # ★★★ v1.8 长上下文备胎：整篇论文放得下（BYOK）
        ("mimo",     "mimo-v2.6-pro",  0.3),   # ★★☆ v1.8 质量档备胎（BYOK）
    ],
    # v2.61 风格提示护栏复核：只做「识别」，定性由 style_triage 本地合成。
    # 输入是 ≤200 字摘录 + 现象清单，不走 paper_check 的冻结前缀契约；
    # 温度 0.2 与双臂实验一致。免费档优先——豁免项根本不调模型，成本很低。
    "style_triage": [
        ("zhipu",     "glm-4.7-flash", 0.2),   # ★★☆ 免费：分类够用，200K
        ("sf",        "glm-z1-9b",     0.2),   # ★☆☆ 免费备胎
        ("dashscope", "qwen3.7-flash", 0.2),   # ★★☆ 免费尾位
        ("maas",      "qwen-plus-2025-07-28", 0.2),  # 私有端点兜底
        ("mimo",      "mimo-v2.6-flash", 0.2),  # ★★☆ BYOK 尾位
    ],
    "write_text": [
        ("zhipu",     "glm-4.7-flash",    0.5),  # ★★☆ 免费：长文本生成主力
        ("sf",        "deepseek-v4-flash", 0.5), # ★★☆ 付费档备胎
        ("dashscope", "qwen3.7-flash",    0.5),  # ★★☆ 免费：v0.5.3 尾位兜底（缓存实测 92.5%）
        ("maas",      "qwen-plus-2025-07-28", 0.5),  # ★★★ v0.5.4 私有端点尾位
        ("mimo",      "mimo-v2.6-flash", 0.5),  # ★★☆ v1.8 BYOK 尾位：轻量快档
    ],
    # v1.6 ②审计对话：用户对「一条比对」追问。
    # LLM 只负责**解释**（把已算好的统计量讲成人话），绝不参与计算。
    # 温度略高（0.6）让措辞自然，但输入只有单条 summary，幻觉空间极小。
    "audit_chat": [
        ("zhipu",     "glm-4.7-flash", 0.6),   # ★★☆ 免费：问答足够，200K 上下文
        ("sf",        "glm-z1-9b",     0.6),   # ★☆☆ 免费：备胎
        ("dashscope", "qwen3.7-flash", 0.6),   # ★★☆ 免费：尾位
        ("maas",      "qwen-plus-2025-07-28", 0.6),  # 私有端点兜底
        ("mimo",      "mimo-v2.6-flash", 0.6),  # ★★☆ v1.8 BYOK 尾位：轻量问答
    ],
    # v1.8 Kimi / MiMo 接入原则：
    #   - 两家都是付费档（不进 FREE_MODELS），默认链里排在免费候选之后
    #     作为**尾部备胎**——免费用户零感知，BYOK 用户填了 Key 即插即用；
    #   - set_user_key() 过的平台自动排到链首（用户自己的 Key 优先），
    #     见 _ordered_chain()。
    #
    # v2.9 ④多模态图表核查：读图 + 比对论文结论句。
    # 与其它状态的关键差异：**必须用支持视觉输入的模型**，
    # 所以链上候选都带 V 标识；glm-4.6v-flash 是智谱免费多模态档（首选）。
    "audit_image": [
        ("zhipu",     "glm-4.6v-flash", 0.2),   # ★★☆ 免费：智谱多模态（图片+视频）
        ("maas",      "qwen3-vl-235b-a22b-thinking", 0.2),  # ★★★ 私有端点视觉旗舰兜底
        ("maas",      "qwen3-vl-32b-thinking", 0.2),  # ★★☆ 私有点端视觉中档
        ("mimo",      "mimo-v2.6-flash", 0.2),  # ★★☆ v1.8 BYOK 尾位
    ],
}

# v2.9：多模态状态要求模型**必须支持视觉输入**。容灾链上若混入纯文本模型，
# 图片会被静默忽略、模型凭空描述（比报错更危险——用户以为图被看过了）。
# 这里显式声明"哪些模型能看图"，_get_agent 对本状态做一次能力校验。
VISION_MODELS: frozenset[str] = frozenset({
    "glm-4.6v-flash",
    "qwen3-vl-235b-a22b-thinking",
    "qwen3-vl-32b-thinking",
    "qwen3-vl-30b-a3b-thinking",
    "qwen-vl-plus",
    "qwen-vl-max",
    "gpt-4o", "gpt-4o-mini", "gpt-4-turbo",
    "claude-3-5-sonnet", "claude-3-opus",
    # 小米三档 v2.6（2026-11-17 唯一数字+颜色图实测三档都读对）；
    # 旧 mimo-vl 与整个 v2.5 系列平台已下线，留着只会让容灾链挑到死候选
    "mimo-v2.6-flash", "mimo-v2.6-pro", "mimo-v2.6-pro-ultraspeed",
})

# 需要视觉能力的路由状态（目前只有图表核查）
VISION_REQUIRED_STATES: frozenset[str] = frozenset({"audit_image"})

# ── 模型档位（v0.5.3）────────────────────────────────────────────────────────
# 产品定位：免费用户只享受**零成本模型**，付费模型留给会员。
# 这里用「免费白名单」表达：tier=free 时只允许白名单内的 (provider, model)；
# tier=pro（会员）不限制。用独立集合而不是给链路加第 4 个字段，
# 是为了不破坏 STATE_TO_MODEL 的 3 元组契约（多处测试依赖）。
FREE_MODELS: frozenset[tuple[str, str]] = frozenset({
    ("zhipu",     "glm-4.7-flash"),   # 智谱永久免费
    ("zhipu",     "glm-4.6v-flash"),  # v2.9 智谱免费多模态（④图表核查首选）
    ("sf",        "glm-z1-9b"),       # 硅基流动免费档
    ("dashscope", "qwen3.7-flash"),   # 百炼免费额度
    # v0.5.4：自有 MaaS 端点（成本由项目方承担，对用户是零成本）→ 免费档放行
    ("maas",      "qwen-plus-2025-07-28"),
    ("maas",      "glm-5"),
    ("maas",      "qwen3-vl-235b-a22b-thinking"),  # v2.9 私有端点视觉兜底
    ("maas",      "qwen3-vl-32b-thinking"),
})

TIER_FREE = "free"
TIER_PRO = "pro"
# 出厂默认：面向免费用户，只走零成本模型。会员请求显式设 tier=pro
# （或环境变量 LLM_TIER=pro）。
DEFAULT_TIER = TIER_FREE

# 运行时失败后的默认冷却时长（秒）：429 限流通常几十秒内恢复。
# v0.5：若平台 429 响应头带 Retry-After，优先用它（上限 COOLDOWN_MAX 秒）
COOLDOWN_SECONDS = 60.0
COOLDOWN_MAX = 600.0

# v2.29 付费调用熔断（spend brake）——"账单止损"的可验证实现。
#
# 背景（材料整改项）：文档里一直承诺"模型免费档不代表项目方不付费"，
# 但此前代码里没有任何**按钱数/按次数**的硬停止——一旦把 LLM_TIER 打成
# pro 又把付费 Key 填上，程序就会不限量地调用付费模型，账单失控。
#
# 机制：
#   - 环境变量 LLM_PAID_MAX_CALLS：本次进程内**项目方付费调用**次数上限。
#     计数口径 = 实际发到付费模型（不在 FREE_MODELS 白名单）且用的是
#     项目方 Key（非用户 BYOK）的请求数。BYOK 调用用户自付，不计入。
#   - 默认 0 = 关闭熔断（兼容既有行为）；设为正整数即启用硬上限，
#     超过后付费候选一律跳过（报错串标注"付费熔断"），免费模型不受影响。
#   - 结果缓存命中的请求根本不进 Router.complete() 的调用段，不计数。
#   - 免费模型不走这里——它们没有现金成本，无需熔断。
PAID_MAX_CALLS_ENV = "LLM_PAID_MAX_CALLS"


class Router:
    """多 Provider 状态机 Router（含运行时容灾 + 429 冷却）。

    v0.5.1 新增：BYOK（用户自带 Key）模式
        - 调用 set_user_key(provider, key) 后,该 provider 的所有调用都用用户 Key
        - 用户 Key 只活在当前请求上下文（contextvars），请求结束即销毁
        - 带用户 Key 的 Agent 不进共享缓存（用完即弃，Key 零残留）
    """

    @property
    def _user_keys(self) -> dict[str, str]:
        """当前请求上下文里的用户 Key（只读视图）。

        对外保持 dict 语义（byok_test / kimi_mimo_test 直接断言它），
        但底层是 ContextVar —— 跨请求、跨线程互不可见。
        """
        d = self._user_keys_var.get()
        return d if d is not None else {}

    @property
    def _custom_cfg(self) -> dict | None:
        """当前请求上下文里的自定义供应商配置（只读视图）。"""
        return self._custom_cfg_var.get()

    def __init__(self, tier: str | None = None):
        # v0.5.3 档位：free（默认，免费用户，只走零成本模型）| pro（会员，不限）
        # 可通过构造参数、环境变量 LLM_TIER 或 set_tier() 指定
        self.tier: str = self._normalize_tier(
            tier if tier is not None else os.environ.get("LLM_TIER", DEFAULT_TIER)
        )
        # 已实例化的 Agent，key = (provider, model)
        # 注意: BYOK 模式下不缓存,避免用户 Key 泄露
        self._agents: dict[tuple[str, str], BaseAgent] = {}
        # 每个状态实际用上的 Agent（首次成功后记住，避免每次都重试）
        self._resolved: dict[str, tuple[str, str]] = {}
        # 冷却表：key = (provider, model)，value = 冷却截止时间戳
        self._cooldown_until: dict[tuple[str, str], float] = {}
        # 用户提供的 Key（provider → key），BYOK 模式。
        # ⚠️ 安全关键（v2.25 修复）：必须用 contextvars 按「请求上下文」隔离，
        # 不能用普通实例 dict —— 本 Router 是 get_router() 的进程级单例，
        # 普通 dict 会让用户 A 的 Key 在请求结束后残留，被用户 B 的请求
        # 继续使用（串号 + 盗用 A 的额度；若 A 的是付费 Key 就是真金白银）。
        # ContextVar 让每个请求线程各拿一份，请求结束线程销毁，Key 零残留。
        # 实例属性而非模块级：测试里 new Router() 能得到干净隔离的上下文。
        self._user_keys_var: contextvars.ContextVar[dict[str, str] | None] = \
            contextvars.ContextVar(f"zhilun_user_keys_{id(self)}", default=None)
        # v2.31：自定义供应商配置（base_url + 模型名列表）。与
        # _user_keys 同走 ContextVar——请求级隔离，绝不跨请求残留。
        self._custom_cfg_var: contextvars.ContextVar[dict | None] = \
            contextvars.ContextVar(f"zhilun_custom_cfg_{id(self)}", default=None)
        self._task_policy_var: contextvars.ContextVar[dict | None] = \
            contextvars.ContextVar(f"zhilun_task_policy_{id(self)}", default=None)
        self._last_invocation_var: contextvars.ContextVar[dict | None] = \
            contextvars.ContextVar(f"zhilun_invocation_{id(self)}", default=None)
        # 上一次成功调用的 Agent（v0.5.2：供 llm_enhance 拿 usage 做前缀缓存观测）
        self._last_agent: BaseAgent | None = None
        # 上一次调用的 usage（同上；None = 尚未调用或调用失败）
        self._last_usage: dict[str, Any] | None = None
        # 上一次成功调用的**状态名**（v0.5.2：/api/llm_stats 按状态展示前缀缓存命中率）
        self._last_state: str | None = None
        # 每个状态**上一次真正成功**用过的模型名（v1.1.1：缓存 key 稳定性）
        # 容灾切换会让"当前候选"漂移，用这个记住"实际服务过该状态的是谁"，
        # 让缓存 key 在模型切换前后保持稳定，避免命中率被容灾悄悄打掉。
        self._last_ok_model: dict[str, str] = {}
        # v2.29 付费熔断计数（项目方付费调用次数；BYOK 不计）。线程安全：
        # Flask 默认 threaded=True，多个请求会并发进 complete()。
        self._paid_calls = 0
        self._paid_lock = threading.Lock()

    # ── 付费调用熔断（v2.29）────────────────────────────────────
    @staticmethod
    def _paid_max_calls() -> int:
        """LLM_PAID_MAX_CALLS：进程内项目方付费调用上限。0/非法值 = 不启用。"""
        try:
            return max(0, int(os.environ.get(PAID_MAX_CALLS_ENV, "0") or "0"))
        except ValueError:
            return 0

    def _paid_blocked(self, provider: str, model: str) -> bool:
        """该候选是否被付费熔断拦住。

        口径：只拦「付费模型 + 项目方 Key」。BYOK（用户自带 Key）调用
        费用由用户自担，不占项目方额度、不计入熔断。
        """
        if provider in self._user_keys:      # BYOK：用户自付，不熔断
            return False
        if (provider, model) in FREE_MODELS:  # 免费模型无现金成本
            return False
        cap = self._paid_max_calls()
        return cap > 0 and self._paid_calls >= cap

    def _charge_paid(self, provider: str, model: str) -> None:
        """记账：项目方付费调用 +1（BYOK / 免费模型不计）。"""
        if provider in self._user_keys or (provider, model) in FREE_MODELS:
            return
        with self._paid_lock:
            self._paid_calls += 1

    def paid_calls(self) -> dict[str, Any]:
        """付费熔断观测（/api/llm_stats 用）：已用次数与上限。"""
        return {"used": self._paid_calls, "cap": self._paid_max_calls()}

    # ── 档位（v0.5.3）─────────────────────────────────────────────
    @staticmethod
    def _normalize_tier(tier: str | None) -> str:
        """把任意输入规范成 TIER_FREE / TIER_PRO，未识别一律按 free。"""
        t = (tier or DEFAULT_TIER).strip().lower()
        return TIER_PRO if t == TIER_PRO else TIER_FREE

    def set_tier(self, tier: str) -> None:
        """切换档位（free / pro）。切换后清空已解析缓存，
        避免 free 档继续复用 pro 档实例化过的付费 Agent。"""
        self.tier = self._normalize_tier(tier)
        self._resolved.clear()

    def _allowed(self, provider: str, model: str) -> bool:
        """当前档位是否放行该模型。

        - pro 档不限；
        - free 档只放行免费白名单；
        - v1.8 BYOK 例外：用户给某平台填了自己的 Key（set_user_key），
          该平台的模型即插即用（费用由用户自付，与"会员"无关）。
        """
        if self.tier == TIER_PRO:
            return True
        return (provider, model) in FREE_MODELS or provider in self._user_keys

    @staticmethod
    def _vision_ok(state: str, model: str) -> bool:
        """该状态用这个模型是否安全（v2.9）。

        只有视觉类状态（audit_image）需要校验：链上不是视觉模型就跳过，
        避免"图片被忽略、模型凭空描述图表"——这比直接报错更危险，
        因为用户会以为模型真的看过图了。
        """
        if state not in VISION_REQUIRED_STATES:
            return True
        return model in VISION_MODELS

    def set_user_key(self, provider: str, key: str) -> None:
        """设置用户自带的 API Key（BYOK 模式）。

        只在**当前请求上下文**生效：该 provider 的后续调用都用这个 Key，
        忽略环境变量；请求结束（线程销毁）后 Key 自动消失，不会残留到
        下一个请求、更不会串到其他用户。key 为空字符串时清除（回退环境变量）。

        不再清空 _agents/_resolved：共享缓存里只会有「环境变量 Key」的
        Agent（带用户 Key 的 Agent 本就不进缓存，见 _get_agent/complete），
        清它只会白白牺牲全站命中率。
        """
        d = dict(self._user_keys_var.get() or {})
        if not key.strip():
            d.pop(provider, None)
        else:
            d[provider] = key.strip()
        self._user_keys_var.set(d)

    def set_custom_provider(self, base_url: str, key: str,
                            models: str | list[str]) -> None:
        """v2.31 单供应商入口（兼容保留）：等价于只有一家的列表。"""
        self.set_custom_providers(
            [{"id": "custom", "base_url": base_url, "key": key,
              "models": models}])

    def set_custom_providers(self, providers: list[dict]) -> None:
        """配置多个自定义供应商（v2.33，请求级 BYOK）。

        providers: [{id?, name?, base_url, key, models(逗号分隔或 list)}]
        - 链头顺序 = 列表顺序；每家的模型依次作为其内部候选；
        - base_url / key / models 缺任何一项的条目直接跳过；
        - key 同时注入 _user_keys[pid]：BYOK 通行（不受免费白名单
          与付费熔断限制），请求级隔离零残留；
        - id 缺省 custom1..N（不以 custom 开头的会加前缀）。
        """
        provs: dict[str, dict] = {}
        for i, p in enumerate(providers or [], start=1):
            if not isinstance(p, dict):
                continue
            base_url = str(p.get("base_url") or "").strip()
            key = str(p.get("key") or "").strip()
            raw = p.get("models", p.get("model", ""))
            if isinstance(raw, str):
                model_list = [m.strip() for m in raw.split(",") if m.strip()]
            else:
                model_list = [str(m).strip() for m in raw if str(m).strip()]
            if not base_url or not model_list or not key:
                continue
            pid = str(p.get("id") or f"custom{i}").strip() or f"custom{i}"
            if not pid.startswith("custom"):
                pid = "custom_" + pid
            provs[pid] = {"base_url": base_url.rstrip("/"),
                          "name": str(p.get("name") or pid),
                          "models": model_list}
            self.set_user_key(pid, key)
        self._custom_cfg_var.set({"providers": provs})

    @property
    def _task_policy(self) -> dict | None:
        return self._task_policy_var.get()

    @property
    def task_policy(self) -> dict | None:
        """Current request's explicit choice, or None for legacy routing."""
        policy = self._task_policy_var.get()
        return deepcopy(policy) if policy is not None else None

    def set_task_policy(self, raw: object) -> None:
        """Apply an explicit model choice to this request only; None keeps legacy routing."""
        # A malformed new policy must never leave a previous request's choice active.
        self._task_policy_var.set(None)
        self._last_invocation_var.set(None)
        try:
            policy = parse_task_policy(raw)
        except ValueError as exc:
            raise AgentError(str(exc)) from exc
        if policy:
            choices = ([policy["selected"]] if policy["selected"] else []) + policy["candidates"]
            choices += [v for v in policy["tasks"].values() if v["mode"] == "select"]
            for choice in choices:
                provider, model = choice["provider"], choice["model"]
                if provider.startswith("custom"):
                    info = ((self._custom_cfg or {}).get("providers") or {}).get(provider)
                    if not info or model not in info["models"]:
                        raise AgentError("自定义模型配置与当前请求不一致。")
                elif provider not in _PROVIDERS or provider == "custom":
                    raise AgentError("未知模型服务。")
        self._task_policy_var.set(policy)

    def reset_request_state(self) -> None:
        """WSGI workers may reuse threads: clear credentials and choices explicitly."""
        self._user_keys_var.set(None)
        self._custom_cfg_var.set(None)
        self._task_policy_var.set(None)
        self._last_invocation_var.set(None)

    def last_invocation(self) -> dict | None:
        """This request's selected/actual model and status; no prompt, URL or key."""
        record = self._last_invocation_var.get()
        return dict(record) if record else None

    def _external_model(self, provider: str) -> bool:
        if not provider.startswith("custom"):
            return True
        info = ((self._custom_cfg or {}).get("providers") or {}).get(provider) or {}
        parsed = urlparse(info.get("base_url", ""))
        return parsed.hostname not in {"localhost", "127.0.0.1", "::1"}

    def _make_agent(self, provider: str, model: str, temp: float) -> BaseAgent:
        """按 provider 实例化对应 Agent。缺 Key 时抛 AgentError。

        v0.5.1 BYOK：用户自带 Key 直接传给 Agent 构造（不走环境变量，
        避免并发竞态和环境污染）；没设用户 Key 时回退环境变量。
        """
        base_url = None
        if str(provider).startswith("custom"):
            # v2.33：自定义供应商（含 v2.31 的单个 "custom" 与 custom1..N）
            cls = CustomAgent
            info = ((self._custom_cfg or {}).get("providers") or {}).get(provider)
            if info:
                base_url = info.get("base_url") or None
        elif provider in _PROVIDERS:
            cls = _PROVIDERS[provider]
        else:
            raise AgentError(f"未知 provider：{provider}。已知：{list(_PROVIDERS.keys())}")

        user_key = self._user_keys.get(provider)
        return cls(model=model, default_temperature=temp,
                   api_key=user_key, base_url=base_url)

    # ── 容灾链排序（v1.8 BYOK）────────────────────────────────────
    def _ordered_chain(self, state: str) -> list[tuple[str, str, float]]:
        """该状态的候选链：用户自带 Key 的平台排最前（其余保持原序）。

        规则很简单：用户填了 Key = "我就要用这一家"，优先级高于
        服务端内置 Key（平台额度）。没填 Key 的用户完全无感知。
        """
        chain = list(STATE_TO_MODEL[state])
        policy = self._task_policy
        if policy is not None:
            selected = selected_for(policy, state)
            if selected is None:
                return []
            temp = chain[0][2] if chain else 0.5
            choices = [selected]
            if policy["allow_fallback"]:
                for candidate in policy["candidates"]:
                    if candidate == selected:
                        continue
                    if (not self._external_model(selected["provider"])
                            and self._external_model(candidate["provider"])
                            and not policy["allow_external_fallback"]):
                        continue
                    if ((candidate["provider"], candidate["model"]) not in FREE_MODELS
                            and not policy["allow_paid_fallback"]):
                        continue
                    choices.append(candidate)
            return [(item["provider"], item["model"], temp) for item in choices]
        cfg = self._custom_cfg
        if cfg and state not in VISION_REQUIRED_STATES:
            # v2.31/33：自定义供应商排最前（用户明确配置 = 最高
            # 优先级），多家按配置顺序、各自模型依次候选；视觉状态除外
            # ——无法验证自填模型能否读图，宁可不试。
            temp = chain[0][2] if chain else 0.5
            head = [(pid, m, temp)
                    for pid, info in (cfg.get("providers") or {}).items()
                    for m in info.get("models", [])]
            if head:
                return head + chain
        return sorted(chain, key=lambda c: c[0] not in self._user_keys)

    def _cooling(self, key: tuple[str, str]) -> bool:
        """该 Agent 是否还在冷却期（近期运行时失败过）。"""
        return self._cooldown_until.get(key, 0.0) > time.time()

    def _get_agent(self, state: str) -> BaseAgent:
        """懒加载 + 容灾链：首选失败（缺 Key）自动试下一个。

        仅处理"实例化阶段"的失败（缺 Key 等）；运行时调用失败由
        complete() 捕获并冷却后重走容灾链。
        """
        # 已解决过且不在冷却期的状态直接复用。
        # ⚠️ BYOK 防护：捷径只在「缓存里真有这个 Agent 且当前请求没有给它
        # 换用户 Key」时才可走 —— 缓存里只会是环境变量 Key 的 Agent，
        # 当前请求若带了该 provider 的用户 Key，必须绕开捷径走下面的
        # 全新实例化，否则用户 Key 会被静默忽略（旧行为靠清缓存实现）。
        if self._task_policy is None and state in self._resolved:
            key = self._resolved[state]
            cached = self._agents.get(key)
            if (cached is not None and not self._cooling(key)
                    and key[0] not in self._user_keys):
                return cached

        if state == "analyze":
            raise AgentError(
                "analyze 状态不调 LLM，应该走 Python 计算层，"
                "而不是 router.complete。请检查调用逻辑。"
            )
        if state not in STATE_TO_MODEL:
            raise AgentError(f"未知状态：{state}。已知：{list(STATE_TO_MODEL.keys())}")

        if self._task_policy is not None and not self._ordered_chain(state):
            raise AgentError(f"任务 {state} 的 AI 已关闭。")

        errors: list[str] = []
        for provider, model, temp in self._ordered_chain(state):
            key = (provider, model)
            if not self._vision_ok(state, model):
                errors.append(f"{provider}/{model}: 无视觉能力（{state} 需要读图），跳过")
                continue
            if not self._allowed(provider, model):
                errors.append(f"{provider}/{model}: 免费档跳过（付费模型，需会员）")
                continue
            if provider not in self._user_keys and self._cooling(key):
                errors.append(f"{provider}/{model}: 冷却中（近期调用失败，"
                              f"{int(self._cooldown_until[key] - time.time())}s 后恢复）")
                continue
            if key in self._agents and provider not in self._user_keys:
                self._resolved[state] = key
                return self._agents[key]
            try:
                agent = self._make_agent(provider, model, temp)
            except AgentError as e:
                errors.append(f"{provider}/{model}: {e}")
                continue
            if provider in self._user_keys:
                # BYOK：带用户 Key 的 Agent **不进共享缓存、不污染 _resolved**
                # —— 缓存它等于把用户 Key 留在进程里给后续所有请求用。
                return agent
            self._agents[key] = agent
            self._resolved[state] = key
            return agent

        raise AgentError(
            f"状态 {state} 的所有候选模型都不可用（缺 Key？）。\n" +
            "\n".join(f"  - {e}" for e in errors)
        )

    def complete(self, state: str, prompt: str, *,
                 system: str | None = None,
                 temperature: float | None = None,
                 max_tokens: int | None = None) -> str:
        """按状态路由到对应 Agent 完成 LLM 调用。

        运行时失败（429 / 5xx / 超时）→ 冷却该 Agent 60 秒 → 自动重试
        容灾链下一个。全链失败才抛 AgentError（让上层 fallback 到纯模板）。
        """
        policy = self._task_policy
        if policy is not None and state in STATE_TO_MODEL:
            chosen = selected_for(policy, state)
            self._last_invocation_var.set({"task": state, "selected_model": (
                f"{chosen['provider']}/{chosen['model']}" if chosen else ""),
                "actual_model": "", "status": "pending", "attempts": []})
            if chosen is None:
                self._last_invocation_var.set({"task": state, "selected_model": "",
                                               "actual_model": "", "status": "disabled", "attempts": []})
                raise AgentError(f"任务 {state} 的 AI 已关闭。")
        if state == "analyze" or state not in STATE_TO_MODEL:
            # 复用 _get_agent 的状态校验与报错文案
            agent = self._get_agent(state)
        else:
            agent = None
            errors: list[str] = []
            for provider, model, temp in self._ordered_chain(state):
                key = (provider, model)
                if not self._vision_ok(state, model):
                    errors.append(f"{provider}/{model}: 无视觉能力（{state} 需要读图），跳过")
                    continue
                if not self._allowed(provider, model):
                    errors.append(f"{provider}/{model}: 免费档跳过（付费模型，需会员）")
                    continue
                if self._paid_blocked(provider, model):
                    errors.append(f"{provider}/{model}: 付费熔断"
                                  f"（{PAID_MAX_CALLS_ENV}={self._paid_max_calls()} 已用尽）")
                    continue
                if provider not in self._user_keys and self._cooling(key):
                    errors.append(f"{provider}/{model}: 冷却中（近期调用失败）")
                    continue
                # 实例化（缺 Key 等失败 → 记录，试下一个）
                # BYOK：带用户 Key 的 Agent 用完即弃，不进共享缓存
                # （缓存它 = 把用户 Key 留在进程里给别人的请求用）
                try:
                    if provider in self._user_keys:
                        agent = self._make_agent(provider, model, temp)
                    else:
                        if key not in self._agents:
                            self._agents[key] = self._make_agent(provider, model, temp)
                        agent = self._agents[key]
                except AgentError as e:
                    errors.append(f"{provider}/{model}: {e}")
                    continue
                if policy is not None:
                    current = self._last_invocation_var.get() or {}
                    current["attempts"] = [*current.get("attempts", []), f"{provider}/{model}"]
                    self._last_invocation_var.set(current)
                # 运行时调用（429 等 → 冷却，试下一个）
                # v2.29：项目方付费调用先记账再发——只要请求发出去了，
                # 哪怕中途失败 token 也可能已计费，熔断必须拦住源头。
                self._charge_paid(provider, model)
                try:
                    result = agent.complete(prompt, system=system,
                                            temperature=temperature,
                                            max_tokens=max_tokens)
                    self._resolved[state] = key
                    # v0.5.2：记下这次调用的 Agent + usage（前缀缓存观测）
                    self._last_agent = agent
                    self._last_usage = getattr(agent, "last_usage", None)
                    self._last_state = state
                    self._remember_model(state, agent)  # v1.1.1 缓存 key 稳定性
                    if policy is not None:
                        current = self._last_invocation_var.get() or {}
                        current.update(actual_model=f"{provider}/{model}", status="success")
                        self._last_invocation_var.set(current)
                    return result
                except AgentError as e:
                    # v0.5：429 带平台等待提示时按它冷却，封顶 COOLDOWN_MAX。
                    # 提示可能来自响应头 Retry-After，也可能来自正文（Kimi）。
                    retry_after = getattr(e, "retry_after", None)
                    cooldown = min(retry_after, COOLDOWN_MAX) if retry_after else COOLDOWN_SECONDS
                    if provider not in self._user_keys:
                        self._cooldown_until[key] = time.time() + cooldown
                    if self._resolved.get(state) == key:
                        del self._resolved[state]  # 别让下次直接复用刚失败的
                    wait_txt = (f"{cooldown:.0f}s（平台提示）" if retry_after
                                else f"{int(COOLDOWN_SECONDS)}s")
                    errors.append(f"{provider}/{model}: 运行时失败（已冷却 "
                                  f"{wait_txt}）：{e}")
                    continue

            if policy is not None:
                current = self._last_invocation_var.get() or {}
                current["status"] = "failed"
                self._last_invocation_var.set(current)
            raise AgentError(
                f"状态 {state} 的容灾链全部失败。\n" +
                "\n".join(f"  - {e}" for e in errors)
            )
        result = agent.complete(prompt, system=system,
                                temperature=temperature, max_tokens=max_tokens)
        # v0.5.2：记下这次调用的 Agent + usage（前缀缓存观测）
        self._last_agent = agent
        self._last_usage = getattr(agent, "last_usage", None)
        self._last_state = state
        self._remember_model(state, agent)  # v1.1.1 缓存 key 稳定性
        return result

    # ── 缓存 key 稳定性（v1.1.1）──────────────────────────────────
    def _remember_model(self, state: str, agent: BaseAgent) -> None:
        """记下该状态实际成功服务过的模型名。"""
        name = getattr(agent, "model_name", None)
        if name:
            self._last_ok_model[state] = name

    def cache_model_name(self, state: str) -> str:
        """给缓存 key 用的**稳定**模型名。

        优先返回该状态上次真正成功用过的模型（跨容灾切换保持一致）；
        没有历史时回退到"当前首选候选"（首次调用前的探测）。
        拿不到就返回 ""（key 仍可生成，只是不区分模型）。
        """
        if self._task_policy is not None:
            selected = selected_for(self._task_policy, state)
            return f"{selected['provider']}/{selected['model']}" if selected else ""
        name = self._last_ok_model.get(state)
        if name:
            return name
        try:
            agent = self._get_agent(state)
            return getattr(agent, "model_name", "") or ""
        except Exception:  # noqa: BLE001
            return ""

    def cache_scope(self) -> str:
        """缓存域指纹（v3.1）：BYOK 身份 + 自定义供应商配置。

        结果缓存是跨请求命中的，而 BYOK 请求用的是用户自己的 Key：不把身份
        写进 key，A 用自己 Key 跑出来的结论会被 B 直接读走（额度记在 A 头上、
        模型也未必是 B 能用的），反过来同理。这里只把身份压成 16 位 sha256
        指纹——Key 本身永不进 key，也就永远不会随 key 落到日志或内存快照里。
        没有用户身份（走项目方环境变量 Key）时返回 ""，全站共享域不变。
        """
        keys = self._user_keys
        cfg = self._custom_cfg
        if not keys and not cfg:
            return ""
        parts = [f"{p}={k}" for p, k in sorted(keys.items())]
        if cfg:
            parts.append(json.dumps(cfg, ensure_ascii=False, sort_keys=True))
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]

    def health(self) -> dict[str, Any]:
        """列出每个状态实际路由到的 Agent + 冷却状态（调试用）。"""
        result: dict[str, Any] = {}
        for state in STATE_TO_MODEL:
            key = self._resolved.get(state)
            info = repr(self._agents[key]) if key else "（尚未实例化）"
            # 冷却中的候选一并展示（排障时一眼看到"为什么没用它"）
            cooling = [
                f"{p}/{m}" for p, m, _t in STATE_TO_MODEL[state]
                if self._cooling((p, m))
            ]
            if cooling:
                info += f" ｜冷却中: {', '.join(cooling)}" + \
                    f"（{int(min((self._cooldown_until[(p, m)] for p, m, _t in STATE_TO_MODEL[state] if self._cooling((p, m))), default=time.time()) - time.time())}s 后恢复）"
            result[state] = info
        return result


# 单例（项目内复用，避免重复加载客户端）
_router: Router | None = None


def get_router() -> Router:
    global _router
    if _router is None:
        _router = Router()
    return _router
