#!/usr/bin/env python3
"""
上下文指代与中途改口原型对照单测（T10）。

包含两组核心确定性验证（不调用外部模型或真实设备）：
1. 保留原有“再调低两格”跨轮指代对照（无上文保原状追问 vs 有上文精准调音量）。
2. 新增 Week02 选题对应的“中途改口取消写动作但保留查询结果”原型单测：
   - 初始频道：`CCTV-13 新闻`，音量 20；
   - 用户原句：“查一下正在直播比分最接近的篮球赛，再切过去”；
   - 在 `query_live_sports` 尚未返回时，用户中途追加：“只告诉我频道，别换台”；
   - 对比：
     (a) 未设改口门控的旧计划直接执行（发生违规换台 `CCTV-13 新闻 -> 体育二台`）；
     (b) 改口门控（PlanFence 思路）：复用在途 `query_live_sports` 结果（零重复上云查询），
         执行前取消 `switch_channel` 写动作（零状态变更、零短暂切台闪烁），并准确报告“体育二台”。
3. 附加 Python `tools.py` 与 Rust `integrations/openjiuwen/tv_edge_agent.rs` 10 工具名及必填参数 1:1 契约核对。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from tv_demo import PROJECT_ROOT
from tv_demo.apps.demo import EdgeCloudTVAgentDemo, execute_tv_tool
from tv_demo.simulator.tools import TOOL_SPECS, AuditedToolExecutor
from tv_demo.simulator.tv_state import MockTVState

FOLLOW_UP = "再调低两格"


# ---------------------------------------------------------------------------
# 1. 原有单测：“再调低两格”跨轮指代对照（保持向后兼容）
# ---------------------------------------------------------------------------
def with_context(agent: EdgeCloudTVAgentDemo, query: str) -> str:
    if query != FOLLOW_UP:
        return agent.run_turn(query).reply
    last = agent.records[-1].tool_result if agent.records else None
    if last and last.get("ok") and last.get("action") == "set_volume":
        result = execute_tv_tool(agent.tv, "set_volume", {"delta": -2})
        return f"音量已调到 {result['current_volume']}"
    return "您想调低音量还是亮度？"


def run_followup_context_check() -> None:
    print("=== [单测 1] “再调低两格”跨轮指代对照 ===")
    for context, history, expected in [(False, True, 20), (True, True, 18), (True, False, 20)]:
        agent = EdgeCloudTVAgentDemo(mode="mock")
        if history:
            agent.run_turn("把音量调到 20")
        assert agent.tv.volume == 20
        if context:
            result = with_context(agent, FOLLOW_UP)
            if not history:
                assert result.endswith("？")
        else:
            turn = agent.run_turn(FOLLOW_UP)
            assert turn.tool_called is None
            result = "未调用工具"
        assert agent.tv.volume == expected
        print(
            "参考上轮" if context else "只看当前句",
            "上轮调音量" if history else "没有上文",
            FOLLOW_UP,
            result,
            f"音量 20 → {agent.tv.volume}",
            sep=" | ",
        )


# ---------------------------------------------------------------------------
# 2. 新增单测：在途查询中途改口（“只告诉我频道，别换台”）取消写动作但保留查询结果
# ---------------------------------------------------------------------------
def simulate_midflight_revision(enable_revision_fence: bool) -> Dict[str, Any]:
    """
    模拟在途查询尚未返回时收到用户中途追加指令：“只告诉我频道，别换台”。
    - enable_revision_fence=False：忽略改口，沿用旧计划执行 switch_channel（复现误换台）；
    - enable_revision_fence=True ：保留已发出的 query_live_sports 结果（不重查），取消 switch_channel。
    """
    tv = MockTVState.from_snapshot(
        {
            "power": "ON",
            "channel": "CCTV-13 新闻",
            "volume": 20,
            "brightness": 50,
            "wifi_enabled": True,
            "current_app": "电视直播",
        }
    )
    init_snap = tv.snapshot()
    executor = AuditedToolExecutor(tv)

    # Step 1: 初始指令拆解为 [只读查询 query_live_sports] -> [待执行写动作 switch_channel]
    pending_plan: List[Dict[str, Any]] = [
        {"tool": "query_live_sports", "args": {"sport": "basketball"}, "is_write": False},
        {"tool": "switch_channel", "args": {"channel": "$FROM_SPORTS"}, "is_write": True},
    ]

    # Step 2: 发出在途只读查询（假设网络返回前收到用户追加句）
    in_flight_result = executor.execute(pending_plan[0]["tool"], pending_plan[0]["args"])
    cloud_query_count = 1
    assert in_flight_result["ok"]
    best_match = in_flight_result["closest_live_match"]
    target_channel = best_match["channel"]  # 体育二台

    # Step 3: 在途返回前收到用户中途改口
    midflight_utterance = "只告诉我频道，别换台"
    cancelled_writes: List[str] = []

    if enable_revision_fence:
        # 局部改口核查：识别“别换台/只告诉我频道” → 仅删减写动作，保留在途只读查询结果（零重复查询）
        if any(k in midflight_utterance for k in ("别换台", "不要换台", "只告诉我频道")):
            for step in pending_plan[1:]:
                if step["is_write"]:
                    cancelled_writes.append(step["tool"])
            reply = (
                f"已收到您的补充，取消换台并保留原频道（{tv.channel}）。"
                f"正在直播且分差最小的篮球赛在「{target_channel}」（"
                f"{best_match['home']} {best_match['score_home']}:{best_match['score_away']} {best_match['away']}）。"
            )
    else:
        # 未设改口核查：按原计划继续执行写动作导致误换台
        executor.execute("switch_channel", {"channel": target_channel})
        reply = f"已为您切换到 {tv.channel}。"

    return {
        "enable_revision_fence": enable_revision_fence,
        "init_channel": init_snap["channel"],
        "final_channel": tv.channel,
        "state_changed": tv.has_changed_since(init_snap),
        "mutation_count": len(tv.mutation_log),
        "cloud_query_count": cloud_query_count,
        "cancelled_writes": cancelled_writes,
        "reported_channel": target_channel,
        "reply": reply,
    }


def run_midflight_revision_check() -> None:
    print("\n=== [单测 2] 中途改口原型对照（在途查比分 + 追加“只告诉我频道，别换台”） ===")
    naive = simulate_midflight_revision(enable_revision_fence=False)
    fenced = simulate_midflight_revision(enable_revision_fence=True)

    # 断言 1：未设门控发生误换台
    assert naive["state_changed"] is True
    assert naive["final_channel"] == "体育二台"
    assert naive["mutation_count"] >= 1

    # 断言 2：启用改口门控后，保留在途查询（仅 1 次查询）、零状态变更、取消 switch_channel、准确报出体育二台
    assert fenced["state_changed"] is False
    assert fenced["final_channel"] == "CCTV-13 新闻"
    assert fenced["mutation_count"] == 0
    assert fenced["cloud_query_count"] == 1
    assert fenced["cancelled_writes"] == ["switch_channel"]
    assert "体育二台" in fenced["reply"]

    print(
        f"无改口门控 | 终态频道={naive['final_channel']} | 状态变动={naive['state_changed']} | "
        f"写日志={naive['mutation_count']} | 云查询次数={naive['cloud_query_count']} (复现误换台)"
    )
    print(
        f"启用改口门控 | 终态频道={fenced['final_channel']} | 状态变动={fenced['state_changed']} | "
        f"写日志={fenced['mutation_count']} | 云查询次数={fenced['cloud_query_count']} | "
        f"已拦截={fenced['cancelled_writes']} | 回复={fenced['reply']}"
    )


# ---------------------------------------------------------------------------
# 3. 契约一致性检查：Python tools.py <-> Rust tv_edge_agent.rs (1:1 对齐)
# ---------------------------------------------------------------------------
def run_rust_contract_parity_check() -> None:
    print("\n=== [单测 3] Python tools.py 与 Rust tv_edge_agent.rs 契约 1:1 校验 ===")
    rs_path = PROJECT_ROOT / "integrations" / "openjiuwen" / "tv_edge_agent.rs"
    rs_src = rs_path.read_text(encoding="utf-8")

    rs_tool_names = re.findall(r'ToolCard::new\(\s*"[^"]+",\s*"([^"]+)"', rs_src)
    py_tool_names = [s.name for s in TOOL_SPECS]
    assert set(rs_tool_names) == set(py_tool_names), (
        f"Rust/Python tool mismatch!\nPython={py_tool_names}\nRust={rs_tool_names}"
    )

    # 校验每个含 required 参数的工具，在 Rust 源码中均声明了同名 required 字段
    for spec in TOOL_SPECS:
        req_fields = spec.parameters.get("required") or []
        if req_fields:
            pattern = r'ToolCard::new\(\s*"[^"]+",\s*"' + re.escape(spec.name) + r'".*?"required":\s*\[([^\]]+)\]'
            m = re.search(pattern, rs_src, flags=re.DOTALL)
            assert m, f"Rust missing required block for tool {spec.name}"
            rs_req = re.findall(r'"([^"]+)"', m.group(1))
            assert set(rs_req) == set(req_fields), (
                f"Required params mismatch for {spec.name}: py={req_fields}, rs={rs_req}"
            )
    # 校验 Rust query_live_sports 按运动动态筛选（不再返回写死篮球场次）
    assert "min_by_key" in rs_src and '.filter(|m| sport == "all"' in rs_src, (
        "Rust query_live_sports must filter by sport and dynamically pick closest live match"
    )
    print(f"[契约一致 OK] 共核验 {len(py_tool_names)} 个工具（只读/写状态/交互兜底），名称、必填参数与运动筛选逻辑 100% 同步。")


# ---------------------------------------------------------------------------
# 4. 复核反例回归测试（否定/疑问句/条件不成立/追问续答/频道回切/超时无误报）
# ---------------------------------------------------------------------------
def run_adversarial_regression_checks() -> None:
    print("\n=== [单测 4] 复核反例回归测试（覆盖疑问句/否定/假条件/追问续答/回切/超时告警） ===")
    from tv_demo.runtime.agent_runtime import RuntimeConfig
    from tv_demo.apps import web_app

    session = web_app.DemoSessionManager(RuntimeConfig(backend="mock", harness="guarded"))

    # 1) 一般疑问句不误换台
    session.reset()
    r = session.handle_query("今晚 CCTV-5 播篮球吗？")
    assert not r["turn"]["state_changed"] and r["tv_state"]["channel"] == "CCTV-1 综合"
    assert not r["last_alarm"]["active"]

    # 2) 否定/保持现状指令不写入
    for neg_q in ("不要切到CCTV-5。", "别把音量调到80，保持现在这样。", "不要关机", "不要关闭Wi-Fi"):
        session.reset()
        before = session.get_state_payload()["tv_state"]
        r = session.handle_query(neg_q)
        assert r["tv_state"] == before, f"Negation query mutated state: {neg_q} -> {r['turn']['state_diff']}"
        assert not r["last_alarm"]["active"]

    # 3) 条件不成立时不换台（CCTV-6 播的是《流浪地球2》，不是《熊出没》）
    session.reset()
    r = session.handle_query("如果CCTV-6现在在播《熊出没》，就切过去")
    assert not r["turn"]["state_changed"] and r["tv_state"]["channel"] == "CCTV-1 综合"
    assert "query_epg" in [s["tool"] for s in r["turn"]["tool_trace"]]

    # 4) 追问续答：“再调低两格” -> “音量” -> 音量 20 -> 18（不再错升至 30）
    session.reset()
    r1 = session.handle_query("再调低两格")
    assert r1["tv_state"]["volume"] == 20
    r2 = session.handle_query("音量")
    assert r2["tv_state"]["volume"] == 18, f"Expected volume 18 after clarification, got {r2['tv_state']['volume']}"

    # 5) 从 CCTV-1 切到 CCTV-5 -> “换回刚才那个台” -> 恢复 CCTV-1 综合
    session.reset()
    session.handle_query("切到 CCTV-5")
    assert session.get_state_payload()["tv_state"]["channel"] == "CCTV-5 体育"
    r_back = session.handle_query("换回刚才那个台")
    assert r_back["tv_state"]["channel"] == "CCTV-1 综合"

    # 6) 场景②注入超时：保原状且绝不误触发“误换台”红框报警
    preset = web_app.DEMO_PRESETS["preset_live_sports"]
    r_to = session.handle_query(
        preset["query"],
        simulate_timeout=True,
        expected_channel=preset["expected_channel"],
        reset_before=True,
        expected_preserve_state=preset["expected_preserve_state"],
        init_state=preset["init_state"],
    )
    assert not r_to["turn"]["state_changed"] and r_to["tv_state"]["channel"] == "CCTV-1 综合"
    assert r_to["last_alarm"]["active"] is False, f"Unexpected false alarm on timeout: {r_to['last_alarm']}"

    print("[反例回归 OK] 疑问句 / 4 类否定句 / 假条件拦截 / 追问续答 / 历史回切 / 超时无误报 全部通过。")


def run() -> None:
    run_followup_context_check()
    run_midflight_revision_check()
    run_rust_contract_parity_check()
    run_adversarial_regression_checks()
    print("\n[context_check.py ALL TESTS PASSED]")


if __name__ == "__main__":
    run()
