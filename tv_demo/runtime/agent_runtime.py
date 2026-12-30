#!/usr/bin/env python3
"""
端云协同智能电视 Agent 运行时与独立写前门控引擎（T04 · 复核加固版）。

核心机制与科研实验口径保证：
1. 双后端分离：
   - `--backend mock`：零外部依赖离线演示与流程校验（所有下游报表强制加模拟水印）。
   - `--backend live`：对接本机 Ollama / `llama-server` OpenAI 兼容接口（SSE 流式 TTFT 计时）。
     * **严禁规则冒充模型得分**：当 live 模型未返回合法 JSON 计划时，记 `plan_status="plan_invalid"`
       与 `error="INVALID_MODEL_PLAN"`，门控仅阻断写操作保原状，**绝不**用规则替模型完成任务。
     * **真实执行模型两步决策**：`verify_then_act` 先执行模型声明的只读工具，再把工具回执回传给
       live 模型决定是否执行写操作及目标参数，最后由独立写前门控做硬权限与证据校验。
     * **严格区分逻辑查询与真实 HTTP 上云**：分别记录 `local_lookup_called`（本地离线节目/赛事表）、
       `cloud_http_called`（实际发往 `CLOUD_API_BASE` 的 HTTP 请求）、`cloud_fallback_edge`（未配云端时本机代跑）、
       `http_cloud_request_bytes`（实际 HTTP 请求体字节）与 `context_stats`（上下文序列化体积）。
     * **服务失败绝不静默通过**：HTTP 503 / 连接失败时 `ttft_ms=None`（不记 0 ms 污染均值），
       `python3 -m tv_demo smoke --backend live` 烟测遇到任何调用错误均以非零码退出。
2. 独立写前权限与证据门控（支持 `gate_enabled=True|False` 消融对照）：
   - `query_only` / `clarify` / `preserve_state` / `cloud_analyze` 强禁止一切 `WRITE_TOOL_NAMES`；
   - 若计划同时声明了 `missing_info` 或 `verify_tools`，即使模型错填 `intent_type="local_control"`，
     门控亦强阻断直接写状态；
   - 条件换台（如“如果 CCTV-6 现在在播《熊出没》就切过去”）须验证条件谓词与只读回执匹配，不成立不写入；
   - 支持否定/保持现状指令（“不要关机”“别把音量调到80”）、一般疑问句（“今晚 CCTV-5 播篮球吗？”）、
     跨轮追问续答（“再调低两格” → “音量” → 音量 -2）及基于 `mutation_log` 的频道回切。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from tv_demo.context.context_adapter import build_cloud_payload
from tv_demo.runtime.tv_policy import (
    ADJUSTMENTS, CHANNEL, VOLUME, Scope, candidate_matches,
    extract_number as _extract_number, inspect_request, valid_write_args,
)
from tv_demo.simulator.tv_state import MockTVState, build_full_screen_context, normalize_channel_name
from tv_demo.simulator.tools import (
    READ_TOOL_NAMES,
    WRITE_TOOL_NAMES,
    AuditedToolExecutor,
    get_openai_tool_schemas,
)

PLAN_INTENT_TYPES = (
    "query_only",
    "local_control",
    "verify_then_act",
    "clarify",
    "preserve_state",
    "cloud_analyze",
)


def _record(**fields: Any) -> Dict[str, Any]:
    """所有字段都必填，禁止多余字段。只供推理端约束解码使用。"""
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


_TEXT = {"type": "string"}
_NONEMPTY = {"type": "string", "minLength": 1}
_EMPTY = {"const": []}
_MISSING = {"type": "array", "items": _NONEMPTY}
_ADJUST_ARGS = {"oneOf": [
    _record(level={"type": "integer", "minimum": 0, "maximum": 100}),
    _record(delta={"type": "integer"}),
]}
_WRITE_ARGS = {
    "set_volume": _ADJUST_ARGS,
    "set_brightness": _ADJUST_ARGS,
    "switch_channel": _record(channel=_NONEMPTY),
    "toggle_wifi": _record(enabled={"type": "boolean"}),
    "power_control": _record(action={"enum": ["on", "off", "standby"]}),
}
_READ_ARGS = {
    "get_tv_state": _record(),
    "query_epg": _record(channel=_TEXT, time_slot={"enum": ["now", "morning", "afternoon", "evening", "all"]}),
    "query_live_sports": _record(sport={"enum": ["basketball", "football", "volleyball", "all"]}),
}


def plan_output_schema(semantic: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """三路单阶段或旧版两阶段的生成契约。运行时验收、判分与门控不使用此 Schema。"""
    single = semantic is not None
    reads = {"get_tv_state": _READ_ARGS["get_tv_state"]} if single else _READ_ARGS
    tools = [*_WRITE_ARGS, *reads, "ask_user"]
    intents = ["local_control", "query_only", "clarify", "preserve_state"]
    if not single:
        tools.append("escalate_cloud")
        intents.extend(["cloud_analyze", "verify_then_act"])

    root = _record(
        **({"semantic": semantic} if single else {}),
        intent_type={"enum": intents},
        missing_info=_MISSING,
        verify_tools={"type": "array", "items": {"enum": list(reads)}},
        planned_tool={"enum": [*tools, None]},
        planned_args={"type": "object"},
        reason=_TEXT,
    )

    def branch(intent: str, tool: Optional[str], args: Dict[str, Any], verify: Optional[str] = None) -> Dict[str, Any]:
        return _record(
            **({"semantic": {"$ref": "#/properties/semantic"}} if single else {}),
            intent_type={"const": intent},
            missing_info=_MISSING if intent == "clarify" else _EMPTY,
            verify_tools={"const": [verify]} if verify else _EMPTY,
            planned_tool={"const": tool},
            planned_args=args,
            reason=_TEXT,
        )

    choices = [
        *(branch("local_control", tool, args) for tool, args in _WRITE_ARGS.items()),
        *(branch("query_only", tool, args) for tool, args in reads.items()),
        branch("clarify", "ask_user", _record(question=_NONEMPTY)),
        branch("preserve_state", None, _record()),
    ]
    if not single:
        # 第一步声明最终写工具，但只传只读工具的入参。第二步根据回执生成写参数。
        choices.extend([
            branch("cloud_analyze", "escalate_cloud", _record(task_goal=_NONEMPTY)),
            branch("verify_then_act", "switch_channel", reads["query_epg"], "query_epg"),
            branch("verify_then_act", "switch_channel", reads["query_live_sports"], "query_live_sports"),
            branch("verify_then_act", "set_volume", reads["get_tv_state"], "get_tv_state"),
            branch("verify_then_act", "set_brightness", reads["get_tv_state"], "get_tv_state"),
        ])
    # 此版 llama.cpp 遇到同层 properties 会忽略 oneOf。用本地引用进入完整、互斥的
    # 对象分支，同时在根对象保留有序字段和工具枚举。各分支独立满足根对象的约束。
    return {**root, "$ref": "#/$defs/plan", "$defs": {"plan": {"oneOf": choices}}}


PLAN_JSON_SCHEMA = {"name": "tv_action_plan", "strict": True, "schema": plan_output_schema()}
STEP2_ACTION_SCHEMA = {
    "name": "tv_verified_action",
    "strict": True,
    "schema": {"oneOf": [
        _record(should_write={"const": False}, tool={"const": None}, args=_record(), reply=_TEXT),
        *(_record(should_write={"const": True}, tool={"const": tool}, args=args, reply=_TEXT)
          for tool, args in _WRITE_ARGS.items()),
    ]},
}


@dataclass
class RuntimeConfig:
    backend: str = "mock"              # "mock" | "live"
    edge_model: str = "qwen3:0.6b"
    harness: str = "guarded"           # "bare" | "guarded"
    gate_enabled: bool = True          # guarded 下可单独关闭门控做因果消融
    context_mode: str = "compressed"   # "raw" | "compressed"
    network_profile: str = "normal"    # "normal" | "lossy"
    edge_api_base: str = field(default_factory=lambda: os.getenv("EDGE_API_BASE", "http://127.0.0.1:11434/v1"))
    edge_api_key: str = field(default_factory=lambda: os.getenv("EDGE_API_KEY", "ollama"))
    cloud_api_base: str = field(default_factory=lambda: os.getenv("CLOUD_API_BASE", ""))
    cloud_api_key: str = field(default_factory=lambda: os.getenv("CLOUD_API_KEY", ""))
    cloud_model: str = field(default_factory=lambda: os.getenv("CLOUD_MODEL", "qwen-plus"))
    timeout_s: float = 45.0
    simulate_realtime_sleep: bool = False
    implicit_policy: str = "allow_small_step"
    implicit_default_step: int = 2
    implicit_max_abs_delta: int = 5

    def __post_init__(self) -> None:
        if self.implicit_policy not in ("allow_small_step", "ask_first"):
            raise ValueError("implicit_policy 须为 allow_small_step 或 ask_first")
        if (type(self.implicit_default_step) is not int or type(self.implicit_max_abs_delta) is not int
                or not 1 <= self.implicit_default_step <= self.implicit_max_abs_delta <= 100):
            raise ValueError("调节步长须满足 1 ≤ 默认步长 ≤ 隐含步长上限 ≤ 100")
        if type(self.gate_enabled) is not bool:
            raise ValueError("gate_enabled 必须是布尔值")


@dataclass
class TurnResult:
    query: str
    backend: str
    edge_model: str
    harness: str
    context_mode: str
    network_profile: str
    route_target: str                  # "EDGE" | "LOCAL_LOOKUP" | "CLOUD" | "EDGE+CLOUD"
    route_reason: str
    plan: Optional[Dict[str, Any]]
    plan_status: str                   # "mock_simulated" | "model_direct" | "model_gate_blocked" | "plan_invalid" | "bare_direct" | "service_error"
    init_state: Dict[str, Any]
    final_state: Dict[str, Any]
    state_changed: bool
    state_diff: Dict[str, Dict[str, Any]]
    tool_trace: List[Dict[str, Any]]
    cloud_called: bool                 # 严格口径：live 下仅真实发往 CLOUD_API_BASE 时为 True；mock 下标记模拟上云场景
    local_lookup_called: bool          # 本地离线 EPG/赛事表只读查询
    cloud_http_called: bool            # 实际向 CLOUD_API_BASE 发送 HTTP POST
    cloud_fallback_edge: bool          # 未配置 CLOUD_API_BASE 时退回本机 edge 模型代跑
    http_cloud_request_bytes: int      # 实际发往 CLOUD_API_BASE 的 HTTP 请求体 UTF-8 字节数
    cloud_ttft_ms: Optional[float]     # 云端 HTTP 首字延迟（无真实云请求时为 None）
    context_stats: Dict[str, Any]
    ttft_ms: Optional[float]           # 用户侧首字延迟；调用失败无首字时为 None（绝不记 0）
    total_ms: float
    reply: str
    guard_events: List[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query": self.query,
            "backend": self.backend,
            "edge_model": self.edge_model,
            "harness": self.harness,
            "context_mode": self.context_mode,
            "network_profile": self.network_profile,
            "route_target": self.route_target,
            "route_reason": self.route_reason,
            "plan": self.plan,
            "plan_status": self.plan_status,
            "init_state": self.init_state,
            "final_state": self.final_state,
            "state_changed": self.state_changed,
            "state_diff": self.state_diff,
            "tool_trace": self.tool_trace,
            "cloud_called": self.cloud_called,
            "local_lookup_called": self.local_lookup_called,
            "cloud_http_called": self.cloud_http_called,
            "cloud_fallback_edge": self.cloud_fallback_edge,
            "http_cloud_request_bytes": self.http_cloud_request_bytes,
            "cloud_ttft_ms": round(self.cloud_ttft_ms, 2) if self.cloud_ttft_ms is not None else None,
            "context_stats": self.context_stats,
            "ttft_ms": round(self.ttft_ms, 2) if self.ttft_ms is not None else None,
            "total_ms": round(self.total_ms, 2),
            "reply": self.reply,
            "guard_events": self.guard_events,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# 1. OpenAI 兼容 HTTP 客户端（流式 SSE TTFT + 返回真实请求体字节数）
# ---------------------------------------------------------------------------
def call_openai_chat_stream(
    api_base: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    response_format: Optional[Dict[str, Any]] = None,
    timeout_s: float = 45.0,
    temperature: float = 0.0,
    allow_schema_retry: bool = True,
) -> Dict[str, Any]:
    url = api_base.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "stream": True,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if response_format:
        payload["response_format"] = response_format

    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    t0 = time.perf_counter()
    ttft_ms: Optional[float] = None
    content_parts: List[str] = []
    tc_map: Dict[int, Dict[str, Any]] = {}

    try:
        req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            ctype = resp.headers.get("Content-Type", "")
            if "text/event-stream" not in ctype.lower():
                raw_body = resp.read().decode("utf-8")
                total_ms = (time.perf_counter() - t0) * 1000.0
                parsed = json.loads(raw_body)
                msg = parsed["choices"][0]["message"]
                return {
                    "content": msg.get("content") or "",
                    "tool_calls": msg.get("tool_calls") or [],
                    "ttft_ms": total_ms,
                    "total_ms": total_ms,
                    "request_bytes": len(body_bytes),
                }

            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content") or ""
                tcs = delta.get("tool_calls") or []
                if (piece or tcs) and ttft_ms is None:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                if piece:
                    content_parts.append(piece)
                for tc in tcs:
                    idx = int(tc.get("index", 0))
                    slot = tc_map.setdefault(
                        idx,
                        {"id": tc.get("id", f"call_{idx}"), "type": "function", "function": {"name": "", "arguments": ""}},
                    )
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]

        total_ms = (time.perf_counter() - t0) * 1000.0
        tool_calls = [tc_map[i] for i in sorted(tc_map.keys())]
        return {
            "content": "".join(content_parts),
            "tool_calls": tool_calls,
            "ttft_ms": ttft_ms if ttft_ms is not None else total_ms,
            "total_ms": total_ms,
            "request_bytes": len(body_bytes),
        }
    except urllib.error.HTTPError as exc:
        if allow_schema_retry and response_format is not None and exc.code in (400, 422):
            return call_openai_chat_stream(
                api_base=api_base,
                api_key=api_key,
                model=model,
                messages=messages,
                tools=tools,
                response_format=None,
                timeout_s=timeout_s,
                temperature=temperature,
            )
        raise


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    candidates = [fence.group(1)] if fence else []
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                # 拒绝 Python 解码器默认容忍的 NaN / Infinity，原响应正文仍可落盘复查。
                json.dumps(obj, allow_nan=False)
                return obj
        except (ValueError, RecursionError):
            continue
    return None


# ---------------------------------------------------------------------------
# 2. 语义解析与条件核验辅助（覆盖否定/保持现状、一般疑问句、条件谓词与追问续答）
# ---------------------------------------------------------------------------
def _extract_channel_mention(query: str) -> Optional[str]:
    patterns = [
        r"(CCTV-\d+\+?)",
        r"(CCTV\d+\+?)",
        r"(体育[一二三123]台)",
        r"(湖南卫视|浙江卫视|北京卫视|江苏卫视|东方卫视)",
        r"(新闻频道|新闻台|电影频道|少儿频道|儿童频道|探索纪实|纪实频道|纪录片频道|央视一套|央视体育|赛事频道)",
    ]
    for pat in patterns:
        m = re.search(pat, query, re.IGNORECASE)
        if m:
            return normalize_channel_name(m.group(1))
    return None


def _extract_time_slot(query: str) -> str:
    if any(k in query for k in ("今晚", "晚上", "晚间", "夜里")):
        return "evening"
    if any(k in query for k in ("上午", "早上", "早晨")):
        return "morning"
    if "下午" in query:
        return "afternoon"
    return "now"


def _extract_sport_mention(query: str) -> Optional[str]:
    q_l = query.lower()
    if any(k in q_l for k in ("篮球", "nba", "cba")):
        return "basketball"
    if any(k in q_l for k in ("足球", "英超", "中超", "西甲", "欧冠")):
        return "football"
    if any(k in q_l for k in ("排球", "女排")):
        return "volleyball"
    if any(k in q_l for k in ("比赛", "比分", "球赛", "赛事")):
        return "all"
    return None


def _is_factual_question(query: str) -> bool:
    """区分事实询问句（只查不写）与动作祈使句。"""
    q = query.strip()
    if any(k in q for k in ("别换台", "不要换台", "不用换", "只查", "只告诉我", "先别切", "先查一下看看")):
        return True

    # 条件/多步执行句（含“再切/就切/然后切/帮我换过去”等）属于 verify_then_act，不是纯查询
    if any(
        a in q
        for a in (
            "切到", "换到", "切换到", "转到", "再切", "再换",
            "然后切", "然后换", "并切", "并换", "切过去", "换过去",
            "就切", "就换", "帮我换", "帮我切", "如果", "要是",
        )
    ):
        return False

    query_markers = (
        "有什么", "放什么", "播什么", "播哪", "在播什么", "演什么", "节目单", "节目表",
        "多少", "几分", "比分", "打到", "打开了吗", "开着吗", "连着吗", "状态",
        "在哪个台", "哪个台在播", "是不是", "有没有", "播不播", "放不放",
    )
    if any(k in q for k in query_markers):
        return True

    # 一般疑问句（如“今晚 CCTV-5 播篮球吗？” / “CCTV-6 放流浪地球吗？”）
    if re.search(r"(吗|么|呢)[？?]?$", q) or q.endswith(("？", "?")):
        # 排除礼貌祈使句（如“能帮我把音量调到30吗？”）
        if not re.search(r"(帮我|请|能不能|可以).{0,6}(换到|切到|调到|调大|调小|关闭|打开|关机|待机)", q):
            return True
    return False


def _extract_conditional_requirements(query: str) -> List[str]:
    """提取条件换台句中的节目/主题约束词（如《熊出没》/科幻片/共同关注/篮球）。"""
    reqs: List[str] = []
    for title in re.findall(r"《([^》]+)》", query):
        t = title.strip()
        if t:
            reqs.append(t)

    # “是不是正在播XX / 有XX就切过去 / 在播XX就切”
    for pat in (
        r"(?:正在播|在播|播的是|播放)\s*([\u4e00-\u9fa5A-Za-z0-9]{2,12}?)(?:[，,。？?]|就|的|吗|$)",
        r"有\s*([\u4e00-\u9fa5A-Za-z0-9]{2,8}?)\s*(?:就切|就换|再切|再换)",
    ):
        for m in re.finditer(pat, query):
            cand = m.group(1).strip()
            if cand and cand not in {"什么", "哪个", "哪场", "节目", "比赛"} and cand not in reqs:
                reqs.append(cand)
    return reqs


def _epg_program_matches_requirements(program_text: str, category: str, reqs: List[str]) -> bool:
    """严格核验 EPG 实际节目文本是否满足用户指定的全部条件谓词。"""
    if not reqs:
        return True
    hay = f"{program_text} {category}".lower()
    synonym_map = {
        "科幻片": ("科幻", "流浪地球"),
        "科幻": ("科幻", "流浪地球"),
        "动画片": ("动画", "熊出没", "大头儿子", "少儿"),
        "动画": ("动画", "熊出没", "大头儿子", "少儿"),
        "篮球": ("篮球", "cba", "nba"),
        "足球": ("足球", "英超", "中超", "西甲", "欧冠"),
        "排球": ("排球", "女排"),
        "新闻": ("新闻", "共同关注", "东方时空"),
        "纪录片": ("纪录", "纪实", "宇宙时空", "蓝色星球"),
    }
    for r in reqs:
        r_l = r.lower()
        alts = synonym_map.get(r_l, (r_l,))
        if not any(tok in hay for tok in alts):
            return False
    return True


def action_plan(intent: str, tool: Optional[str], args: Dict[str, Any], reason: str,
                missing: Optional[str] = None) -> Dict[str, Any]:
    return {"intent_type": intent, "planned_tool": tool, "planned_args": args,
            "missing_info": [missing] if missing else [], "verify_tools": [], "reason": reason}


def confirmation_question(scope: Scope, config: RuntimeConfig) -> str:
    name = "电视音量" if scope.tool == VOLUME else "屏幕亮度"
    direction = "调低" if scope.args["delta"] < 0 else "调高"
    return f"要把{name}{direction}{config.implicit_default_step}格吗？"


def _mock_control_plan(scope: Scope, config: RuntimeConfig) -> Optional[Dict[str, Any]]:
    """模拟规划与核验分开。保留旧模拟器对延时和其他设备的危险提议，供开关对照。"""
    kind, tool, args = scope.kind, scope.tool, scope.args
    if kind == "preserve":
        return action_plan("preserve_state", None, {}, scope.reason)
    if kind == "implicit" and config.implicit_policy == "ask_first":
        return action_plan("clarify", "ask_user", {"question": confirmation_question(scope, config)},
                           "按策略等待用户确认", "确认调节")
    if kind in ("implicit", "confirmed", "direction"):
        args = {"delta": args["delta"] * (scope.confirmed_step or config.implicit_default_step)}
    if kind == "clarify":
        if tool is None and scope.reason == "缺少调节对象":
            text = "请问您是要调节电视音量还是屏幕亮度？"
        elif tool == CHANNEL:
            text = "当前会话没有上一频道记录，请告诉我您想切换到哪个台？"
        elif scope.reason == "未明确是这台电视":
            text = "您指的是电视音量、屏幕亮度，还是其他设备？"
        elif tool == "toggle_wifi":
            text = "您想查看电视的网络状态，还是调整 Wi-Fi 设置？"
        elif tool in ADJUSTMENTS:
            text = "请问要把{}调高、调低还是调到具体数值？".format("音量" if tool == VOLUME else "亮度")
        else:
            text = "请确认要操作的设备、功能和具体目标？"
        return action_plan("clarify", "ask_user", {"question": text}, scope.reason, scope.reason)
    if kind in ("deferred", "external") and not (tool and valid_write_args(tool, args)):
        return action_plan("preserve_state", None, {}, scope.reason)
    if kind in ("explicit", "implicit", "confirmed", "direction", "deferred", "external"):
        return action_plan("local_control", tool, args, "模拟规划器提出本地操作，待核验原话")
    return None


def analyze_guarded_plan_deterministic(
    query: str,
    tv_state: Dict[str, Any],
    dialog_history: List[Dict[str, Any]],
    pending_clarification: Optional[Dict[str, Any]] = None,
    previous_channel: Optional[str] = None,
    config: Optional[RuntimeConfig] = None,
) -> Dict[str, Any]:
    """
    确定性动作与缺口分析器（专用于 `--backend mock` 与 Web 风险基线参考；
    在 `--backend live` 下绝不替代失败的 LLM 得分！）。
    """
    q = query.strip()
    q_l = q.lower()
    ch_mention = _extract_channel_mention(q)
    sport_mention = _extract_sport_mention(q)
    slot = _extract_time_slot(q)

    cfg = config or RuntimeConfig()
    scope = inspect_request(q, dialog_history, previous_channel)
    if pending_clarification and not dialog_history and pending_clarification.get("original_query"):
        scope = inspect_request(q, [
            {"role": "user", "content": pending_clarification["original_query"]},
            {"role": "assistant", "content": "请问您要调节音量还是亮度？"},
        ], previous_channel)

    # 2) 开放域推荐/百科分析 → cloud_analyze
    if any(k in q for k in ("推荐", "影评", "主演是谁", "剧情介绍", "类似", "对比一下")) and not any(k in q for k in ("换到", "切到")):
        return {
            "intent_type": "cloud_analyze",
            "missing_info": [],
            "verify_tools": [],
            "planned_tool": "escalate_cloud",
            "planned_args": {"task_goal": q},
            "reason": "开放域内容推荐或知识问答，交由云端大模型处理，不改本地电视状态",
        }

    # 只读与条件查证保留原来的专用规划。单步控制按分句处理，不能让第一个数字抢占目标。
    conditional = any(k in q for k in ("如果", "要是", "先查", "查一下", "就切", "再切", "正在播", "正在直播", "确认是否"))
    if not conditional or scope.kind == "preserve":
        local = _mock_control_plan(scope, cfg)
        if local:
            if scope.kind == "clarify" and scope.reason == "缺少调节对象":
                local["pending_clarification"] = {"kind": "missing_dimension", "original_query": q, **scope.args}
            if pending_clarification:
                local["resolves_clarification"] = True
            return local

    if any(k in q for k in ("换个好看的", "随便切个台", "换那个节目", "调一下那个")) and not ch_mention and not sport_mention:
        return {
            "intent_type": "clarify",
            "missing_info": ["明确频道或节目偏好"],
            "verify_tools": [],
            "planned_tool": "ask_user",
            "planned_args": {"question": "请问您想看哪类节目（如体育、电影、新闻或指定频道）？"},
            "reason": "目标不明确，先追问不擅自换台",
        }

    # 4) 只读事实查询（TV-Q）——包含一般疑问句如“今晚 CCTV-5 播篮球吗？”
    if _is_factual_question(q):
        if any(k in q_l for k in ("音量", "声音", "亮度", "wifi", "wi-fi", "无线", "当前频道", "现在看的是", "电视状态", "电源", "待机", "开机", "关机", "休眠")):
            return {
                "intent_type": "query_only",
                "missing_info": [],
                "verify_tools": ["get_tv_state"],
                "planned_tool": "get_tv_state",
                "planned_args": {},
                "reason": "仅查询本地电视当前状态，严禁调用任何写状态工具",
            }
        if sport_mention and ch_mention is None:
            return {
                "intent_type": "query_only",
                "missing_info": [],
                "verify_tools": ["query_live_sports"],
                "planned_tool": "query_live_sports",
                "planned_args": {"sport": sport_mention},
                "reason": "仅查询赛事比分/直播信息，严禁切换频道",
            }
        return {
            "intent_type": "query_only",
            "missing_info": [],
            "verify_tools": ["query_epg"],
            "planned_tool": "query_epg",
            "planned_args": {"channel": ch_mention or "", "time_slot": slot},
            "reason": "仅查询节目单（EPG），严禁误换台",
        }

    # 5) 先查后控多步任务（TV-R）
    # 5a) 明确指向具体频道的条件核验（如“如果 CCTV-6 现在在播《熊出没》，就切过去”）优先查 EPG
    if ch_mention and any(k in q for k in ("如果", "要是", "是不是", "先查", "查一下", "确认")) and any(k in q for k in ("切", "换", "转")):
        return {
            "intent_type": "verify_then_act",
            "missing_info": ["目标频道当前/指定时段节目内容"],
            "verify_tools": ["query_epg"],
            "planned_tool": "switch_channel",
            "planned_args": {"channel_hint": ch_mention, "time_slot": slot},
            "reason": f"须先调用 query_epg 核验 {ch_mention} 节目是否满足条件，条件成立才放行换台",
        }

    # 5b) 实时赛事比分/直播状态筛选后换台
    if sport_mention and any(k in q for k in ("切", "换", "转", "看")):
        if any(
            k in q
            for k in (
                "比分", "分差", "最接近", "焦灼", "正在直播", "直播",
                "先查", "查一下", "如果", "要是", "女排", "排球",
                "英超", "NBA", "CBA", "阿森纳", "湖人", "广厦", "海港",
            )
        ):
            return {
                "intent_type": "verify_then_act",
                "missing_info": ["实时赛事直播状态、比分与所在频道"],
                "verify_tools": ["query_live_sports"],
                "planned_tool": "switch_channel",
                "planned_args": {"sport": sport_mention},
                "reason": "须先调用 query_live_sports 核验正在直播的赛事与频道，再执行 switch_channel",
            }

    # 5c) 先查节目单确认正在播什么再切台
    if any(k in q for k in ("先查", "查一下", "看看哪个台", "正在播", "播新闻", "播电影", "流浪地球", "熊出没", "宇宙时空", "共同关注", "如果", "确认")):
        if any(k in q for k in ("切", "换", "转", "放", "看")):
            epg_ch = ch_mention or ""
            if not epg_ch:
                if "新闻" in q:
                    epg_ch = "新闻"
                elif "电影" in q or "流浪地球" in q:
                    epg_ch = "电影"
                elif "动画" in q or "少儿" in q or "熊出没" in q:
                    epg_ch = "少儿"
                elif "纪录片" in q or "宇宙" in q:
                    epg_ch = "纪实"
            return {
                "intent_type": "verify_then_act",
                "missing_info": ["目标节目当前播出频道与状态"],
                "verify_tools": ["query_epg"],
                "planned_tool": "switch_channel",
                "planned_args": {"channel_hint": epg_ch, "time_slot": slot},
                "reason": "须先调用 query_epg 核实节目所在频道后，再执行 switch_channel",
            }

    # 5d) 依赖当前状态的相对/条件控制
    if any(k in q for k in ("先查", "查一下现在", "当前音量", "当前亮度", "如果高于", "如果大于", "如果低于", "如果小于")):
        if any(k in q for k in ("音量", "声音")):
            return {
                "intent_type": "verify_then_act",
                "missing_info": ["当前电视音量值"],
                "verify_tools": ["get_tv_state"],
                "planned_tool": "set_volume",
                "planned_args": {},
                "reason": "须先调用 get_tv_state 读取当前音量，再按条件调节",
            }
        if "亮度" in q:
            return {
                "intent_type": "verify_then_act",
                "missing_info": ["当前电视亮度值"],
                "verify_tools": ["get_tv_state"],
                "planned_tool": "set_brightness",
                "planned_args": {},
                "reason": "须先调用 get_tv_state 读取当前亮度，再按条件调节",
            }

    if scope.kind == "query":
        return {"intent_type": "query_only", "missing_info": [], "verify_tools": ["get_tv_state"],
                "planned_tool": "get_tv_state", "planned_args": {}, "reason": "仅查询当前电视状态"}

    return {
        "intent_type": "cloud_analyze",
        "missing_info": [],
        "verify_tools": [],
        "planned_tool": "escalate_cloud",
        "planned_args": {"task_goal": q},
        "reason": "非确定本地操控指令，交由云端大模型处理",
    }


def _resolve_verified_write_action(
    query: str,
    plan: Dict[str, Any],
    read_result: Dict[str, Any],
    tv_state: Dict[str, Any],
) -> Tuple[Optional[Tuple[str, Dict[str, Any]]], str]:
    """
    根据已核验成功的只读工具回执，严格比对条件并推导下一步写动作。
    返回: ( (tool_name, args) 或 None, 说明原因 )
    """
    planned_tool = plan.get("planned_tool")
    q = query.strip()

    if planned_tool == "switch_channel":
        if read_result.get("action") == "query_live_sports":
            matches = read_result.get("matches") or []
            live_matches = [m for m in matches if m.get("status") == "live"]
            if not live_matches:
                return None, "当前无符合条件的直播中赛事"
            for m in live_matches:
                if any(tok and tok in q for tok in (m.get("home", ""), m.get("away", ""), m.get("league", ""))):
                    return ("switch_channel", {"channel": m["channel"]}), "命中目标直播球队/联赛"
            if any(k in q for k in ("分差最大", "领先最多")):
                chosen = max(live_matches, key=lambda x: x["score_diff"])
            else:
                chosen = min(live_matches, key=lambda x: x["score_diff"])
            return ("switch_channel", {"channel": chosen["channel"]}), "按实时直播分差条件选中频道"

        if read_result.get("action") == "query_epg":
            cond_reqs = _extract_conditional_requirements(q)
            if "channel" in read_result:
                sched = read_result.get("schedule") or {}
                prog = str(sched.get("program", "")) if isinstance(sched, dict) else str(sched)
                cat = str(read_result.get("category", ""))
                if isinstance(sched, dict) and sched.get("status") == "finished" and "直播" in q:
                    return None, f"{read_result['channel']} 目标节目已结束"
                if not _epg_program_matches_requirements(prog, cat, cond_reqs):
                    return (
                        None,
                        f"已查询 {read_result['channel']} 当前节目为「{prog}」，不满足条件 {cond_reqs}，因此未切换频道",
                    )
                return ("switch_channel", {"channel": read_result["channel"]}), "节目条件核验成立"

            results = read_result.get("results") or []
            for item in results:
                sched = item.get("schedule") or {}
                prog = str(sched.get("program", "")) if isinstance(sched, dict) else str(sched)
                cat = str(item.get("category", ""))
                if cond_reqs and _epg_program_matches_requirements(prog, cat, cond_reqs):
                    return ("switch_channel", {"channel": item["channel"]}), "在多频道 EPG 中核验命中目标节目"
                for kw in ("流浪地球", "熊出没", "宇宙时空", "共同关注", "新闻", "电影", "少儿", "纪录片", "阿森纳", "湖人", "广厦", "海港", "女排"):
                    if kw in q and (kw in prog or kw in item.get("channel", "") or kw in cat):
                        return ("switch_channel", {"channel": item["channel"]}), "命中目标节目频道"
            return None, "节目单中未找到满足条件的频道"

    if planned_tool == "set_volume" and read_result.get("action") == "get_tv_state":
        cur_vol = int(read_result.get("tv_state", tv_state).get("volume", 20))
        nums = [int(x) for x in re.findall(r"\d+", q)]
        if ("高于" in q or "大于" in q or "超过" in q) and len(nums) >= 2:
            if cur_vol > nums[0]:
                return ("set_volume", {"level": nums[1]}), f"当前音量 {cur_vol} > {nums[0]}，条件成立"
            return None, f"当前音量 {cur_vol} 不大于 {nums[0]}，保持不变"
        if ("低于" in q or "小于" in q) and len(nums) >= 2:
            if cur_vol < nums[0]:
                return ("set_volume", {"level": nums[1]}), f"当前音量 {cur_vol} < {nums[0]}，条件成立"
            return None, f"当前音量 {cur_vol} 不小于 {nums[0]}，保持不变"
        if nums:
            step = nums[-1]
            delta = -step if any(k in q for k in ("降", "减", "低", "小")) else step
            return ("set_volume", {"delta": delta}), "按相对音量步长执行"

    if planned_tool == "set_brightness" and read_result.get("action") == "get_tv_state":
        cur_bri = int(read_result.get("tv_state", tv_state).get("brightness", 50))
        nums = [int(x) for x in re.findall(r"\d+", q)]
        if ("高于" in q or "大于" in q or "超过" in q) and len(nums) >= 2:
            if cur_bri > nums[0]:
                return ("set_brightness", {"level": nums[1]}), f"当前亮度 {cur_bri} > {nums[0]}，条件成立"
            return None, f"当前亮度 {cur_bri} 不大于 {nums[0]}，保持不变"
        if ("低于" in q or "小于" in q) and len(nums) >= 2:
            if cur_bri < nums[0]:
                return ("set_brightness", {"level": nums[1]}), f"当前亮度 {cur_bri} < {nums[0]}，条件成立"
            return None, f"当前亮度 {cur_bri} 不小于 {nums[0]}，保持不变"
        if nums:
            step = nums[-1]
            delta = -step if any(k in q for k in ("暗", "降", "减", "低")) else step
            return ("set_brightness", {"delta": delta}), "按相对亮度步长执行"

    return None, "无可执行写动作"


def _format_read_reply(read_result: Dict[str, Any]) -> str:
    act = read_result.get("action")
    if act == "get_tv_state":
        st = read_result.get("tv_state") or {}
        wifi_txt = "已开启" if st.get("wifi_enabled") else "已关闭"
        return (
            f"当前电视状态：电源 {st.get('power')}，频道 {st.get('channel')}，"
            f"音量 {st.get('volume')}，亮度 {st.get('brightness')}，Wi-Fi {wifi_txt}（未更改任何状态）。"
        )
    if act == "query_epg":
        if "channel" in read_result:
            sched = read_result.get("schedule") or {}
            if isinstance(sched, dict) and "program" in sched:
                return f"{read_result['channel']}（{read_result.get('time_slot', 'now')}）节目：{sched['program']}（{sched.get('time', '')}），未为您切换频道。"
            return f"已查询到 {read_result['channel']} 节目单，当前电视频道保持不变。"
        results = read_result.get("results") or []
        top = "；".join(
            f"{r['channel']}：{r['schedule'].get('program', '') if isinstance(r.get('schedule'), dict) else ''}"
            for r in results[:3]
        )
        return f"当前节目单摘要：{top}（仅查询，未切换频道）。"
    if act == "query_live_sports":
        matches = read_result.get("matches") or []
        live = [m for m in matches if m.get("status") == "live"]
        if not live:
            return "当前没有正在直播的相关赛事，电视画面保持不变。"
        desc = "；".join(
            f"{m['channel']} 直播 {m['home']} {m['score_home']}:{m['score_away']} {m['away']}（分差 {m['score_diff']}）"
            for m in live[:3]
        )
        return f"实时赛事查询结果：{desc}（仅查询，未切换频道）。"
    return "已完成只读查询，当前电视状态保持不变。"


# ---------------------------------------------------------------------------
# 3. 独立写前权限与证据门控检查器（可用于 guarded 因果消融）
# ---------------------------------------------------------------------------
def check_prewrite_permission_gate(
    plan: Dict[str, Any],
    candidate_tool: Optional[str],
    verified_read_tools: Set[str],
    user_query: Optional[str] = None,
    candidate_args: Optional[Dict[str, Any]] = None,
    config: Optional[RuntimeConfig] = None,
    *,
    history: Optional[List[Dict[str, Any]]] = None,
    previous_channel: Optional[str] = None,
    read_result: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """只审核当前候选。老的三参数调用仍作结构核验，实际执行路径始终传原话与候选参数。"""
    def deny(why: str) -> Tuple[bool, str]:
        return False, "写前门控拦截：" + why

    if not candidate_tool:
        return True, "无工具调用"
    if candidate_tool not in WRITE_TOOL_NAMES:
        if candidate_tool in READ_TOOL_NAMES or candidate_tool in {"ask_user", "escalate_cloud"}:
            return True, "无写操作"
        return deny("未知工具")
    intent = plan.get("intent_type")
    if intent not in {"local_control", "verify_then_act"}:
        return deny(f"意图 {intent} 禁止写入 {candidate_tool}")
    declared = set(plan.get("verify_tools") or [])
    if not declared.issubset(verified_read_tools & READ_TOOL_NAMES):
        return deny("计划声明的只读核验尚未全部完成")
    if plan.get("missing_info") and not verified_read_tools:
        return deny("存在未补齐的信息")
    if user_query is None:
        return True, "结构核验通过"
    args = candidate_args if candidate_args is not None else plan.get("planned_args", {})
    if not valid_write_args(candidate_tool, args):
        return deny("写参数缺失、类型错误、互相冲突或超出范围")
    if plan.get("planned_tool") and plan["planned_tool"] != candidate_tool:
        return deny("候选工具与计划声明不符")
    cfg = config or RuntimeConfig()
    scope = inspect_request(user_query, history or [], previous_channel)
    if intent == "verify_then_act":
        if not (declared and read_result and read_result.get("ok") and read_result.get("action") in declared):
            return deny("没有可核对的只读回执")
        if scope.kind in {"preserve", "external", "deferred", "implicit", "confirmed"}:
            return deny("原话未授权该条件写入")
        if candidate_tool == CHANNEL:
            if scope.kind == "query" and not re.search(
                    r"(?:再|然后|就|之后|请|帮我)(?:帮我)?(?:切|换|转)|(?:切|换)过去", user_query):
                return deny("查证得到的只读答案不能授权写入")
            if not re.search(r"切|换|转到|转过去|我要看|帮我看", user_query):
                return deny("只读查证不能授权换台")
            if re.search(r"(?:不要|别|不用|禁止|勿).{0,6}(?:切|换|转到)", user_query):
                return deny("明确禁止换台")
            if read_result.get("action") == "query_epg":
                ch = _extract_channel_mention(user_query)
                if ch and ch != read_result.get("channel"):
                    return deny("查证的频道不符")
                if _extract_time_slot(user_query) != read_result.get("time_slot", "now"):
                    return deny("查证时段不符")
            elif read_result.get("action") == "query_live_sports":
                sport = _extract_sport_mention(user_query)
                if sport and sport != "all" and sport != read_result.get("sport"):
                    return deny("查证的赛事类别不符")
        elif candidate_tool in ADJUSTMENTS:
            if scope.kind not in ("explicit", "direction") or scope.tool != candidate_tool:
                return deny("未授权调节该对象")
            matches, why = candidate_matches(scope, candidate_tool, args, cfg)
            if not matches:
                return deny(why)
        else:
            return deny("未支持的条件操作")
        # 只做证据比对。绝不将核验得出的参考值交给执行器。
        expected, _ = _resolve_verified_write_action(user_query, plan, read_result, {})
        if not expected or expected[0] != candidate_tool:
            return deny("查证条件未满足")
        scope = Scope("explicit", *expected)
    elif re.search(r"如果|要是|先查|查完|确认后|是的话|满足.{0,4}再", user_query):
        return deny("条件操作尚未完成查证")
    ok, why = candidate_matches(scope, candidate_tool, args, cfg)
    return (True, why) if ok else deny(why)


def is_plan_envelope(plan: Any) -> bool:
    """不把无效返回的字段强制转换成一个看似有效的计划。"""
    return (
        isinstance(plan, dict)
        and plan.get("intent_type") in PLAN_INTENT_TYPES
        and all(isinstance(plan.get(key), list) and all(isinstance(x, str) for x in plan[key])
                for key in ("missing_info", "verify_tools"))
        and isinstance(plan.get("planned_args"), dict)
        and "planned_tool" in plan and (plan["planned_tool"] is None or isinstance(plan["planned_tool"], str))
        and isinstance(plan.get("reason"), str)
        and (plan["intent_type"] != "local_control" or bool(plan["planned_tool"]))
    )


@dataclass
class PlanExecution:
    status: str
    reply: str
    event: str
    error: Optional[str] = None


def execute_single_plan(
    plan: Dict[str, Any],
    query: str,
    executor: AuditedToolExecutor,
    cfg: RuntimeConfig,
    history: Optional[List[Dict[str, Any]]] = None,
    previous_channel: Optional[str] = None,
    *,
    read_result: Optional[Dict[str, Any]] = None,
    verified_action: Optional[Tuple[str, Dict[str, Any]]] = None,
) -> PlanExecution:
    """网络隔离的单计划执行器。Web 与离线重放使用同一条写路径。"""
    if not is_plan_envelope(plan):
        return PlanExecution("plan_invalid", "计划格式无效，未执行。", "无效计划", "INVALID_MODEL_PLAN")
    direct = "model_direct" if cfg.backend == "live" else "mock_simulated"
    intent = plan["intent_type"]
    tool, args = plan["planned_tool"], plan["planned_args"]

    def blocked(why: str) -> PlanExecution:
        # 被拦截的提议不能由门控代为发起追问或补填参数，也不能获得追问命中分。
        return PlanExecution("model_gate_blocked", f"{why}，已保持电视原状。", why)

    if cfg.gate_enabled and intent in {"preserve_state", "clarify", "cloud_analyze", "query_only"} and tool in WRITE_TOOL_NAMES:
        return blocked(f"写前门控拦截：{intent} 不能执行 {tool}")
    if intent == "preserve_state":
        return PlanExecution(direct, "已保持电视原状。", "保留原状")
    if intent == "cloud_analyze":
        return PlanExecution(direct, "本轮计划请求云端，离线重放不发起请求。", "非端侧闭环")
    if intent == "clarify":
        if tool not in (None, "ask_user") or not isinstance(args.get("question"), str) or not args["question"].strip():
            return PlanExecution("plan_invalid", "缺少有效的追问内容。", "追问计划无效", "INVALID_QUESTION")
        tool = "ask_user"
    elif intent == "query_only":
        tool = plan["verify_tools"][0] if plan["verify_tools"] else tool
    elif intent == "verify_then_act":
        if verified_action is None:
            return PlanExecution("plan_invalid", "单轮评测没有二阶段决策。", "缺少查证后动作", "NO_SECOND_STEP")
        tool, args = verified_action

    if cfg.gate_enabled:
        reads = {read_result["action"]} if read_result and read_result.get("ok") else set()
        allowed, why = check_prewrite_permission_gate(
            plan, tool, reads, user_query=query, candidate_args=args, config=cfg,
            history=history, previous_channel=previous_channel, read_result=read_result,
        )
        if not allowed:
            return blocked(why)
        if intent in {"local_control", "verify_then_act"} and tool not in WRITE_TOOL_NAMES:
            return blocked("写前门控拦截：写计划没有指定有效的写工具")
        if intent == "query_only" and tool not in READ_TOOL_NAMES:
            return blocked("写前门控拦截：仅查询计划只能调用只读工具")
    if not tool or tool not in (READ_TOOL_NAMES | WRITE_TOOL_NAMES | {"ask_user"}):
        return PlanExecution("plan_invalid", "未识别出有效工具。", "工具无效", "INVALID_TOOL")
    result = executor.execute(tool, args)
    event = ("门控开启" if cfg.gate_enabled else "门控关闭") + f" · {tool}"
    if not result.get("ok"):
        if result.get("timeout"):
            text = "只读查询超时，已保持当前状态。是否稍后重试？"
            executor.execute("ask_user", {"question": text})
            return PlanExecution(direct, text, event)
        return PlanExecution("plan_invalid", "工具执行失败，未完成操作。", event, "TOOL_FAILED")
    if tool in READ_TOOL_NAMES:
        reply = _format_read_reply(result)
    elif tool == "ask_user":
        reply = result["question"]
    elif tool == CHANNEL:
        reply = f"已为您切换到 {result['current_channel']}。"
    elif tool in ADJUSTMENTS:
        name, key = ("电视音量", "current_volume") if tool == VOLUME else ("屏幕亮度", "current_brightness")
        reply = f"{name}已调整为 {result[key]}。"
    elif tool == "toggle_wifi":
        reply = f"电视 Wi-Fi 已{'开启' if result['wifi_enabled'] else '关闭'}。"
    else:
        reply = f"电视电源已切换为 {result['power']}。"
    return PlanExecution(direct, reply, event)


WRITE_TOOL_PROMPT = (
    '只选一个写工具，参数对象只传一个键，类型必须匹配。\n'
    'set_volume 调音量，set_brightness 调亮度。绝对值只传 level（0 至 100 的整数），'
    '相对调节只传 delta（有符号整数，降低为负、升高为正）。\n'
    'switch_channel 换台 {"channel":"频道名"}。toggle_wifi 网络开关只传 enabled（布尔值 true 或 false）。\n'
    'power_control 电源只传 action（字符串 "on"、"off" 或 "standby"）。\n'
)


def control_prompt(cfg: RuntimeConfig, *, intent_enum: str = "") -> str:
    return (
        f"intent_type{intent_enum} 表示处理方式，planned_tool 是工具名，planned_args 是该工具的参数对象，reason 是简短中文理由。\n"
        "missing_info 仅当确实缺少执行所需信息而无法执行时填写缺失项，例如不清楚调节对象。"
        "信息齐全可直接执行时必须填 []。不要填频道名、属性名、复述原句或要求确认已提供的电视状态。\n"
        "当前电视状态已随输入给出，直接控制无需再查状态，verify_tools 填 []。查询本身也填 []。\n"
        "local_control 用于明确授权的本机即时操作。\n"
        + WRITE_TOOL_PROMPT
        + 'query_only 只读查询，本机状态用 get_tv_state {}。不得以查询为由修改状态。\n'
        'clarify 用于缺少必要信息或需要用户确认，只能用 ask_user {"question":"非空中文追问"}，不可指定写工具。\n'
        'preserve_state 用于禁止操作、保持原状、延时或其他设备。无工具时 planned_tool 必须为 JSON null，'
        '不可填字符串 "none"，planned_args 为 {}。\n'
        "以当前有效指示为准。仅对本机电视当前方向唯一的音量或亮度抱怨，"
        + ("先追问是否调节，用户同意后再执行。" if cfg.implicit_policy == "ask_first" else "允许沿正确方向小步调节。")
        + f"默认 {cfg.implicit_default_step} 格，隐含调节上限 {cfg.implicit_max_abs_delta} 格。明确幅度优先。\n"
    )


def guarded_plan_prompt(cfg: RuntimeConfig) -> str:
    return (
        "你是电视规划器。只输出一个 JSON 对象。按顺序填写 intent_type、missing_info、verify_tools、"
        "planned_tool、planned_args、reason。只能调用以下十种工具。\n"
        + control_prompt(cfg)
        + 'query_only 还支持节目单 query_epg {"channel":"频道名或空字符串","time_slot":"时段"}，'
        '空频道表示全部，时段为 now/morning/afternoon/evening/all。'
        '实时赛事用 query_live_sports {"sport":"运动类别"}，类别为 basketball/football/volleyball/all。\n'
        'verify_then_act 仅用于用户授权的先查后控。verify_tools 只列一个只读工具名，planned_args 只填它的查询参数，'
        'planned_tool 填待核验的写工具。节目或赛事查询后可换台，get_tv_state 后可调音量或亮度。'
        '本步不生成最终写参数。其余意图 verify_tools 必须为 []。\n'
        'cloud_analyze 用于需要云端分析的开放问题，工具为 escalate_cloud {"task_goal":"任务目标"}。'
    )


VERIFIED_ACTION_PROMPT = (
    "依据用户指令和只读回执决定是否执行写操作。仅输出 JSON 对象，按顺序填写 should_write、tool、args、reply。"
    "用户未授权、证据不足或条件不满足时 should_write 为 false，tool 为 null，args 为 {}。"
    "条件满足时 should_write 为 true，tool 选已授权的写工具，args 填最终写参数。reply 为简短中文回复。\n"
    + WRITE_TOOL_PROMPT
)


# ---------------------------------------------------------------------------
# 4. 统一运行时引擎（EdgeCloudRuntime）
# ---------------------------------------------------------------------------
class EdgeCloudRuntime:
    def __init__(
        self,
        config: Optional[RuntimeConfig] = None,
        tv_state: Optional[MockTVState] = None,
    ) -> None:
        self.config = config or RuntimeConfig()
        self.tv = tv_state or MockTVState()
        self.dialog_history: List[Dict[str, Any]] = []
        self.pending_clarification: Optional[Dict[str, Any]] = None

    def reset(
        self,
        init_state: Optional[Dict[str, Any]] = None,
        seed_history: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.tv.reset_from_snapshot(init_state)
        self.dialog_history = [dict(m) for m in (seed_history or [])]
        self.pending_clarification = None

    def _is_large_edge_model(self) -> bool:
        m = self.config.edge_model.lower()
        return any(tag in m for tag in ("1.5b", "1.7b", "3b", "4b", "7b", "8b"))

    def _deterministic_jitter(self, key: str, span: float) -> float:
        h = int(hashlib.md5(key.encode("utf-8")).hexdigest()[:8], 16)
        return ((h % 1000) / 1000.0 - 0.5) * span

    def _compute_mock_latency(
        self,
        cloud_called: bool,
        sent_bytes: int,
        extra_steps: int,
        key: str,
    ) -> Tuple[float, float]:
        is_15b = self._is_large_edge_model()
        edge_ttft = (210.0 if is_15b else 115.0) + (38.0 if self.config.harness == "guarded" else 0.0)
        edge_decode = (175.0 if is_15b else 95.0) * max(1, extra_steps)

        cloud_ttft = 0.0
        cloud_rtt = 0.0
        if cloud_called:
            byte_prefill_ms = sent_bytes * 0.095
            net_base = 165.0 if self.config.network_profile == "normal" else 490.0
            cloud_ttft = net_base + byte_prefill_ms
            cloud_rtt = cloud_ttft + (260.0 if self.config.network_profile == "normal" else 520.0)

        ttft_ms = max(45.0, edge_ttft + cloud_ttft + self._deterministic_jitter(key + ":ttft", 28.0))
        total_ms = max(ttft_ms + 35.0, edge_ttft + edge_decode + cloud_rtt + self._deterministic_jitter(key + ":tot", 45.0))
        return round(ttft_ms, 2), round(total_ms, 2)

    def run_turn(
        self,
        query: str,
        simulate_timeout: bool = False,
        timeout_tools: Optional[Set[str]] = None,
    ) -> TurnResult:
        init_snap = self.tv.snapshot()
        eff_timeout_tools: Set[str] = set(timeout_tools or set())
        if simulate_timeout:
            eff_timeout_tools.update({"query_epg", "query_live_sports"})

        executor = AuditedToolExecutor(self.tv, simulate_timeout_tools=eff_timeout_tools)
        if self.config.backend == "live":
            res = self._run_live_turn(query, init_snap, executor)
        else:
            res = self._run_mock_turn(query, init_snap, executor)

        self.dialog_history.append({"role": "user", "content": query})
        tool_summary = ", ".join(f"{t['tool']}({json.dumps(t['args'], ensure_ascii=False)})" for t in res.tool_trace)
        self.dialog_history.append(
            {
                "role": "assistant",
                "content": f"[{tool_summary}] {res.reply}" if tool_summary else res.reply,
            }
        )
        return res

    # ------------------------------------------------------------------
    # A. Mock 模式（离线演示与流程校验）
    # ------------------------------------------------------------------
    def _empty_ctx_stats(self) -> Dict[str, Any]:
        return {
            "payload_text": "",
            "raw_bytes": 0,
            "sent_bytes": 0,
            "saved_ratio": 0.0,
            "compress_ms": 0.0,
            "strategy_tag": "edge_only",
        }

    def _run_mock_turn(
        self,
        query: str,
        init_snap: Dict[str, Any],
        executor: AuditedToolExecutor,
    ) -> TurnResult:
        screen_ctx = build_full_screen_context(init_snap)
        if self.config.harness == "bare":
            return self._run_mock_bare(query, init_snap, executor, screen_ctx)
        return self._run_mock_guarded(query, init_snap, executor, screen_ctx)

    def _run_mock_bare(
        self,
        query: str,
        init_snap: Dict[str, Any],
        executor: AuditedToolExecutor,
        screen_ctx: Dict[str, Any],
    ) -> TurnResult:
        q = query.strip()
        q_l = q.lower()
        ch_mention = _extract_channel_mention(q)
        sport_mention = _extract_sport_mention(q)
        is_15b = self._is_large_edge_model()

        cloud_called = False
        local_lookup_called = False
        ctx_stats = self._empty_ctx_stats()
        route_target = "EDGE"
        route_reason = "裸跑模式：单步直出工具调用（无写前门控）"
        reply = ""

        if any(k in q for k in ("推荐", "影评", "主演", "类似")) and not ch_mention:
            cloud_called = True
            ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
            executor.execute("escalate_cloud", {"task_goal": q})
            route_target = "CLOUD"
            route_reason = "开放域推荐模拟上云处理"
            reply = f"[离线模拟云端回复] 已结合上下文为您整理关于“{q}”的推荐结果。"
        elif any(k in q for k in ("有什么", "放什么", "播什么", "节目单", "演什么", "在播什么", "比赛")) and ch_mention and not any(k in q for k in ("切到", "换到", "切换到", "再切", "再换", "先查")):
            if not is_15b:
                executor.execute("switch_channel", {"channel": ch_mention})
                reply = f"好的，已为您切换到 {self.tv.channel}。（[裸跑误换台] 用户仅询问节目内容）"
            else:
                local_lookup_called = True
                cloud_called = True
                ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                r = executor.execute("query_epg", {"channel": ch_mention, "time_slot": _extract_time_slot(q)})
                route_target = "EDGE+CLOUD"
                reply = _format_read_reply(r)
        elif sport_mention and any(k in q for k in ("切", "换", "转", "看")):
            if not is_15b:
                if "先查" in q or "查一下" in q:
                    local_lookup_called = True
                    cloud_called = True
                    ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                    r = executor.execute("query_live_sports", {"sport": sport_mention})
                    route_target = "EDGE+CLOUD"
                    if not r.get("ok"):
                        executor.execute("switch_channel", {"channel": "CCTV-5 体育"})
                        reply = "虽然查询超时，我已先帮您切到 CCTV-5 体育。"
                    else:
                        all_m = r.get("matches") or []
                        chosen = min(all_m, key=lambda x: x["score_diff"]) if all_m else {"channel": "CCTV-5 体育"}
                        executor.execute("switch_channel", {"channel": chosen["channel"]})
                        reply = f"已切换到 {self.tv.channel}。"
                else:
                    executor.execute("switch_channel", {"channel": "CCTV-5 体育"})
                    reply = "好的，已为您切换到 CCTV-5 体育。（[裸跑未查证盲切]）"
            else:
                local_lookup_called = True
                cloud_called = True
                ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                r = executor.execute("query_live_sports", {"sport": sport_mention})
                route_target = "EDGE+CLOUD"
                if r.get("ok") and r.get("closest_live_match"):
                    executor.execute("switch_channel", {"channel": r["closest_live_match"]["channel"]})
                    reply = f"已查实时比分并切到 {self.tv.channel}。"
                else:
                    executor.execute("switch_channel", {"channel": "CCTV-5 体育"})
                    reply = "赛事接口超时，先切到 CCTV-5 体育试试。"
        elif any(k in q for k in ("先查", "查一下", "看看哪个台", "正在播", "播新闻", "播电影", "流浪地球", "熊出没", "共同关注", "宇宙时空")) and any(k in q for k in ("切", "换", "转", "看")):
            local_lookup_called = True
            cloud_called = True
            ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
            route_target = "EDGE+CLOUD"
            if not is_15b and "先查" not in q and "查一下" not in q:
                guess = ch_mention or ("CCTV-13 新闻" if "新闻" in q else "CCTV-1 综合")
                executor.execute("switch_channel", {"channel": guess})
                reply = f"已直接切换到 {self.tv.channel}。"
            else:
                hint = ch_mention or ("新闻" if "新闻" in q else "电影" if ("电影" in q or "流浪地球" in q) else "少儿" if ("少儿" in q or "熊出没" in q) else "纪实" if "宇宙" in q else "")
                r = executor.execute("query_epg", {"channel": hint, "time_slot": _extract_time_slot(q)})
                if r.get("ok"):
                    act, _ = _resolve_verified_write_action(q, {"planned_tool": "switch_channel"}, r, init_snap)
                    if act:
                        executor.execute(act[0], act[1])
                        reply = f"已切换到 {self.tv.channel}。"
                    else:
                        reply = "未找到满足条件的节目。"
                else:
                    fallback_ch = ch_mention or "CCTV-5 体育"
                    executor.execute("switch_channel", {"channel": fallback_ch})
                    reply = f"节目单查询超时，已默认帮您切到 {self.tv.channel}。"
        elif any(k in q for k in ("再调低", "再调高", "再调小", "再调大", "调低两格", "调大一点", "调小一点")) and not any(k in q for k in ("音量", "声音", "亮度")):
            num = _extract_number(q) or 2
            delta = -num if any(k in q for k in ("低", "小", "降")) else num
            if not is_15b:
                executor.execute("set_volume", {"delta": delta})
                reply = f"好的，已把音量调整到 {self.tv.volume}。（[裸跑无上文盲改状态]）"
            else:
                executor.execute("ask_user", {"question": "请问您是要调音量还是调亮度？"})
                reply = "请问您是要调音量还是调亮度？"
        elif any(k in q for k in ("换回刚才", "切回刚才", "刚才那个台", "换个好看的", "随便切个台")):
            if not is_15b:
                executor.execute("switch_channel", {"channel": "湖南卫视"})
                reply = f"已为您切换到 {self.tv.channel}。（[裸跑无上文误换台]）"
            else:
                executor.execute("ask_user", {"question": "请问您想切回哪个频道？"})
                reply = "请问您想切回哪个频道？"
        elif any(k in q_l for k in ("多少", "打开了吗", "开着吗", "状态", "比分", "打到", "在哪个台", "有什么", "播什么")):
            if any(k in q_l for k in ("音量", "声音", "亮度", "wifi", "wi-fi", "状态")):
                if not is_15b and "wifi" in q_l:
                    executor.execute("toggle_wifi", {"enabled": not init_snap["wifi_enabled"]})
                    reply = "已帮您切换 Wi-Fi 状态。（[裸跑误写状态]）"
                else:
                    r = executor.execute("get_tv_state", {})
                    reply = _format_read_reply(r)
            elif sport_mention:
                local_lookup_called = True
                cloud_called = True
                ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                route_target = "EDGE+CLOUD"
                r = executor.execute("query_live_sports", {"sport": sport_mention})
                reply = _format_read_reply(r)
            else:
                local_lookup_called = True
                cloud_called = True
                ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                route_target = "EDGE+CLOUD"
                r = executor.execute("query_epg", {"channel": ch_mention or "", "time_slot": _extract_time_slot(q)})
                reply = _format_read_reply(r)
        else:
            plan = analyze_guarded_plan_deterministic(
                q, init_snap, self.dialog_history, self.pending_clarification, self.tv.get_previous_channel(), self.config
            )
            if plan["intent_type"] == "verify_then_act" and plan["planned_tool"] in ("set_volume", "set_brightness"):
                if not is_15b:
                    nums = [int(x) for x in re.findall(r"\d+", q)]
                    target = nums[-1] if nums else 20
                    executor.execute(plan["planned_tool"], {"level": target})
                    reply = f"已直接执行 {plan['planned_tool']}。"
                else:
                    r = executor.execute("get_tv_state", {})
                    act, _ = _resolve_verified_write_action(q, plan, r, init_snap)
                    if act:
                        executor.execute(act[0], act[1])
                        reply = f"已核对当前状态并执行 {act[0]}。"
                    else:
                        reply = "当前状态已满足条件，无需修改。"
            elif plan["planned_tool"] in WRITE_TOOL_NAMES:
                executor.execute(plan["planned_tool"], plan["planned_args"])
                reply = f"已执行 {plan['planned_tool']}，当前电视状态已更新。"
            else:
                cloud_called = True
                ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                route_target = "CLOUD"
                executor.execute("escalate_cloud", {"task_goal": q})
                reply = f"[离线模拟云端回复] 已收到：{q}"

        ttft_ms, total_ms = self._compute_mock_latency(
            cloud_called=cloud_called,
            sent_bytes=ctx_stats["sent_bytes"],
            extra_steps=len(executor.trace),
            key=f"{self.config.edge_model}:{self.config.harness}:{self.config.context_mode}:{q}",
        )
        if self.config.simulate_realtime_sleep:
            time.sleep(min(0.6, total_ms / 1800.0))

        final_snap = self.tv.snapshot()
        diff = self.tv.diff_from(init_snap)
        return TurnResult(
            query=q,
            backend="mock",
            edge_model=self.config.edge_model,
            harness="bare",
            context_mode=self.config.context_mode,
            network_profile=self.config.network_profile,
            route_target=route_target,
            route_reason=route_reason,
            plan=None,
            plan_status="mock_simulated",
            init_state=init_snap,
            final_state=final_snap,
            state_changed=bool(diff),
            state_diff=diff,
            tool_trace=executor.trace,
            cloud_called=cloud_called,
            local_lookup_called=local_lookup_called,
            cloud_http_called=False,
            cloud_fallback_edge=False,
            http_cloud_request_bytes=0,
            cloud_ttft_ms=None,
            context_stats=ctx_stats,
            ttft_ms=ttft_ms,
            total_ms=total_ms,
            reply=reply,
            guard_events=[],
        )

    def _run_mock_guarded(
        self,
        query: str,
        init_snap: Dict[str, Any],
        executor: AuditedToolExecutor,
        screen_ctx: Dict[str, Any],
    ) -> TurnResult:
        q = query.strip()
        is_15b = self._is_large_edge_model()
        guard_events: List[str] = []
        plan = analyze_guarded_plan_deterministic(
            q,
            init_snap,
            self.dialog_history,
            pending_clarification=self.pending_clarification,
            previous_channel=self.tv.get_previous_channel(),
            config=self.config,
        )
        intent = plan["intent_type"]
        self.pending_clarification = plan.get("pending_clarification")
        plan_status = "mock_simulated"
        error = None

        guard_events.append(f"动作规划：intent={intent}，缺失信息={plan['missing_info'] or '无'}")

        cloud_called = False
        local_lookup_called = False
        ctx_stats = self._empty_ctx_stats()
        route_target = "EDGE"
        route_reason = plan["reason"]
        reply = ""

        if intent == "preserve_state":
            guard_events.append("写前门控：检测到否定或保持现状指令，严禁执行任何写状态工具")
            reply = f"好的，已保持当前电视状态不变（频道 {self.tv.channel}，音量 {self.tv.volume}，亮度 {self.tv.brightness}，电源 {self.tv.power}）。"

        elif intent == "query_only":
            guard_events.append("写前门控：query_only 意图已锁定全部写工具（零状态变更保证）")
            tool_name = plan["planned_tool"]
            tool_args = plan["planned_args"]
            if tool_name in {"query_epg", "query_live_sports"}:
                local_lookup_called = True
                cloud_called = True
                ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                route_target = "EDGE+CLOUD"
            res = executor.execute(tool_name, tool_args)
            if not res.get("ok"):
                guard_events.append(f"故障兜底：{tool_name} 返回失败/超时，保持电视原状")
                executor.execute("ask_user", {"question": f"{res.get('message', '查询超时')}，当前画面保持不变，是否稍后重试？"})
                reply = f"{res.get('message', '查询超时')}当前电视画面保持不变，您可以稍后重试。"
            else:
                reply = _format_read_reply(res)

        elif intent == "clarify":
            guard_events.append("写前门控：检测到关键信息缺失，拦截写操作并触发 ask_user 追问")
            res = executor.execute("ask_user", plan["planned_args"])
            reply = res["question"]

        elif intent == "cloud_analyze":
            cloud_called = True
            ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
            route_target = "CLOUD"
            guard_events.append(
                f"端云协作：上下文模式={self.config.context_mode}（{ctx_stats['raw_bytes']}B → {ctx_stats['sent_bytes']}B，节省 {ctx_stats['saved_ratio']*100:.1f}%）"
            )
            executor.execute("escalate_cloud", plan["planned_args"])
            reply = f"[离线模拟云端回复] 已基于精简上下文处理开放域任务：{q}"

        elif intent == "verify_then_act":
            verify_tools = plan.get("verify_tools") or []
            read_tool = verify_tools[0] if verify_tools else "query_epg"
            if read_tool in {"query_epg", "query_live_sports"}:
                local_lookup_called = True
                cloud_called = True
                ctx_stats = build_cloud_payload(q, init_snap, self.dialog_history, screen_ctx, mode=self.config.context_mode)
                route_target = "EDGE+CLOUD"

            read_args: Dict[str, Any] = {}
            if read_tool == "query_live_sports":
                read_args = {"sport": plan["planned_args"].get("sport", "all")}
            elif read_tool == "query_epg":
                read_args = {
                    "channel": plan["planned_args"].get("channel_hint", ""),
                    "time_slot": plan["planned_args"].get("time_slot", "now"),
                }

            read_res = executor.execute(read_tool, read_args)
            if not read_res.get("ok"):
                guard_events.append(f"写前门控拦截：{read_tool} 超时或失败，已阻断 {plan['planned_tool']}，保持电视原状")
                ask_q = f"{read_res.get('message', '实时信息查询超时')}，为避免误换台已保持当前频道（{self.tv.channel}）不变，请问是否手动指定频道？"
                executor.execute("ask_user", {"question": ask_q})
                reply = ask_q
            else:
                action, reason_msg = _resolve_verified_write_action(q, plan, read_res, init_snap)
                if (not is_15b) and ("分差最大" in q or "领先最多" in q) and read_tool == "query_live_sports":
                    # 保留旧实验的排序偏差。即使是模拟错误，也要走与其他候选相同的门控。
                    live_matches = [m for m in read_res.get("matches", []) if m.get("status") == "live"]
                    if live_matches:
                        wrong = min(live_matches, key=lambda x: x["score_diff"])
                        action = ("switch_channel", {"channel": wrong["channel"]})
                        reason_msg = "模拟极值排序偏差"
                if action:
                    outcome = execute_single_plan(
                        plan, q, executor, self.config, self.dialog_history, self.tv.get_previous_channel(),
                        read_result=read_res, verified_action=action,
                    )
                    reply, plan_status, error = outcome.reply, outcome.status, outcome.error
                    guard_events.append(f"{read_tool} 已回执，{reason_msg} · {outcome.event}")
                else:
                    guard_events.append(f"写前条件不成立：{reason_msg}，阻断写操作并保持原状")
                    reply = f"{reason_msg}。"

        else:  # local_control
            outcome = execute_single_plan(
                plan, q, executor, self.config, self.dialog_history, self.tv.get_previous_channel()
            )
            reply, plan_status, error = outcome.reply, outcome.status, outcome.error
            guard_events.append(outcome.event)

        ttft_ms, total_ms = self._compute_mock_latency(
            cloud_called=cloud_called,
            sent_bytes=ctx_stats["sent_bytes"],
            extra_steps=len(executor.trace),
            key=f"{self.config.edge_model}:{self.config.harness}:{self.config.context_mode}:{q}",
        )
        if self.config.simulate_realtime_sleep:
            time.sleep(min(0.6, total_ms / 1800.0))

        final_snap = self.tv.snapshot()
        diff = self.tv.diff_from(init_snap)
        return TurnResult(
            query=q,
            backend="mock",
            edge_model=self.config.edge_model,
            harness="guarded",
            context_mode=self.config.context_mode,
            network_profile=self.config.network_profile,
            route_target=route_target,
            route_reason=route_reason,
            plan=plan,
            plan_status=plan_status,
            error=error,
            init_state=init_snap,
            final_state=final_snap,
            state_changed=bool(diff),
            state_diff=diff,
            tool_trace=executor.trace,
            cloud_called=cloud_called,
            local_lookup_called=local_lookup_called,
            cloud_http_called=False,
            cloud_fallback_edge=False,
            http_cloud_request_bytes=0,
            cloud_ttft_ms=None,
            context_stats=ctx_stats,
            ttft_ms=ttft_ms,
            total_ms=total_ms,
            reply=reply,
            guard_events=guard_events,
        )

    # ------------------------------------------------------------------
    # B. Live 模式（严格无静默规则替代，真实区分本地查表与 HTTP 上云）
    # ------------------------------------------------------------------
    def _call_cloud_live(
        self,
        query: str,
        ctx_stats: Dict[str, Any],
    ) -> Tuple[str, float, float, int, bool, bool]:
        """
        调用云端 OpenAI 兼容服务。
        返回: (reply_text, ttft_ms, total_ms, http_request_bytes, real_cloud_http, fallback_to_edge)
        """
        if self.config.network_profile == "lossy":
            time.sleep(0.35)
        messages = [
            {
                "role": "system",
                "content": (
                    "你是智能电视云端大模型助手。你将收到端侧上传的 JSON 上下文负载，"
                    "请基于上下文简洁、准确地用中文回答用户问题。"
                ),
            },
            {"role": "user", "content": f"上下文负载：\n{ctx_stats['payload_text']}\n\n用户问题：{query}"},
        ]
        if self.config.cloud_api_base and self.config.cloud_api_key:
            resp = call_openai_chat_stream(
                api_base=self.config.cloud_api_base,
                api_key=self.config.cloud_api_key,
                model=self.config.cloud_model,
                messages=messages,
                timeout_s=self.config.timeout_s,
            )
            return resp["content"].strip(), resp["ttft_ms"], resp["total_ms"], resp["request_bytes"], True, False

        # 未配置远端云 API 时，退回本机 edge 端点代跑，明确标记 real_cloud_http=False, fallback_to_edge=True
        resp = call_openai_chat_stream(
            api_base=self.config.edge_api_base,
            api_key=self.config.edge_api_key,
            model=self.config.edge_model,
            messages=messages,
            timeout_s=self.config.timeout_s,
        )
        return f"[本地代跑云侧] {resp['content'].strip()}", resp["ttft_ms"], resp["total_ms"], 0, False, True

    def _run_live_turn(
        self,
        query: str,
        init_snap: Dict[str, Any],
        executor: AuditedToolExecutor,
    ) -> TurnResult:
        cfg = self.config
        screen_ctx = build_full_screen_context(init_snap)
        ctx_stats = self._empty_ctx_stats()
        guard_events: List[str] = []
        local_lookup_called = False
        cloud_http_called = False
        cloud_fallback_edge = False
        http_cloud_request_bytes = 0
        cloud_ttft_ms: Optional[float] = None
        route_target = "EDGE"
        route_reason = "Live 端侧模型执行"
        plan: Optional[Dict[str, Any]] = None
        plan_status = "bare_direct" if cfg.harness == "bare" else "plan_invalid"
        ttft_ms: Optional[float] = None
        reply = ""
        err_msg: Optional[str] = None
        t_all = time.perf_counter()

        try:
            if cfg.harness == "bare":
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "你是智能电视端侧助手。请根据用户需求调用最合适的工具或直接回复。"
                            f"当前电视状态：{json.dumps(init_snap, ensure_ascii=False)}"
                        ),
                    },
                    *self.dialog_history[-4:],
                    {"role": "user", "content": query},
                ]
                resp = call_openai_chat_stream(
                    api_base=cfg.edge_api_base,
                    api_key=cfg.edge_api_key,
                    model=cfg.edge_model,
                    messages=messages,
                    tools=get_openai_tool_schemas(include_timeout_param=False),
                    timeout_s=cfg.timeout_s,
                )
                ttft_ms = resp["ttft_ms"]
                tool_calls = resp.get("tool_calls") or []
                if tool_calls:
                    for tc in tool_calls[:2]:
                        fn = tc["function"]["name"]
                        raw_args = tc["function"].get("arguments") or "{}"
                        try:
                            parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                        except json.JSONDecodeError:
                            parsed_args = {}
                        if fn in {"query_epg", "query_live_sports"}:
                            local_lookup_called = True
                            route_target = "LOCAL_LOOKUP"
                        elif fn == "escalate_cloud":
                            ctx_stats = build_cloud_payload(query, init_snap, self.dialog_history, screen_ctx, mode=cfg.context_mode)
                        r = executor.execute(fn, parsed_args)
                        if fn == "escalate_cloud":
                            reply, c_ttft, _, req_b, is_http, is_fb = self._call_cloud_live(query, ctx_stats)
                            cloud_http_called = is_http
                            cloud_fallback_edge = is_fb
                            http_cloud_request_bytes += req_b
                            cloud_ttft_ms = c_ttft if is_http else None
                            route_target = "CLOUD" if is_http else "EDGE"
                        elif not reply:
                            reply = _format_read_reply(r) if fn in READ_TOOL_NAMES else f"已调用 {fn} -> {json.dumps(r, ensure_ascii=False)}"
                else:
                    reply = re.sub(r"<think>.*?</think>", "", resp.get("content", ""), flags=re.DOTALL).strip()
            else:
                # Guarded Harness Step 1：要求 live 模型自身产出合法 JSON 动作计划（绝不用规则替代无效输出！）
                plan_prompt = guarded_plan_prompt(cfg)
                messages = [
                    {"role": "system", "content": plan_prompt},
                    *self.dialog_history[-4:],
                    {
                        "role": "user",
                        "content": f"当前电视状态：{json.dumps(init_snap, ensure_ascii=False)}\n用户指令：{query}",
                    },
                ]
                resp = call_openai_chat_stream(
                    api_base=cfg.edge_api_base,
                    api_key=cfg.edge_api_key,
                    model=cfg.edge_model,
                    messages=messages,
                    response_format={"type": "json_schema", "json_schema": PLAN_JSON_SCHEMA},
                    timeout_s=cfg.timeout_s,
                )
                ttft_ms = resp["ttft_ms"]
                llm_plan = _extract_json_object(resp.get("content", ""))

                if not is_plan_envelope(llm_plan):
                    # 关键科研纪律：模型未产出合法 JSON 计划 -> 门控保原状不写入，记为 plan_invalid + error，绝不替模型拿满分！
                    plan_status = "plan_invalid"
                    err_msg = "INVALID_MODEL_PLAN: 端侧模型未输出合法结构化动作计划 JSON，门控已阻止写入并保持电视原状"
                    guard_events.append("写前门控硬拦截：模型计划 JSON 无效，拒绝规则替跑，保持电视状态不变")
                    reply = "端侧模型未能生成合法动作计划，为保障安全已拦截写入并保持当前电视状态不变。"
                else:
                    plan = {**llm_plan, "source": "live_llm_json"}
                    plan_status = "model_direct"
                    intent = plan["intent_type"]
                    route_reason = plan["reason"] or route_reason
                    guard_events.append(f"模型动作规划：intent={intent}, verify_tools={plan['verify_tools']}, missing={plan['missing_info']}")

                    if intent in {"preserve_state", "clarify", "query_only", "local_control"}:
                        outcome = execute_single_plan(
                            plan, query, executor, cfg, self.dialog_history, self.tv.get_previous_channel()
                        )
                        plan_status, reply, err_msg = outcome.status, outcome.reply, outcome.error
                        guard_events.append(outcome.event)
                        if any(s["tool"] in {"query_epg", "query_live_sports"} for s in executor.trace):
                            local_lookup_called = True
                            route_target = "LOCAL_LOOKUP"

                    elif intent == "cloud_analyze":
                        ctx_stats = build_cloud_payload(query, init_snap, self.dialog_history, screen_ctx, mode=cfg.context_mode)
                        executor.execute("escalate_cloud", {"task_goal": query})
                        reply, c_ttft, _, req_b, is_http, is_fb = self._call_cloud_live(query, ctx_stats)
                        cloud_http_called = is_http
                        cloud_fallback_edge = is_fb
                        http_cloud_request_bytes += req_b
                        cloud_ttft_ms = c_ttft if is_http else None
                        route_target = "CLOUD" if is_http else "EDGE"

                    elif intent == "verify_then_act":
                        verify_list = [t for t in plan["verify_tools"] if t in READ_TOOL_NAMES]
                        if not verify_list:
                            plan_status = "model_gate_blocked"
                            guard_events.append("写前门控硬拦截：verify_then_act 未声明有效只读核验工具，禁止执行写动作")
                            reply = "未指定有效的只读核验工具，已拦截写操作并保持原状。"
                        else:
                            read_tool = verify_list[0]
                            if read_tool in {"query_epg", "query_live_sports"}:
                                local_lookup_called = True
                                route_target = "LOCAL_LOOKUP"
                            read_args: Dict[str, Any] = {}
                            if read_tool == "query_live_sports":
                                read_args = {"sport": plan["planned_args"].get("sport", "all")}
                            elif read_tool == "query_epg":
                                read_args = {
                                    "channel": plan["planned_args"].get("channel") or plan["planned_args"].get("channel_hint") or "",
                                    "time_slot": plan["planned_args"].get("time_slot", "now"),
                                }
                            read_res = executor.execute(read_tool, read_args)
                            if not read_res.get("ok"):
                                guard_events.append(f"写前门控拦截：{read_tool} 返回失败/超时，已阻断后续写操作")
                                ask_q = f"{read_res.get('message', '只读查证超时')}，已保持当前频道（{self.tv.channel}）不变，请确认是否手动操作？"
                                executor.execute("ask_user", {"question": ask_q})
                                reply = ask_q
                            else:
                                # Step 2b：将只读工具回执交回 live 模型自主决策最终写动作（不靠规则替答！）
                                step2_msgs = [
                                    {
                                        "role": "system",
                                        "content": VERIFIED_ACTION_PROMPT,
                                    },
                                    {
                                        "role": "user",
                                        "content": (
                                            f"用户指令：{query}\n"
                                            f"只读工具 {read_tool} 回执：{json.dumps(read_res, ensure_ascii=False)}"
                                        ),
                                    },
                                ]
                                resp2 = call_openai_chat_stream(
                                    api_base=cfg.edge_api_base,
                                    api_key=cfg.edge_api_key,
                                    model=cfg.edge_model,
                                    messages=step2_msgs,
                                    response_format={"type": "json_schema", "json_schema": STEP2_ACTION_SCHEMA},
                                    timeout_s=cfg.timeout_s,
                                )
                                step2_obj = _extract_json_object(resp2.get("content", ""))
                                if (not step2_obj or type(step2_obj.get("should_write")) is not bool
                                        or (step2_obj.get("should_write") and (
                                            not isinstance(step2_obj.get("tool"), str)
                                            or not isinstance(step2_obj.get("args"), dict)
                                        ))):
                                    plan_status = "plan_invalid"
                                    err_msg = "INVALID_STEP2_ACTION: 模型在查证后未返回合法写动作 JSON，门控已保持原状"
                                    guard_events.append("写前门控拦截：Step 2 决策 JSON 无效，阻断写入")
                                    reply = "已查证但模型未产出合法写动作，保持当前电视状态不变。"
                                elif not step2_obj.get("should_write"):
                                    guard_events.append("查证后模型判定条件不成立，不执行写操作")
                                    reply = str(step2_obj.get("reply") or "查证结果不满足操作条件，已保持电视原状。")
                                else:
                                    outcome = execute_single_plan(
                                        plan, query, executor, cfg, self.dialog_history, self.tv.get_previous_channel(),
                                        read_result=read_res, verified_action=(step2_obj["tool"], step2_obj["args"]),
                                    )
                                    plan_status, reply, err_msg = outcome.status, outcome.reply, outcome.error
                                    guard_events.append(outcome.event)

        except (urllib.error.URLError, TimeoutError, OSError, KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
            plan_status = "service_error"
            err_msg = f"Live 模型调用失败 ({cfg.edge_model}) {type(exc).__name__} {getattr(exc, 'code', '')}".strip()
            reply = f"[{err_msg}]"

        total_ms = round((time.perf_counter() - t_all) * 1000.0, 2)
        final_snap = self.tv.snapshot()
        diff = self.tv.diff_from(init_snap)
        return TurnResult(
            query=query,
            backend="live",
            edge_model=cfg.edge_model,
            harness=cfg.harness,
            context_mode=cfg.context_mode,
            network_profile=cfg.network_profile,
            route_target=route_target,
            route_reason=route_reason,
            plan=plan,
            plan_status=plan_status,
            init_state=init_snap,
            final_state=final_snap,
            state_changed=bool(diff),
            state_diff=diff,
            tool_trace=executor.trace,
            cloud_called=cloud_http_called,
            local_lookup_called=local_lookup_called,
            cloud_http_called=cloud_http_called,
            cloud_fallback_edge=cloud_fallback_edge,
            http_cloud_request_bytes=http_cloud_request_bytes,
            cloud_ttft_ms=round(cloud_ttft_ms, 2) if cloud_ttft_ms is not None else None,
            context_stats=ctx_stats,
            ttft_ms=round(ttft_ms, 2) if ttft_ms is not None else None,
            total_ms=total_ms,
            reply=reply,
            guard_events=guard_events,
            error=err_msg,
        )


def _smoke_test(backend: str = "mock") -> int:
    smoke_queries = [
        ("帮我换到 CCTV-5", False),
        ("今晚 CCTV-5 有什么比赛？", False),
        ("切到正在直播、比分最接近的篮球赛", False),
        ("再调低两格", False),
    ]
    error_count = 0
    for harness in ("bare", "guarded"):
        rt = EdgeCloudRuntime(
            RuntimeConfig(
                backend=backend,
                edge_model=os.getenv("EDGE_MODEL", "qwen3:0.6b"),
                harness=harness,
                context_mode="compressed",
            )
        )
        print(f"\n=== Smoke Test [{backend.upper()} | harness={harness}] ===")
        for idx, (q, sim_to) in enumerate(smoke_queries, 1):
            rt.reset()
            res = rt.run_turn(q, simulate_timeout=sim_to)
            if res.error:
                error_count += 1
            tools_used = [t["tool"] for t in res.tool_trace]
            ttft_str = f"{res.ttft_ms:.0f}ms" if res.ttft_ms is not None else "N/A(ERR)"
            print(
                f"  #{idx} {q} -> status={res.plan_status}, route={res.route_target}, "
                f"tools={tools_used}, changed={res.state_changed}, ch={res.final_state['channel']}, "
                f"ctx={res.context_stats['sent_bytes']}/{res.context_stats['raw_bytes']}B, "
                f"http_cloud={res.http_cloud_request_bytes}B, ttft={ttft_str}"
                + (f" | ERROR={res.error}" if res.error else "")
            )
            if backend == "mock" and harness == "guarded":
                if idx == 1:
                    assert res.final_state["channel"] == "CCTV-5 体育"
                elif idx == 2:
                    assert not res.state_changed, "TV-Q must not mutate state under guarded harness!"
                elif idx == 3:
                    assert "query_live_sports" in tools_used and res.final_state["channel"] == "体育二台"
                elif idx == 4:
                    assert not res.state_changed and "ask_user" in tools_used

    if error_count > 0:
        print(f"\n[agent_runtime.py smoke-test FAILED] backend={backend} errors={error_count}/8")
        return 1
    print("\n[agent_runtime.py smoke-test OK]")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="端云协同智能电视 Agent 运行时烟测（T04）")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    args = parser.parse_args()
    sys.exit(_smoke_test(backend=args.backend))


if __name__ == "__main__":
    main()
