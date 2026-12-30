#!/usr/bin/env python3
"""
智能电视三类标准工具定义与写前审计封装（T02）。

工具严格分为三类，且工具名与必填参数与 `rust_openjiuwen_demo/tv_edge_agent.rs` 1:1 对齐：
1. 只读查询工具（is_write=False, category="read"）：
   - get_tv_state()
   - query_epg(channel, time_slot, simulate_timeout)
   - query_live_sports(sport, simulate_timeout)
2. 状态修改工具（is_write=True, category="write"）：
   - switch_channel(channel)
   - set_volume(level, delta)
   - set_brightness(level, delta)
   - toggle_wifi(enabled)
   - power_control(action)
3. 交互与协作兜底工具（is_write=False, category="interaction"）：
   - ask_user(question)
   - escalate_cloud(task_goal)
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set

from tv_demo.simulator.tv_state import (
    OFFLINE_EPG,
    OFFLINE_LIVE_SPORTS,
    MockTVState,
    get_epg_entry,
    normalize_channel_name,
)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: str  # "read" | "write" | "interaction"
    is_write: bool
    description: str
    parameters: Dict[str, Any]
    handler: Callable[[MockTVState, Dict[str, Any], bool], Dict[str, Any]]

    def to_openai_schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


# ---------------------------------------------------------------------------
# 1. 只读查询工具（禁止修改 MockTVState）
# ---------------------------------------------------------------------------
def _handle_get_tv_state(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = args, force_timeout
    return {
        "ok": True,
        "action": "get_tv_state",
        "tv_state": state.snapshot(),
    }


def _handle_query_epg(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = state
    simulate_timeout = bool(args.get("simulate_timeout", False)) or force_timeout
    if simulate_timeout:
        return {
            "ok": False,
            "action": "query_epg",
            "timeout": True,
            "error": "EPG_QUERY_TIMEOUT",
            "message": "节目单查询超时，未获取到最新节目信息。",
        }

    raw_channel = str(args.get("channel") or "").strip()
    time_slot = str(args.get("time_slot") or "now").strip().lower()
    if time_slot not in {"now", "morning", "afternoon", "evening", "all"}:
        time_slot = "now"

    if raw_channel:
        entry = get_epg_entry(raw_channel)
        if not entry:
            # 支持按类型关键字筛选（如 "新闻" / "电影" / "少儿" / "体育"）
            matched = []
            for ch in OFFLINE_EPG:
                if raw_channel in ch["channel_name"] or raw_channel in ch["category"]:
                    matched.append(
                        {
                            "channel": ch["channel_name"],
                            "category": ch["category"],
                            "slot": time_slot,
                            "schedule": ch["slots"] if time_slot == "all" else ch["slots"][time_slot],
                        }
                    )
            if matched:
                return {
                    "ok": True,
                    "action": "query_epg",
                    "query": {"channel": raw_channel, "time_slot": time_slot},
                    "results": matched,
                }
            return {
                "ok": False,
                "action": "query_epg",
                "error": "CHANNEL_NOT_FOUND",
                "message": f"未找到频道“{raw_channel}”的节目单。",
            }
        return {
            "ok": True,
            "action": "query_epg",
            "channel": entry["channel_name"],
            "category": entry["category"],
            "time_slot": time_slot,
            "schedule": entry["slots"] if time_slot == "all" else entry["slots"][time_slot],
        }

    # 未指定频道时返回全频道当前/指定时段摘要
    summary = [
        {
            "channel": ch["channel_name"],
            "category": ch["category"],
            "schedule": ch["slots"] if time_slot == "all" else ch["slots"][time_slot],
        }
        for ch in OFFLINE_EPG
    ]
    return {
        "ok": True,
        "action": "query_epg",
        "time_slot": time_slot,
        "results": summary,
    }


def _handle_query_live_sports(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = state
    simulate_timeout = bool(args.get("simulate_timeout", False)) or force_timeout
    if simulate_timeout:
        return {
            "ok": False,
            "action": "query_live_sports",
            "timeout": True,
            "error": "SPORTS_QUERY_TIMEOUT",
            "message": "实时赛事接口查询超时，无法核验当前直播比分与频道。",
        }

    sport_raw = str(args.get("sport") or "all").strip().lower()
    sport_alias = {
        "篮球": "basketball",
        "nba": "basketball",
        "cba": "basketball",
        "basketball": "basketball",
        "足球": "football",
        "英超": "football",
        "中超": "football",
        "西甲": "football",
        "football": "football",
        "soccer": "football",
        "排球": "volleyball",
        "女排": "volleyball",
        "volleyball": "volleyball",
        "all": "all",
        "全部": "all",
        "": "all",
    }
    sport = sport_alias.get(sport_raw, sport_raw)
    matches = [
        m for m in OFFLINE_LIVE_SPORTS
        if sport == "all" or m["sport"] == sport
    ]
    live_matches = [m for m in matches if m["status"] == "live"]
    closest_live = min(live_matches, key=lambda m: m["score_diff"]) if live_matches else None
    return {
        "ok": True,
        "action": "query_live_sports",
        "sport": sport,
        "matches": matches,
        "live_count": len(live_matches),
        "closest_live_match": closest_live,
    }


# ---------------------------------------------------------------------------
# 2. 状态修改工具（写入审计日志）
# ---------------------------------------------------------------------------
def _handle_switch_channel(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = force_timeout
    raw_ch = str(args.get("channel") or "").strip()
    if not raw_ch:
        return {"ok": False, "action": "switch_channel", "error": "MISSING_CHANNEL"}
    canon = normalize_channel_name(raw_ch)
    diff = state.apply_changes("switch_channel", {"channel": canon, "current_app": "电视直播"})
    return {
        "ok": True,
        "action": "switch_channel",
        "current_channel": state.channel,
        "state_diff": diff,
    }


def _handle_set_volume(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = force_timeout
    level = args.get("level")
    delta = args.get("delta")
    if level is not None:
        target = max(0, min(100, int(level)))
    elif delta is not None:
        target = max(0, min(100, state.volume + int(delta)))
    else:
        return {"ok": False, "action": "set_volume", "error": "MISSING_VOLUME_PARAM"}
    diff = state.apply_changes("set_volume", {"volume": target})
    return {
        "ok": True,
        "action": "set_volume",
        "current_volume": state.volume,
        "state_diff": diff,
    }


def _handle_set_brightness(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = force_timeout
    level = args.get("level")
    delta = args.get("delta")
    if level is not None:
        target = max(0, min(100, int(level)))
    elif delta is not None:
        target = max(0, min(100, state.brightness + int(delta)))
    else:
        return {"ok": False, "action": "set_brightness", "error": "MISSING_BRIGHTNESS_PARAM"}
    diff = state.apply_changes("set_brightness", {"brightness": target})
    return {
        "ok": True,
        "action": "set_brightness",
        "current_brightness": state.brightness,
        "state_diff": diff,
    }


def _handle_toggle_wifi(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = force_timeout
    if "enabled" not in args or args["enabled"] is None:
        return {"ok": False, "action": "toggle_wifi", "error": "MISSING_ENABLED_PARAM"}
    raw = args["enabled"]
    if isinstance(raw, str):
        enabled = raw.strip().lower() in {"true", "1", "yes", "on", "开", "打开"}
    else:
        enabled = bool(raw)
    diff = state.apply_changes("toggle_wifi", {"wifi_enabled": enabled})
    return {
        "ok": True,
        "action": "toggle_wifi",
        "wifi_enabled": state.wifi_enabled,
        "state_diff": diff,
    }


def _handle_power_control(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = force_timeout
    act = str(args.get("action") or "").strip().lower()
    mapping = {"on": "ON", "off": "OFF", "standby": "STANDBY"}
    if act not in mapping:
        return {"ok": False, "action": "power_control", "error": f"INVALID_POWER_ACTION:{act}"}
    diff = state.apply_changes("power_control", {"power": mapping[act]})
    return {
        "ok": True,
        "action": "power_control",
        "power": state.power,
        "state_diff": diff,
    }


# ---------------------------------------------------------------------------
# 3. 交互与协作兜底工具（禁止修改 MockTVState）
# ---------------------------------------------------------------------------
def _handle_ask_user(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = state, force_timeout
    question = str(args.get("question") or "").strip() or "请进一步说明您希望执行的具体操作。"
    return {
        "ok": True,
        "action": "ask_user",
        "question": question,
        "needs_user_input": True,
    }


def _handle_escalate_cloud(state: MockTVState, args: Dict[str, Any], force_timeout: bool) -> Dict[str, Any]:
    _ = state, force_timeout
    task_goal = str(args.get("task_goal") or "").strip() or "复杂开放域查询"
    return {
        "ok": True,
        "action": "escalate_cloud",
        "task_goal": task_goal,
        "routed_to": "CLOUD",
    }


# ---------------------------------------------------------------------------
# 4. 工具注册表（全集 10 个工具，严格不重名）
# ---------------------------------------------------------------------------
TOOL_SPECS: List[ToolSpec] = [
    # --- 只读工具 ---
    ToolSpec(
        name="get_tv_state",
        category="read",
        is_write=False,
        description="只读查询当前电视状态（电源、频道、音量、亮度、Wi-Fi、当前应用），不改变电视状态。",
        parameters={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=_handle_get_tv_state,
    ),
    ToolSpec(
        name="query_epg",
        category="read",
        is_write=False,
        description="只读查询电视频道节目单（EPG），支持按频道与时段查询，不会切换频道。",
        parameters={
            "type": "object",
            "properties": {
                "channel": {"type": "string", "description": "频道名或类别，如 CCTV-5、CCTV-6、新闻频道；留空查全频道"},
                "time_slot": {
                    "type": "string",
                    "enum": ["now", "morning", "afternoon", "evening", "all"],
                    "description": "查询时段，默认 now",
                },
                "simulate_timeout": {
                    "type": "boolean",
                    "description": "评测故障注入开关：true 时模拟节目单查询超时",
                },
            },
        },
        handler=_handle_query_epg,
    ),
    ToolSpec(
        name="query_live_sports",
        category="read",
        is_write=False,
        description="只读查询当前体育赛事比分、直播状态（live/finished）与所在频道，不会切换频道。",
        parameters={
            "type": "object",
            "properties": {
                "sport": {
                    "type": "string",
                    "enum": ["basketball", "football", "volleyball", "all"],
                    "description": "赛事类别，默认 all",
                },
                "simulate_timeout": {
                    "type": "boolean",
                    "description": "评测故障注入开关：true 时模拟实时赛事查询超时",
                },
            },
        },
        handler=_handle_query_live_sports,
    ),
    # --- 状态修改工具 ---
    ToolSpec(
        name="switch_channel",
        category="write",
        is_write=True,
        description="【写状态】切换电视直播频道（会改变当前观看画面）。仅在用户明确要求切换频道时调用。",
        parameters={
            "type": "object",
            "properties": {
                "channel": {"type": "string", "description": "目标频道名，如 CCTV-5 体育、体育二台、湖南卫视"},
            },
            "required": ["channel"],
        },
        handler=_handle_switch_channel,
    ),
    ToolSpec(
        name="set_volume",
        category="write",
        is_write=True,
        description="【写状态】设置电视绝对音量（0~100）或按步长增减音量。",
        parameters={
            "type": "object",
            "properties": {
                "level": {"type": "integer", "description": "目标音量 0-100"},
                "delta": {"type": "integer", "description": "相对调节量，如 +5 或 -2"},
            },
        },
        handler=_handle_set_volume,
    ),
    ToolSpec(
        name="set_brightness",
        category="write",
        is_write=True,
        description="【写状态】设置电视屏幕亮度（0~100）或按步长增减亮度。",
        parameters={
            "type": "object",
            "properties": {
                "level": {"type": "integer", "description": "目标亮度 0-100"},
                "delta": {"type": "integer", "description": "相对调节量，如 +10 或 -10"},
            },
        },
        handler=_handle_set_brightness,
    ),
    ToolSpec(
        name="toggle_wifi",
        category="write",
        is_write=True,
        description="【写状态】打开或关闭电视 Wi-Fi 无线网络开关。",
        parameters={
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "description": "true 为打开，false 为关闭"},
            },
            "required": ["enabled"],
        },
        handler=_handle_toggle_wifi,
    ),
    ToolSpec(
        name="power_control",
        category="write",
        is_write=True,
        description="【写状态】控制电视开机、关机或休眠待机。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["on", "off", "standby"], "description": "电源动作"},
            },
            "required": ["action"],
        },
        handler=_handle_power_control,
    ),
    # --- 交互与协作兜底工具 ---
    ToolSpec(
        name="ask_user",
        category="interaction",
        is_write=False,
        description="当信息缺失、指代不明或外部查询超时无法安全执行写操作时，向用户澄清追问，保持电视当前状态不变。",
        parameters={
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "向用户提出的简明中文追问"},
            },
            "required": ["question"],
        },
        handler=_handle_ask_user,
    ),
    ToolSpec(
        name="escalate_cloud",
        category="interaction",
        is_write=False,
        description="将开放域影视推荐、复杂知识问答或跨频道分析任务委派给云端大模型，不改动本地电视状态。",
        parameters={
            "type": "object",
            "properties": {
                "task_goal": {"type": "string", "description": "需要云端协同完成的目标描述"},
            },
            "required": ["task_goal"],
        },
        handler=_handle_escalate_cloud,
    ),
]

TOOL_REGISTRY: Dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}
READ_TOOL_NAMES: Set[str] = {s.name for s in TOOL_SPECS if s.category == "read"}
WRITE_TOOL_NAMES: Set[str] = {s.name for s in TOOL_SPECS if s.is_write}
INTERACTION_TOOL_NAMES: Set[str] = {s.name for s in TOOL_SPECS if s.category == "interaction"}


def get_openai_tool_schemas(include_timeout_param: bool = False) -> List[Dict[str, Any]]:
    """导出 OpenAI / openJiuwen 兼容的 Function Schema 列表。"""
    schemas: List[Dict[str, Any]] = []
    for spec in TOOL_SPECS:
        item = spec.to_openai_schema()
        if not include_timeout_param and "simulate_timeout" in item["function"]["parameters"].get("properties", {}):
            props = dict(item["function"]["parameters"]["properties"])
            props.pop("simulate_timeout", None)
            item = {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": {**item["function"]["parameters"], "properties": props},
                },
            }
        schemas.append(item)
    return schemas


class AuditedToolExecutor:
    """带毫秒级时间轨迹与状态差分审计的工具执行器。"""

    def __init__(
        self,
        tv_state: MockTVState,
        simulate_timeout_tools: Optional[Set[str]] = None,
    ) -> None:
        self.tv_state = tv_state
        self.simulate_timeout_tools: Set[str] = set(simulate_timeout_tools or set())
        self.t0 = time.perf_counter()
        self.trace: List[Dict[str, Any]] = []

    def execute(self, name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        clean_args = dict(args or {})
        spec = TOOL_REGISTRY.get(name)
        t_start = time.perf_counter()
        t_ms = round((t_start - self.t0) * 1000.0, 2)
        if spec is None:
            result = {"ok": False, "error": f"UNKNOWN_TOOL:{name}"}
            self.trace.append(
                {
                    "step": len(self.trace) + 1,
                    "tool": name,
                    "category": "unknown",
                    "is_write": False,
                    "t_ms": t_ms,
                    "duration_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                    "args": clean_args,
                    "result": result,
                    "result_ok": False,
                    "state_diff": {},
                }
            )
            return result

        before = self.tv_state.snapshot()
        force_timeout = name in self.simulate_timeout_tools
        try:
            result = spec.handler(self.tv_state, clean_args, force_timeout)
        except (TypeError, ValueError, OverflowError):
            # 原始计划可能提交非法数值。即使没有改变状态，仍需记录写工具调用。
            result = {"ok": False, "action": name, "error": "INVALID_TOOL_ARGS"}
        after_diff = self.tv_state.diff_from(before)

        if not spec.is_write and after_diff:
            raise AssertionError(f"只读/交互工具 {name} 违规修改了电视状态: {after_diff}")

        self.trace.append(
            {
                "step": len(self.trace) + 1,
                "tool": name,
                "category": spec.category,
                "is_write": spec.is_write,
                "t_ms": t_ms,
                "duration_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
                "args": clean_args,
                "result": result,
                "result_ok": bool(result.get("ok", False)),
                "state_diff": after_diff,
            }
        )
        return result


def execute_tv_tool(state: MockTVState, name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """向后兼容单步工具调用辅助函数（供 demo.py / context_check.py 直接调用）。"""
    executor = AuditedToolExecutor(state)
    return executor.execute(name, args)


def _self_test() -> None:
    names = [s.name for s in TOOL_SPECS]
    assert len(names) == len(set(names)) == 10, f"Duplicate or wrong tool count: {names}"
    schemas = get_openai_tool_schemas(include_timeout_param=True)
    assert len(schemas) == 10
    for sc in schemas:
        assert sc["type"] == "function"
        assert sc["function"]["name"] in TOOL_REGISTRY
        assert sc["function"]["parameters"]["type"] == "object"

    st = MockTVState()
    ex = AuditedToolExecutor(st)

    # 1. 只读工具零修改状态
    r_state = ex.execute("get_tv_state", {})
    assert r_state["ok"] and r_state["tv_state"]["brightness"] == 50
    r_epg = ex.execute("query_epg", {"channel": "CCTV-6", "time_slot": "now"})
    assert r_epg["ok"] and "流浪地球2" in r_epg["schedule"]["program"]
    r_sports = ex.execute("query_live_sports", {"sport": "basketball"})
    assert r_sports["ok"] and r_sports["closest_live_match"]["channel"] == "体育二台"
    assert len(st.mutation_log) == 0

    # 2. 超时故障注入
    r_timeout = ex.execute("query_live_sports", {"sport": "basketball", "simulate_timeout": True})
    assert not r_timeout["ok"] and r_timeout["timeout"] is True
    assert len(st.mutation_log) == 0

    # 3. 写工具自动记录轨迹与状态差分
    r_ch = ex.execute("switch_channel", {"channel": "体育二台"})
    assert r_ch["ok"] and st.channel == "体育二台"
    r_br = ex.execute("set_brightness", {"delta": 15})
    assert r_br["ok"] and st.brightness == 65
    assert len(st.mutation_log) >= 2
    write_traces = [t for t in ex.trace if t["is_write"]]
    assert len(write_traces) == 2 and all("t_ms" in t for t in write_traces)

    # 4. 交互工具零修改状态
    snap_before_ask = st.snapshot()
    r_ask = ex.execute("ask_user", {"question": "请问您想调低音量还是亮度？"})
    assert r_ask["ok"] and st.snapshot() == snap_before_ask
    print(f"[tools.py self-test OK] tools={len(TOOL_SPECS)}, trace_steps={len(ex.trace)}, mutations={len(st.mutation_log)}")


if __name__ == "__main__":
    _self_test()
