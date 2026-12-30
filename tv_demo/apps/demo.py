#!/usr/bin/env python3
"""
端云协同智能电视 Agent 最小验证 Demo (Phase 1 Baseline)
======================================================
面向资源受限机顶盒和智能电视 的 PC 端验证原型。

支持两种运行模式：
  1. 默认离线演示模式（零外部依赖，组会演示防翻车）：
     python3 -m tv_demo demo
     python3 -m tv_demo demo --interactive

  2. 真实模型模式（连接本机 Ollama / llama.cpp Qwen-0.6B + 云端 OpenAI 兼容 API）：
     EDGE_API_BASE=http://127.0.0.1:11434/v1 EDGE_MODEL=qwen3:0.6b \\
     CLOUD_API_BASE=https://dashscope.aliyuncs.com/compatible-mode/v1 \\
     CLOUD_API_KEY=your_key CLOUD_MODEL=qwen-plus \\
     python3 -m tv_demo demo --mode live
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from tv_demo.simulator.tv_state import MockTVState
from tv_demo.simulator.tools import execute_tv_tool, get_openai_tool_schemas


# ---------------------------------------------------------------------------
# 1. 终端样式辅助
# ---------------------------------------------------------------------------
class Color:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    CYAN = "\033[36m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    RED = "\033[31m"
    MAGENTA = "\033[35m"
    BLUE = "\033[34m"


def ctext(text: str, color: str) -> str:
    if not sys.stdout.isatty():
        return text
    return f"{color}{text}{Color.RESET}"


# ---------------------------------------------------------------------------
# 2. 模拟电视状态机与本地工具集（已抽离至 tv_state.py 与 tools.py，此处保留别名向后兼容）
# ---------------------------------------------------------------------------
TV_TOOL_SCHEMAS: List[Dict[str, Any]] = get_openai_tool_schemas(include_timeout_param=False)


# ---------------------------------------------------------------------------
# 3. V0 极简端云路由器（Phase 1 规则基线——刻意保留简单，为 Phase 4 演进留空间）
# ---------------------------------------------------------------------------
EDGE_KEYWORDS = (
    "音量", "声音", "静音", "大声", "小声", "频道", "换台", "CCTV", "卫视",
    "wifi", "Wi-Fi", "无线网", "关机", "开机", "待机", "休眠",
)
AMBIGUOUS_PRONOUNS = ("刚才那个", "再调", "再大点", "再小点", "换回去", "他演的", "这部剧")


@dataclass
class RouteDecision:
    target: str  # "EDGE" | "CLOUD"
    reason: str
    confidence: float


def route_query_v0(query: str) -> RouteDecision:
    q_lower = query.lower()
    if any(k.lower() in q_lower for k in EDGE_KEYWORDS):
        return RouteDecision(
            target="EDGE",
            reason="命中 V0 本地控屏关键词规则",
            confidence=0.92,
        )
    if any(p in query for p in AMBIGUOUS_PRONOUNS):
        return RouteDecision(
            target="EDGE",
            reason="疑似指代本地操控，但 V0 路由器缺乏跨端上下文感知（易误判）",
            confidence=0.45,
        )
    return RouteDecision(
        target="CLOUD",
        reason="开放域问答/内容推荐，超出端侧 0.6B 垂域能力边界",
        confidence=0.88,
    )


# ---------------------------------------------------------------------------
# 4. OpenAI 兼容 HTTP 调用（供 --mode live 连接本机 Qwen-0.6B 与云端模型）
# ---------------------------------------------------------------------------
def call_openai_chat(
    api_base: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    timeout_s: float = 30.0,
) -> Tuple[Dict[str, Any], float]:
    url = api_base.rstrip("/") + "/chat/completions"
    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.1,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return body, elapsed_ms


# ---------------------------------------------------------------------------
# 5. 端侧 / 云侧执行引擎（支持 mock 模拟 与 live 真实调用）
# ---------------------------------------------------------------------------
@dataclass
class TurnRecord:
    turn_id: int
    query: str
    route: RouteDecision
    tool_called: Optional[str]
    tool_result: Optional[Dict[str, Any]]
    reply: str
    latency_ms: float
    kv_cache_hit: str
    pain_point_note: str = ""


class EdgeCloudTVAgentDemo:
    def __init__(self, mode: str = "mock") -> None:
        self.mode = mode
        self.tv = MockTVState()
        # 故意分立端/云两份历史，真实还原当前“端云上下文未同步”的待解决问题
        self.edge_history: List[Dict[str, Any]] = []
        self.cloud_history: List[Dict[str, Any]] = []
        self.records: List[TurnRecord] = []

        self.edge_api_base = os.getenv("EDGE_API_BASE", "http://127.0.0.1:11434/v1")
        self.edge_api_key = os.getenv("EDGE_API_KEY", "ollama")
        self.edge_model = os.getenv("EDGE_MODEL", "qwen3:0.6b")

        self.cloud_api_base = os.getenv("CLOUD_API_BASE", "")
        self.cloud_api_key = os.getenv("CLOUD_API_KEY", "")
        self.cloud_model = os.getenv("CLOUD_MODEL", "qwen-plus")

    def run_turn(self, query: str, simulate_many_tools: bool = False) -> TurnRecord:
        turn_id = len(self.records) + 1
        decision = route_query_v0(query)

        if self.mode == "live":
            rec = self._run_live_turn(turn_id, query, decision)
        else:
            rec = self._run_mock_turn(turn_id, query, decision, simulate_many_tools)

        self.records.append(rec)
        return rec

    def _run_mock_turn(
        self,
        turn_id: int,
        query: str,
        decision: RouteDecision,
        simulate_many_tools: bool,
    ) -> TurnRecord:
        if decision.target == "EDGE":
            # 模拟 16GB/s 带宽下 Qwen-0.6B INT4 的本地端侧推理耗时
            time.sleep(0.28 if not simulate_many_tools else 0.75)

            if simulate_many_tools:
                # 痛点复现：塞入过多工具定义后 0.6B 裸模型出现参数幻觉 + KV Cache 失效
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called="toggle_wifi(enabled=False) [误调用!]",
                    tool_result={"ok": False, "warning": "候选工具数=40，0.6B 裸模型选错工具"},
                    reply="已为您关闭 Wi-Fi。（[痛点复现] 用户本意为调节屏幕/频道，但全量工具注入导致 0.6B 裸模型幻觉误调）",
                    latency_ms=1420.0,
                    kv_cache_hit="MISS (动态注入40个Tool Schema导致Prefix失效)",
                    pain_point_note="验证痛点 #2 & #4：百级指令不能全量塞 Prompt，需工具召回 + 0.6B 垂域微调",
                )

            if "再调小" in query or "刚才那个" in query:
                # 痛点复现：端云切换后的跨轮上下文指代断链
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called=None,
                    tool_result=None,
                    reply="抱歉，我没有找到“刚才那个”对应的操作对象，请说明您要调节音量还是亮度。",
                    latency_ms=340.0,
                    kv_cache_hit="PARTIAL (端云上下文未同步，跨端指代丢失)",
                    pain_point_note="验证痛点 #3 & #4：端云上下文未双向同步，且 V0 路由器对模糊指代置信度低(0.45)",
                )

            # 正常端侧电视控制解析
            m_vol = re.search(r"(\d+)", query)
            if "音量" in query or "声音" in query:
                args = {"level": int(m_vol.group(1))} if m_vol else {"delta": 10 if "大" in query else -10}
                res = execute_tv_tool(self.tv, "set_volume", args)
                self.edge_history.append({"role": "user", "content": query})
                self.edge_history.append({"role": "assistant", "content": f"set_volume -> {res}"})
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called=f"set_volume({json.dumps(args, ensure_ascii=False)})",
                    tool_result=res,
                    reply=f"好的，已将电视音量调整为 {self.tv.volume}。",
                    latency_ms=285.0,
                    kv_cache_hit="HIT (固定 System Prompt + 4条基础工具前缀命中)",
                )

            if "频道" in query or "换台" in query or "CCTV" in query or "卫视" in query:
                ch_match = re.search(r"(CCTV-\d+|[\u4e00-\u9fa5]+卫视)", query, re.IGNORECASE)
                ch = ch_match.group(1).upper() if ch_match else "CCTV-5 体育"
                res = execute_tv_tool(self.tv, "switch_channel", {"channel": ch})
                self.edge_history.append({"role": "user", "content": query})
                self.edge_history.append({"role": "assistant", "content": f"switch_channel -> {res}"})
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called=f'switch_channel({{"channel": "{ch}"}})',
                    tool_result=res,
                    reply=f"已为您切换到 {self.tv.channel}。",
                    latency_ms=262.0,
                    kv_cache_hit="HIT (端侧 Prefix 稳定复用)",
                )

            if "wifi" in query.lower() or "无线网" in query:
                enabled = "关" not in query
                res = execute_tv_tool(self.tv, "toggle_wifi", {"enabled": enabled})
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called=f'toggle_wifi({{"enabled": {str(enabled).lower()}}})',
                    tool_result=res,
                    reply=f"已为您{'打开' if enabled else '关闭'}电视 Wi-Fi。",
                    latency_ms=248.0,
                    kv_cache_hit="HIT",
                )

            if "关机" in query or "休眠" in query or "待机" in query:
                act = "standby" if ("休眠" in query or "待机" in query) else "off"
                res = execute_tv_tool(self.tv, "power_control", {"action": act})
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called=f'power_control({{"action": "{act}"}})',
                    tool_result=res,
                    reply=f"电视已进入 {self.tv.power} 状态。",
                    latency_ms=240.0,
                    kv_cache_hit="HIT",
                )

            return TurnRecord(
                turn_id=turn_id,
                query=query,
                route=decision,
                tool_called=None,
                tool_result=None,
                reply="端侧 0.6B 未匹配到明确电视指令，建议降级转发至云端大模型。",
                latency_ms=310.0,
                kv_cache_hit="HIT",
                pain_point_note="需在 Phase 4 增加低置信度自动回退云端机制",
            )

        # CLOUD 分支
        time.sleep(0.55)
        self.cloud_history.append({"role": "user", "content": query})
        if "三体" in query or "科幻" in query:
            reply = (
                "为您推荐 3 部高分硬科幻剧集：\n"
                "  1)《苍穹浩瀚》(The Expanse)：太阳系政治博弈与写实物理设定，世界观宏大；\n"
                "  2)《基地》(Foundation)：改编自阿西莫夫原著，跨世纪文明兴衰史诗；\n"
                "  3)《暗黑》(Dark)：高密度时间循环悬疑，逻辑严密。"
            )
            note = ""
        elif "刚才" in query or "主演" in query:
            reply = (
                "我不清楚您当前电视正在播放哪部剧集（注：端侧切换频道记录未同步到云端 Session）。"
            )
            note = "验证痛点 #4：端侧执行状态未同步至云侧上下文，导致云端回答盲区"
        else:
            reply = f"[云端大模型模拟回复] 已收到您的开放域问题：“{query}”。（实际部署将对接 DeepSeek / Qwen 云端 API）"
            note = ""

        self.cloud_history.append({"role": "assistant", "content": reply})
        return TurnRecord(
            turn_id=turn_id,
            query=query,
            route=decision,
            tool_called=None,
            tool_result=None,
            reply=reply,
            latency_ms=1180.0,
            kv_cache_hit="CLOUD_SESSION (独立会话，未与端侧共享状态)",
            pain_point_note=note,
        )

    def _run_live_turn(
        self, turn_id: int, query: str, decision: RouteDecision
    ) -> TurnRecord:
        if decision.target == "EDGE":
            messages = [
                {
                    "role": "system",
                    "content": (
                        "你是运行在智能电视端侧的轻量级控制助手（Qwen-0.6B）。"
                        "当用户要求操控电视时，必须优先调用对应工具；只用简洁中文回复。"
                        f"当前电视状态：{json.dumps(self.tv.snapshot(), ensure_ascii=False)}"
                    ),
                },
                *self.edge_history[-4:],
                {"role": "user", "content": query},
            ]
            try:
                body, latency_ms = call_openai_chat(
                    self.edge_api_base,
                    self.edge_api_key,
                    self.edge_model,
                    messages,
                    tools=TV_TOOL_SCHEMAS,
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called=None,
                    tool_result=None,
                    reply=f"[连接本地 Qwen-0.6B 失败] {exc}\n请确认已启动 Ollama/llama-server ({self.edge_api_base})",
                    latency_ms=0.0,
                    kv_cache_hit="N/A",
                )

            choice = body["choices"][0]["message"]
            tool_calls = choice.get("tool_calls") or []
            if tool_calls:
                tc = tool_calls[0]
                fn_name = tc["function"]["name"]
                raw_args = tc["function"].get("arguments", "{}")
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                res = execute_tv_tool(self.tv, fn_name, args)
                reply = f"端侧已执行 {fn_name} -> {json.dumps(res, ensure_ascii=False)}"
                self.edge_history.append({"role": "user", "content": query})
                self.edge_history.append({"role": "assistant", "content": reply})
                return TurnRecord(
                    turn_id=turn_id,
                    query=query,
                    route=decision,
                    tool_called=f"{fn_name}({json.dumps(args, ensure_ascii=False)})",
                    tool_result=res,
                    reply=reply,
                    latency_ms=latency_ms,
                    kv_cache_hit="LIVE_EDGE",
                )
            reply = choice.get("content", "")
            self.edge_history.append({"role": "user", "content": query})
            self.edge_history.append({"role": "assistant", "content": reply})
            return TurnRecord(
                turn_id=turn_id,
                query=query,
                route=decision,
                tool_called=None,
                tool_result=None,
                reply=reply,
                latency_ms=latency_ms,
                kv_cache_hit="LIVE_EDGE",
                pain_point_note="0.6B 未触发 Function Call（可作为微调必要性的实测证据）",
            )

        # CLOUD live
        if not self.cloud_api_base or not self.cloud_api_key:
            return self._run_mock_turn(turn_id, query, decision, simulate_many_tools=False)

        messages = [
            {"role": "system", "content": "你是智能电视云端大模型助手，负责回答复杂开放域问题。回答简洁清晰。"},
            *self.cloud_history[-4:],
            {"role": "user", "content": query},
        ]
        try:
            body, latency_ms = call_openai_chat(
                self.cloud_api_base,
                self.cloud_api_key,
                self.cloud_model,
                messages,
            )
            reply = body["choices"][0]["message"].get("content", "")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reply, latency_ms = f"[云端 API 调用失败] {exc}", 0.0

        self.cloud_history.append({"role": "user", "content": query})
        self.cloud_history.append({"role": "assistant", "content": reply})
        return TurnRecord(
            turn_id=turn_id,
            query=query,
            route=decision,
            tool_called=None,
            tool_result=None,
            reply=reply,
            latency_ms=latency_ms,
            kv_cache_hit="LIVE_CLOUD",
        )


# ---------------------------------------------------------------------------
# 6. 展示与汇报输出
# ---------------------------------------------------------------------------
def print_record(rec: TurnRecord, tv: MockTVState) -> None:
    tag = (
        ctext(" [EDGE · Qwen-0.6B] ", Color.GREEN + Color.BOLD)
        if rec.route.target == "EDGE"
        else ctext(" [CLOUD · 大模型] ", Color.BLUE + Color.BOLD)
    )
    print("\n" + "─" * 78)
    print(f"{ctext(f'Case #{rec.turn_id}', Color.BOLD)} | 用户输入: {ctext(rec.query, Color.CYAN + Color.BOLD)}")
    print(f"  路由判定 : {tag}  置信度={rec.route.confidence:.2f} | 依据: {rec.route.reason}")
    if rec.tool_called:
        print(f"  工具调用 : {ctext(rec.tool_called, Color.MAGENTA)}")
        print(f"  执行回执 : {json.dumps(rec.tool_result, ensure_ascii=False)}")
    print(f"  助手回复 : {rec.reply}")
    print(
        f"  性能观测 : 端到端耗时={ctext(f'{rec.latency_ms:.0f} ms', Color.YELLOW)} | "
        f"KV Cache={rec.kv_cache_hit}"
    )
    print(f"  电视状态 : {json.dumps(tv.snapshot(), ensure_ascii=False)}")
    if rec.pain_point_note:
        print(f"  {ctext('⚠ 复现痛点', Color.RED + Color.BOLD)} : {ctext(rec.pain_point_note, Color.RED)}")


def print_summary(records: List[TurnRecord]) -> None:
    print("\n" + "═" * 78)
    print(ctext("Phase 1 最小验证汇总表（可直接截图放进组会 PPT）", Color.BOLD + Color.CYAN))
    print("═" * 78)
    print(f"{'Case':<6} {'路由':<7} {'耗时(ms)':<9} {'工具命中':<28} {'验证结论'}")
    print("-" * 78)
    for r in records:
        tool_str = r.tool_called or "-"
        if len(tool_str) > 26:
            tool_str = tool_str[:25] + "…"
        if r.pain_point_note:
            note = r.pain_point_note
        elif r.route.target == "CLOUD":
            note = "正常上云分流（复杂开放域问答）"
        else:
            note = "端侧基线闭环正常"
        print(f"#{r.turn_id:<5} {r.route.target:<7} {r.latency_ms:<9.0f} {tool_str:<28} {note}")
    print("═" * 78)


def main() -> None:
    parser = argparse.ArgumentParser(description="智能电视端云协同 Agent 最小验证 Demo (Phase 1)")
    parser.add_argument(
        "--mode",
        choices=["mock", "live"],
        default="mock",
        help="mock: 离线稳定演示模式(默认); live: 连接真实本地 Qwen-0.6B + 云端 API",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="跑完预设演示 Case 后进入交互式对话",
    )
    args = parser.parse_args()

    demo = EdgeCloudTVAgentDemo(mode=args.mode)

    print("═" * 78)
    print(ctext("  智能电视端云协同 Agent · PC 端最小验证环境 (Phase 1 Baseline)", Color.BOLD + Color.CYAN))
    print(f"  运行模式: {args.mode.upper()} | 对应框架: openJiuwen/agent-core-rust | 端侧目标模型: Qwen-0.6B")
    print("═" * 78)

    preset_cases = [
        ("把电视音量调到 30", False),
        ("帮我换到 CCTV-5", False),
        ("推荐三部类似《三体》的高分科幻剧并简单对比", False),
        ("把刚才那个再调小一点", False),
        ("打开电视护眼模式并切到儿童频道（模拟全量注入40条指令）", True),
    ]

    for query, many_tools in preset_cases:
        rec = demo.run_turn(query, simulate_many_tools=many_tools)
        print_record(rec, demo.tv)

    print_summary(demo.records)

    if args.interactive:
        print("\n进入交互演示模式（输入 q / exit 退出）：")
        while True:
            try:
                user_in = input(ctext("\n[用户语音] > ", Color.CYAN + Color.BOLD)).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not user_in or user_in.lower() in {"q", "quit", "exit"}:
                break
            rec = demo.run_turn(user_in)
            print_record(rec, demo.tv)


if __name__ == "__main__":
    main()
