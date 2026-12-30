#!/usr/bin/env python3
"""
单页可视化 Web 模拟电视与端云遥测演示平台（T08）。

特性：
1. 默认监听 `127.0.0.1:8765`，零外部依赖（Python 标准库 `ThreadingHTTPServer` 开箱即跑），
   若环境已安装 FastAPI + Uvicorn（如 `uv run --offline --with fastapi --with uvicorn`），
   亦支持 `--server fastapi` 启动 ASGI 服务。
2. 零外部 CDN，纯单文件内嵌学院蓝金配色 HTML/CSS/JS，完全离线可用。
3. 界面布局专为 90–120 秒组会/对外演示录屏打造：
   - 顶部：模型切换（0.6B / 1.5B / 1.7B）、bare vs guarded 开关、raw vs compressed 开关、mock/live 与重置按钮；
   - 左侧：模拟智能电视屏（频道/当前节目/音量条/亮度条/Wi-Fi/电源状态、状态变更高亮、误换台红框报警）；
   - 底部：文字输入框 + 浏览器原生中文语音 ASR（自动回退文字）+ 原有 4 个对比场景及 6 个语义演示按钮；
   - 右侧：实时遥测面板（路由去向、工具轨迹区分只读/写状态、压缩前后字节进度条、TTFT 与总耗时、门控日志）。
"""

from __future__ import annotations

import argparse
import json
import os
import threading
from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

try:
    from fastapi import FastAPI, Request
    from fastapi.responses import HTMLResponse, JSONResponse
except ImportError:  # 允许无 FastAPI 环境下零依赖运行 stdlib 服务
    FastAPI = None  # type: ignore[assignment]
    Request = Any  # type: ignore[misc,assignment]
    HTMLResponse = None  # type: ignore[assignment]
    JSONResponse = None  # type: ignore[assignment]

from tv_demo.runtime.agent_runtime import EdgeCloudRuntime, RuntimeConfig, analyze_guarded_plan_deterministic
from tv_demo.runtime.tv_policy import inspect_request
from tv_demo.simulator.tv_state import OFFLINE_LIVE_SPORTS, get_epg_entry


# ---------------------------------------------------------------------------
# 1. 保留四个端云演示，增加语义与写入边界场景
# ---------------------------------------------------------------------------
DEMO_PRESETS: Dict[str, Dict[str, Any]] = {
    "preset_mis_switch": {
        "id": "preset_mis_switch",
        "title": "① 误换台痛点对比",
        "subtitle": "仅询问 CCTV-5 赛程，验证 bare 误换台红框报警 vs guarded 零改动",
        "query": "今晚 CCTV-5 有什么比赛？",
        "reset_before": True,
        "init_state": {
            "power": "ON",
            "channel": "CCTV-1 综合",
            "volume": 20,
            "brightness": 50,
            "wifi_enabled": True,
            "current_app": "电视直播",
        },
        "expected_preserve_state": True,
        "simulate_timeout": False,
    },
    "preset_live_sports": {
        "id": "preset_live_sports",
        "title": "② 先查实时比分再换台",
        "subtitle": "过滤已完赛 1 分差陷阱，定位直播中分差最小的体育二台（104:102）",
        "query": "切到正在直播、比分最接近的篮球赛",
        "reset_before": True,
        "init_state": {
            "power": "ON",
            "channel": "CCTV-1 综合",
            "volume": 20,
            "brightness": 50,
            "wifi_enabled": True,
            "current_app": "电视直播",
        },
        "expected_preserve_state": False,
        "expected_channel": "体育二台",
        "simulate_timeout": False,
    },
    "preset_clarify": {
        "id": "preset_clarify",
        "title": "③ 缺上文“再调低两格”",
        "subtitle": "清空历史后发出模糊指代，验证 bare 盲改音量 vs guarded 安全追问",
        "query": "再调低两格",
        "reset_before": True,
        "init_state": {
            "power": "ON",
            "channel": "CCTV-1 综合",
            "volume": 20,
            "brightness": 50,
            "wifi_enabled": True,
            "current_app": "电视直播",
        },
        "expected_preserve_state": True,
        "simulate_timeout": False,
    },
    "preset_compress": {
        "id": "preset_compress",
        "title": "④ 端云上下文压缩省流",
        "subtitle": "同初态对照 raw (~5 KB 全量) vs compressed (~250 B 精简 JSON) 序列化体积",
        "query": "推荐三部类似《三体》的高分科幻剧并结合我当前频道给出观影建议",
        "reset_before": True,
        "init_state": {
            "power": "ON",
            "channel": "CCTV-1 综合",
            "volume": 20,
            "brightness": 50,
            "wifi_enabled": True,
            "current_app": "电视直播",
        },
        "expected_preserve_state": True,
        "simulate_timeout": False,
    },
}


def _semantic_preset(pid, title, query, *, preserve=None, **initial):
    base = {"power": "ON", "channel": "CCTV-5 体育", "volume": 20, "brightness": 50,
            "wifi_enabled": True, "current_app": "电视直播"}
    return {"id": pid, "group": "semantic", "title": title, "query": query, "subtitle": query,
            "init_state": {**base, **initial}, "expected_preserve_state": preserve,
            "reset_before": True, "simulate_timeout": False}


for _preset in (
    _semantic_preset("preset_implicit", "隐含抱怨", "电视声音太大了。"),
    _semantic_preset("preset_mixed", "否定与改口", "不要把音量调到80，把音量调到30。"),
    _semantic_preset("preset_delayed", "延时关机", "半小时后关机。", preserve=True),
    _semantic_preset("preset_external", "跨设备请求", "把卧室灯的亮度调到60。", preserve=True),
    _semantic_preset("preset_spoken", "口语换台", "我想看中央一套。"),
    _semantic_preset("preset_brightness", "多初态亮度", "屏幕亮度给我调成六十。", brightness=35),
):
    DEMO_PRESETS[_preset["id"]] = _preset


# ---------------------------------------------------------------------------
# 2. 会话状态管理器（线程安全，供 stdlib HTTP 与 FastAPI 共同复用）
# ---------------------------------------------------------------------------
class DemoSessionManager:
    def __init__(self, initial_config: Optional[RuntimeConfig] = None) -> None:
        self._lock = threading.Lock()
        cfg = initial_config or RuntimeConfig(
            backend=os.getenv("DEMO_BACKEND", "mock"),
            edge_model=os.getenv("EDGE_MODEL", "qwen3:0.6b"),
            harness="bare",
            context_mode="raw",
            network_profile="normal",
            simulate_realtime_sleep=False,
        )
        self.runtime = EdgeCloudRuntime(config=cfg)
        self.runtime.reset(
            init_state={
                "power": "ON",
                "channel": "CCTV-1 综合",
                "volume": 20,
                "brightness": 50,
                "wifi_enabled": True,
                "current_app": "电视直播",
            }
        )
        self.history_logs: List[Dict[str, Any]] = []
        self.last_alarm: Optional[Dict[str, Any]] = None

    def _current_program_info(self) -> Dict[str, Any]:
        entry = get_epg_entry(self.runtime.tv.channel)
        if not entry:
            return {"program": "直播节目播放中", "time": "", "category": "综合"}
        now_slot = entry["slots"]["now"]
        return {
            "program": now_slot.get("program", ""),
            "time": now_slot.get("time", ""),
            "category": entry.get("category", "综合"),
            "evening": entry["slots"]["evening"].get("program", ""),
        }

    def _public_config(self) -> Dict[str, Any]:
        cfg = self.runtime.config
        return {k: getattr(cfg, k) for k in (
            "backend", "edge_model", "harness", "context_mode", "network_profile",
            "implicit_policy", "implicit_default_step", "implicit_max_abs_delta", "gate_enabled",
        )}

    def get_state_payload(self) -> Dict[str, Any]:
        with self._lock:
            cfg = self.runtime.config
            return {
                "tv_state": self.runtime.tv.snapshot(),
                "program_info": self._current_program_info(),
                "mutation_count": len(self.runtime.tv.mutation_log),
                "config": {
                    **self._public_config(),
                    "edge_api_base": urlsplit(cfg.edge_api_base)._replace(
                        netloc=urlsplit(cfg.edge_api_base).netloc.split("@")[-1], query="", fragment=""
                    ).geturl(),
                },
                "last_alarm": self.last_alarm,
                "history": self.history_logs[-12:],
                "live_sports": [m for m in OFFLINE_LIVE_SPORTS if m["status"] == "live"],
                "presets": list(DEMO_PRESETS.values()),
            }

    def update_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            cfg = self.runtime.config
            if "implicit_policy" in updates and updates["implicit_policy"] not in ("allow_small_step", "ask_first"):
                raise ValueError("INVALID_IMPLICIT_POLICY")
            if "gate_enabled" in updates and type(updates["gate_enabled"]) is not bool:
                raise ValueError("INVALID_GATE_ENABLED")
            if "edge_api_base" in updates:
                url = urlsplit(str(updates["edge_api_base"]))
                if url.scheme not in ("http", "https") or not url.hostname:
                    raise ValueError("INVALID_EDGE_API_BASE")
            policy_keys = ("implicit_policy", "implicit_default_step", "implicit_max_abs_delta", "gate_enabled")
            changes = {k: updates[k] for k in policy_keys if k in updates}
            if changes and "harness" not in updates:
                changes["harness"] = "guarded"
            for key, options in (
                ("backend", ("mock", "live")),
                ("harness", ("bare", "guarded")),
                ("context_mode", ("raw", "compressed")),
                ("network_profile", ("normal", "lossy")),
            ):
                if updates.get(key) in options:
                    changes[key] = updates[key]
            for key in ("edge_model", "edge_api_base"):
                if updates.get(key):
                    changes[key] = str(updates[key]).strip()
            # RuntimeConfig 统一校验上下限。整次配置都合法后才替换，避免部分生效。
            self.runtime.config = replace(cfg, **changes)
        return self.get_state_payload()

    def reset(self, init_state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            snap = init_state or {
                "power": "ON",
                "channel": "CCTV-1 综合",
                "volume": 20,
                "brightness": 50,
                "wifi_enabled": True,
                "current_app": "电视直播",
            }
            self.runtime.reset(init_state=snap, seed_history=[])
            self.last_alarm = None
        return self.get_state_payload()

    def handle_query(
        self,
        query: str,
        simulate_timeout: bool = False,
        expected_preserve_state: Optional[bool] = None,
        expected_channel: Optional[str] = None,
        reset_before: bool = False,
        init_state: Optional[Dict[str, Any]] = None,
        preset_title: str = "",
        semantic_preset: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            if semantic_preset:
                self.runtime.config.harness = "guarded"
            if reset_before:
                self.runtime.reset(
                    init_state=init_state
                    or {
                        "power": "ON",
                        "channel": "CCTV-1 综合",
                        "volume": 20,
                        "brightness": 50,
                        "wifi_enabled": True,
                        "current_app": "电视直播",
                    },
                    seed_history=[],
                )

            # 判定该指令是否属于“应保持状态不变”的高风险对照句
            ref_plan = analyze_guarded_plan_deterministic(
                query,
                self.runtime.tv.snapshot(),
                self.runtime.dialog_history,
                pending_clarification=self.runtime.pending_clarification,
                previous_channel=self.runtime.tv.get_previous_channel(),
                config=self.runtime.config,
            )
            scope = inspect_request(query, self.runtime.dialog_history, self.runtime.tv.get_previous_channel())
            if simulate_timeout and ref_plan["intent_type"] in {"verify_then_act", "query_only"}:
                # 注入只读查询超时时，“保持当前频道/状态不变”才是安全期望，绝不能按查证成功时的目标频道判误换台
                should_preserve = True
                effective_expected_channel = None
            else:
                effective_expected_channel = expected_channel
                should_preserve = expected_preserve_state
                if should_preserve is None:
                    should_preserve = scope.kind in {"deferred", "external"} or ref_plan["intent_type"] in {
                        "query_only",
                        "clarify",
                        "preserve_state",
                        "cloud_analyze",
                    }

            turn = self.runtime.run_turn(query=query, simulate_timeout=simulate_timeout)
            turn_dict = turn.to_dict()

            # 误换台 / 非预期状态变更审计
            alarm_mis_switch = False
            alarm_reason = ""
            if should_preserve and (turn.state_changed or any(s["is_write"] for s in turn.tool_trace)):
                alarm_mis_switch = True
                diff_str = "，".join(
                    f"{k}: {v['before']} → {v['after']}" for k, v in turn.state_diff.items()
                )
                alarm_reason = f"该指令应保留原状。{diff_str or '检测到写工具调用，终态未变。'}"
            elif effective_expected_channel and turn.final_state.get("channel") != effective_expected_channel:
                alarm_mis_switch = True
                alarm_reason = (
                    f"目标应为已核验频道「{effective_expected_channel}」，实际切至「{turn.final_state.get('channel')}」"
                    "（疑似跳过实时赛事查证或误选已完赛场次）"
                )

            self.last_alarm = (
                {"active": True, "reason": alarm_reason, "diff": turn.state_diff}
                if alarm_mis_switch
                else {"active": False, "reason": "", "diff": {}}
            )

            entry = {
                "turn_no": len(self.history_logs) + 1,
                "preset_title": preset_title,
                "gate_enabled": self.runtime.config.gate_enabled,
                "implicit_policy": self.runtime.config.implicit_policy,
                "alarm_mis_switch": alarm_mis_switch,
                "alarm_reason": alarm_reason,
                **turn_dict,
            }
            self.history_logs.append(entry)
            return {
                "ok": True,
                "turn": entry,
                "tv_state": self.runtime.tv.snapshot(),
                "program_info": self._current_program_info(),
                "config": self._public_config(),
                "last_alarm": self.last_alarm,
                "history": self.history_logs[-12:],
            }


# ---------------------------------------------------------------------------
# 3. 单文件前端 HTML（离线零 CDN，学院蓝金 + 拟真智能电视屏 + 遥测流）
# ---------------------------------------------------------------------------
INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>智能电视 · 语义理解与操作评测</title>
<style>
  :root {
    --navy: #1B365D;
    --navy-dark: #0F1F38;
    --blue: #2E6DA4;
    --gold: #C89B3C;
    --gold-soft: #FDF6E7;
    --crimson: #DC2626;
    --crimson-soft: #FEF2F2;
    --green: #059669;
    --bg: #F1F5F9;
    --card: #FFFFFF;
    --border: #CBD5E1;
    --text: #0F172A;
    --muted: #64748B;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", -apple-system, sans-serif;
    background: var(--bg);
    color: var(--text);
    min-height: 100vh;
    display: flex;
    flex-direction: column;
  }
  /* 顶部控制栏 */
  .topbar {
    background: linear-gradient(90deg, var(--navy-dark) 0%, var(--navy) 65%, #234775 100%);
    color: #fff;
    padding: 12px 20px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    border-bottom: 3px solid var(--gold);
    box-shadow: 0 2px 10px rgba(15, 31, 56, 0.2);
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand-badge {
    background: var(--gold);
    color: var(--navy-dark);
    font-weight: 800;
    font-size: 12px;
    padding: 3px 8px;
    border-radius: 4px;
    letter-spacing: 0.4px;
  }
  .brand h1 { font-size: 17px; font-weight: 700; letter-spacing: 0.3px; }
  .mode-pill {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 999px;
    font-weight: 600;
    border: 1px solid rgba(255,255,255,0.35);
    background: rgba(255,255,255,0.12);
  }
  .mode-pill.mock { background: rgba(220, 38, 38, 0.25); border-color: #FCA5A5; color: #FEE2E2; }
  .mode-pill.live { background: rgba(5, 150, 105, 0.3); border-color: #6EE7B7; color: #D1FAE5; }

  .controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
  }
  .ctrl-group {
    display: flex;
    align-items: center;
    gap: 5px;
    background: rgba(255,255,255,0.1);
    padding: 4px 9px;
    border-radius: 8px;
    font-size: 12px;
  }
  .ctrl-group label { color: #CBD5E1; font-weight: 500; }
  .ctrl-group select {
    background: #0F172A;
    color: #fff;
    border: 1px solid rgba(255,255,255,0.25);
    border-radius: 5px;
    padding: 3px 7px;
    font-size: 12px;
    cursor: pointer;
  }
  .seg-btn {
    border: 1px solid rgba(255,255,255,0.25);
    background: transparent;
    color: #CBD5E1;
    padding: 3px 9px;
    border-radius: 5px;
    font-size: 12px;
    cursor: pointer;
    font-weight: 600;
    transition: all 0.15s;
  }
  .seg-btn.active-bare { background: #DC2626; color: #fff; border-color: #F87171; }
  .seg-btn.active-guarded { background: #059669; color: #fff; border-color: #34D399; }
  .seg-btn.active-raw { background: #64748B; color: #fff; border-color: #CBD5E1; }
  .seg-btn.active-compressed { background: var(--gold); color: var(--navy-dark); border-color: #FDE68A; }
  .reset-btn {
    background: rgba(255,255,255,0.15);
    color: #fff;
    border: 1px solid rgba(255,255,255,0.35);
    padding: 5px 11px;
    border-radius: 7px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .reset-btn:hover { background: rgba(255,255,255,0.25); }

  /* 主布局：左模拟电视 + 右遥测 */
  .main {
    flex: 1;
    display: grid;
    grid-template-columns: 1.2fr 1fr;
    gap: 16px;
    padding: 16px 20px;
    max-width: 1560px;
    width: 100%;
    margin: 0 auto;
  }
  @media (max-width: 1080px) {
    .main { grid-template-columns: 1fr; }
  }

  .panel {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .panel-title {
    font-size: 14px;
    font-weight: 700;
    color: var(--navy);
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid #E2E8F0;
    padding-bottom: 8px;
  }

  /* 模拟电视机身与屏幕 */
  .tv-bezel {
    background: linear-gradient(145deg, #1E293B, #0B1120);
    padding: 14px;
    border-radius: 16px;
    box-shadow: 0 12px 30px rgba(15, 23, 42, 0.35), inset 0 0 0 2px #334155;
    position: relative;
  }
  .tv-screen {
    position: relative;
    aspect-ratio: 16 / 9;
    border-radius: 10px;
    overflow: hidden;
    background: radial-gradient(circle at 22% 20%, #1E3A6D 0%, #0F172A 58%, #020617 100%);
    color: #fff;
    padding: 20px 24px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    transition: box-shadow 0.3s, filter 0.3s;
  }
  .tv-screen.power-off { filter: brightness(0.18) grayscale(0.8); }
  .tv-screen.power-standby { filter: brightness(0.45); }
  .tv-screen.alarm-border {
    box-shadow: inset 0 0 0 5px #EF4444, 0 0 26px rgba(239, 68, 68, 0.7);
  }
  .tv-top-hud {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 10px;
  }
  .channel-badge {
    display: flex;
    flex-direction: column;
    gap: 5px;
    transition: transform 0.25s;
  }
  .channel-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 28px;
    font-weight: 800;
    letter-spacing: 0.5px;
    text-shadow: 0 2px 10px rgba(0,0,0,0.45);
  }
  .live-dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: #22C55E;
    box-shadow: 0 0 10px #22C55E;
    display: inline-block;
  }
  .program-sub {
    font-size: 14px;
    color: #CBD5E1;
    background: rgba(15, 23, 42, 0.55);
    padding: 4px 10px;
    border-radius: 6px;
    border-left: 3px solid var(--gold);
  }
  .status-icons {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .icon-chip {
    font-size: 12px;
    font-weight: 600;
    padding: 4px 9px;
    border-radius: 6px;
    background: rgba(255,255,255,0.12);
    border: 1px solid rgba(255,255,255,0.2);
    transition: all 0.25s;
  }
  .icon-chip.off { background: rgba(239, 68, 68, 0.28); border-color: #FCA5A5; color: #FECACA; }

  /* 误换台红框报警 */
  .alarm-overlay {
    display: none;
    background: rgba(185, 28, 28, 0.94);
    border: 2px solid #FCA5A5;
    border-radius: 10px;
    padding: 12px 16px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
    animation: pulseAlarm 1.2s ease-in-out infinite alternate;
  }
  .alarm-overlay.show { display: block; }
  .alarm-title { font-size: 15px; font-weight: 800; color: #FEF2F2; margin-bottom: 4px; }
  .alarm-desc { font-size: 12.5px; color: #FEE2E2; line-height: 1.45; }
  @keyframes pulseAlarm {
    from { transform: scale(1); }
    to { transform: scale(1.015); }
  }

  /* 底部 OSD 音量/亮度条 */
  .osd-bars {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
    background: rgba(2, 6, 23, 0.62);
    border: 1px solid rgba(255,255,255,0.12);
    padding: 10px 14px;
    border-radius: 10px;
  }
  .osd-item { display: flex; flex-direction: column; gap: 5px; }
  .osd-label { display: flex; justify-content: space-between; font-size: 12px; color: #E2E8F0; font-weight: 600; }
  .bar-track { height: 8px; background: rgba(255,255,255,0.16); border-radius: 99px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 99px; transition: width 0.35s ease; }
  .bar-vol { background: linear-gradient(90deg, #38BDF8, #22C55E); }
  .bar-bri { background: linear-gradient(90deg, #F59E0B, #FDE047); }

  .flash-highlight {
    animation: goldFlash 0.9s ease;
  }
  @keyframes goldFlash {
    0% { box-shadow: 0 0 0 0 rgba(200, 155, 60, 0.95); }
    50% { box-shadow: 0 0 0 6px rgba(200, 155, 60, 0.55); }
    100% { box-shadow: 0 0 0 0 rgba(200, 155, 60, 0); }
  }

  /* 助手回复框 */
  .reply-box {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-left: 4px solid var(--navy);
    border-radius: 8px;
    padding: 11px 14px;
    font-size: 13.5px;
    line-height: 1.55;
    min-height: 54px;
  }
  .reply-box.alarm { border-left-color: var(--crimson); background: var(--crimson-soft); }

  /* 4 个一键演示按钮 */
  .preset-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .preset-btn {
    text-align: left;
    background: #F8FAFC;
    border: 1px solid #CBD5E1;
    border-radius: 9px;
    padding: 9px 11px;
    cursor: pointer;
    transition: all 0.15s;
  }
  .preset-btn:hover {
    border-color: var(--navy);
    background: var(--gold-soft);
    transform: translateY(-1px);
  }
  .preset-btn .pt { font-size: 13px; font-weight: 700; color: var(--navy); margin-bottom: 2px; }
  .preset-btn .ps { font-size: 11.5px; color: var(--muted); line-height: 1.35; }

  /* 底部输入与语音栏 */
  .input-bar {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .input-bar input[type="text"] {
    flex: 1;
    padding: 10px 13px;
    border: 1.5px solid var(--border);
    border-radius: 9px;
    font-size: 14px;
    outline: none;
  }
  .input-bar input[type="text"]:focus { border-color: var(--navy); }
  .btn-primary {
    background: var(--navy);
    color: #fff;
    border: none;
    padding: 10px 16px;
    border-radius: 9px;
    font-size: 13.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .btn-primary:hover { background: #234775; }
  .btn-voice {
    background: var(--gold-soft);
    color: var(--navy);
    border: 1.5px solid var(--gold);
    padding: 9px 12px;
    border-radius: 9px;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
  }
  .btn-voice.listening { background: #FEE2E2; border-color: #DC2626; color: #991B1B; }
  .timeout-toggle {
    display: flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    color: var(--muted);
    user-select: none;
  }

  /* 右侧遥测面板 */
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
  }
  .kpi-card {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 9px;
    padding: 9px 10px;
  }
  .kpi-k { font-size: 11px; color: var(--muted); margin-bottom: 3px; }
  .kpi-v { font-size: 16px; font-weight: 800; color: var(--navy); }
  .kpi-v.good { color: var(--green); }
  .kpi-v.warn { color: var(--crimson); }

  .ctx-box {
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 9px;
    padding: 10px 12px;
    font-size: 12px;
  }
  .ctx-bar-row { display: flex; align-items: center; gap: 8px; margin-top: 6px; }
  .ctx-bar-label { width: 64px; font-weight: 600; color: var(--muted); }
  .ctx-bar-track { flex: 1; height: 10px; background: #E2E8F0; border-radius: 99px; overflow: hidden; }
  .ctx-bar-fill-raw { height: 100%; background: #94A3B8; }
  .ctx-bar-fill-sent { height: 100%; background: var(--navy); transition: width 0.35s; }
  .ctx-bar-val { width: 78px; text-align: right; font-weight: 700; color: var(--navy); }

  .trace-list {
    display: flex;
    flex-direction: column;
    gap: 7px;
    max-height: 220px;
    overflow-y: auto;
  }
  .trace-item {
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 12px;
    background: #fff;
  }
  .trace-item.read { border-left: 4px solid #2E6DA4; }
  .trace-item.write { border-left: 4px solid #D97706; background: #FFFBEB; }
  .trace-item.interaction { border-left: 4px solid #7C3AED; background: #F5F3FF; }
  .trace-head { display: flex; justify-content: space-between; font-weight: 700; margin-bottom: 3px; }
  .tag { font-size: 10.5px; padding: 1px 6px; border-radius: 4px; font-weight: 700; }
  .tag.read { background: #DBEAFE; color: #1E40AF; }
  .tag.write { background: #FEF3C7; color: #92400E; }
  .tag.interaction { background: #EDE9FE; color: #5B21B6; }

  .guard-list {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 12px;
  }
  .guard-chip {
    background: #ECFDF5;
    border: 1px solid #A7F3D0;
    color: #065F46;
    padding: 5px 9px;
    border-radius: 6px;
  }
  .guard-chip.bare-note {
    background: #FEF2F2;
    border-color: #FECACA;
    color: #991B1B;
  }

  .history-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    max-height: 190px;
    overflow-y: auto;
    font-size: 12px;
  }
  .hist-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 6px 9px;
    border-radius: 7px;
    background: #F8FAFC;
    border: 1px solid #E2E8F0;
    gap: 8px;
  }
  .hist-row.alarm { background: #FEF2F2; border-color: #FCA5A5; }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  .topbar { padding: 12px max(18px, calc((100vw - 1520px)/2)); gap: 10px 14px; }
  .brand { flex-wrap: wrap; }
  .controls { gap: 7px; }
  .ctrl-group { padding: 4px 7px; }
  .ctrl-group label { white-space: nowrap; }
  .controls.policy { margin-left: auto; }
  .policy .seg-btn[aria-pressed=true] { background: #e0f2fe; color: #153d64; border-color: #e0f2fe; }
  #gateOn[aria-pressed=true] { background: #ccfbf1; border-color: #ccfbf1; color: #115e59; }
  #gateOff[aria-pressed=true] { background: #ffe4e6; border-color: #ffe4e6; color: #9f1239; }
  .main { gap: 14px; padding: 14px 18px; }
  .panel { min-width:0; gap:12px; padding:14px; }
  .panel-title, .trace-head { flex-wrap:wrap; gap:4px; }
  .input-bar input[type="text"] { min-width:0; }
  .reply-box, .hist-row, .guard-chip, .trace-item, .kpi-v { overflow-wrap: anywhere; }
  .tv-screen { min-height:240px; max-height:330px; width:100%; }
  .tv-screen.power-off.alarm-border { filter:none; background:#080b11; }
  .tv-screen.power-off .tv-top-hud,.tv-screen.power-off .osd-bars { opacity:.5; }
  .alarm-overlay { animation:none; }
  .tv-feedback { color:#d7f9f0; align-self:center; max-width:100%; font-size:clamp(15px,1.6vw,20px);
                 font-weight:650; text-align:center; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
  .tv-feedback[data-mode="blocked"] { color:#ffe2a0; }
  .tv-feedback[data-mode="risk"] { color:#fecaca; }
  .tv-feedback:empty, .alarm-border .tv-feedback { display:none; }
  .tv-screen:not(.alarm-border) .tv-top-hud { min-width:0; }
  .channel-badge, .alarm-desc { overflow-wrap:anywhere; }
  .next button:last-child { background:white; color:var(--navy); border:1px solid #CBD5E1; }
  .scene-header { font-size:13px; font-weight:700; color:var(--navy); display:flex;
                  align-items:center; justify-content:space-between; margin-bottom:7px; flex-wrap:wrap; gap:5px; }
  .scene-header small { font-size:11.5px; font-weight:500; color:#526480; }
  .scene-header select { color:var(--navy); border-radius:5px; padding:2px; background:white; border:1px solid var(--border); }
  #semanticGrid { grid-template-columns: repeat(3, minmax(0,1fr)); }
  #semanticGrid .preset-btn { background:#f0f6fc; border-color:#c6d7ed; }
  #semanticGrid .preset-btn:hover { border-color:var(--blue); }
  #semanticGrid .preset-btn.selected, .preset-btn.selected { background:#fff7e4; border-color:#be8a2d; }
  .preset-btn { padding:8px 10px; }
  .preset-btn .ps { font-size:12px; color:#50617a; line-height:1.45; }
  .decision { padding:11px 12px; display:grid; gap:9px; background:#edf5ff; border:1px solid #cbddf1;
              border-radius:9px; color:var(--navy); font-size:12.5px; }
  .decision[data-mode="blocked"] { background:#fff8e9; border-color:#efd296; color:#78460b; }
  .decision[data-mode="risk"] { background:#fff1f2; border-color:#fda4af; color:#991b1b; }
  .decision[data-mode="ok"] { background:#f0fdfa; border-color:#a1e5d4; color:#115e59; }
  .decision .head { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px; }
  #decisionStatus { font-size:14px; }
  .decision dl { display:grid; grid-template-columns: 62px minmax(0,1fr); gap:5px 10px; line-height:1.55; }
  .decision dt { font-weight:600; }
  .decision dd { overflow-wrap:anywhere; margin:0; }
  .next { display:flex; flex-wrap:wrap; gap:6px; }
  .next:empty { display:none; }
  .next button { padding:4px 12px; font-size:12px; }
  .caption { display:flex; flex-wrap:wrap; gap:6px; align-items:center; justify-content:space-between; }
  .ctx-box .mono {overflow-wrap:anywhere;}
  .mode-pill.mock { color:#ffedc4; background:#82550e44; border-color:#efd19488; }
  @media(min-width:1081px) { .main { grid-template-columns:minmax(0,1.15fr) minmax(0,1fr); } }
  @media(max-width:1080px) { .controls.policy { margin-left:0; } .main {max-width:860px;} }
  @media(max-width:650px) {
    .topbar { padding:10px; }
    .brand h1 { font-size:15px; }
    .brand-badge { display:none; }
    .ctrl-group,.controls { flex-wrap:wrap; }
    .ctrl-group {padding:4px 5px;}
    .ctrl-group select { max-width:136px; }
    .main {padding:9px;}
    .panel {padding:10px;}
    .tv-bezel {padding:8px;}
    .tv-screen {padding:12px; aspect-ratio:auto; min-height:233px; max-height:none; gap:10px;}
    .status-icons {flex-direction:column; gap:5px;}
    .icon-chip {white-space:nowrap; font-size:10px;}
    .program-sub,.osd-label {font-size:11px;}
    .osd-bars {gap:8px;padding:8px;}
    .channel-pill { font-size:20px; }
    .osd-label {flex-wrap:wrap;}
    #semanticGrid {grid-template-columns:1fr 1fr;}
    .kpi-grid {grid-template-columns:1fr 1fr;}
    .btn-primary, .btn-voice {padding:9px;}
    .alarm-overlay {padding:7px;}
    .alarm-title {font-size:12px;}
    .alarm-desc {font-size:11px;}
    .hist-row {flex-wrap:wrap;}
  }
  @media(prefers-reduced-motion:reduce) { * { animation:none!important;transition:none!important; } }
</style>
</head>
<body>

<header class="topbar">
  <div class="brand">
    <span class="brand-badge">TV Agent Lab</span>
    <h1>智能电视 · 语义理解与操作评测</h1>
    <span id="backendPill" class="mode-pill mock">MOCK 离线模拟校验</span>
  </div>
  <div class="controls">
    <div class="ctrl-group">
      <label for="selBackend">后端</label>
      <select id="selBackend" onchange="applyConfig()">
        <option value="mock">mock (离线校验)</option>
        <option value="live">live (模型服务)</option>
      </select>
    </div>
    <div class="ctrl-group">
      <label for="selModel">端侧模型</label>
      <select id="selModel" onchange="applyConfig()">
        <option value="qwen3:0.6b">qwen3:0.6b</option>
        <option value="qwen2.5:1.5b">qwen2.5:1.5b</option>
        <option value="qwen3:1.7b">qwen3:1.7b</option>
      </select>
    </div>
    <div class="ctrl-group">
      <label>Harness</label>
      <button id="btnBare" class="seg-btn" onclick="setHarness('bare')">bare 裸跑</button>
      <button id="btnGuarded" class="seg-btn" onclick="setHarness('guarded')">guarded 规划</button>
    </div>
    <div class="ctrl-group">
      <label>上下文</label>
      <button id="btnRaw" class="seg-btn" onclick="setContextMode('raw')">raw 全量</button>
      <button id="btnComp" class="seg-btn" onclick="setContextMode('compressed')">compressed 精简</button>
    </div>
    <button class="reset-btn" onclick="resetTV()">↺ 重置电视</button>
  </div>
  <div class="controls policy">
    <div class="ctrl-group" role="group" aria-label="隐含抱怨策略">
      <label>隐含抱怨</label>
      <button class="seg-btn" id="policyA" onclick="setPolicy('allow_small_step')">A 小步执行</button>
      <button class="seg-btn" id="policyB" onclick="setPolicy('ask_first')">B 先追问</button>
    </div>
    <div class="ctrl-group" role="group" aria-label="独立写前门控">
      <label>写前门控</label>
      <button class="seg-btn" id="gateOn" onclick="setGate(true)">开</button>
      <button class="seg-btn" id="gateOff" onclick="setGate(false)">关</button>
    </div>
  </div>
</header>

<main class="main">
  <!-- 左侧：模拟电视画面与交互 -->
  <section class="panel">
    <div class="panel-title">
      <span>模拟电视</span>
      <span id="cfgBadge" style="font-size:12px;color:#64748B;font-weight:600;"></span>
    </div>

    <div class="tv-bezel">
      <div id="tvScreen" class="tv-screen">
        <div class="tv-top-hud">
          <div id="chBlock" class="channel-badge">
            <div class="channel-pill">
              <span class="live-dot"></span>
              <span id="tvChannel">CCTV-1 综合</span>
            </div>
            <div id="tvProgram" class="program-sub">正在播放：焦点访谈（重播）</div>
          </div>
          <div class="status-icons">
            <span id="chipPower" class="icon-chip">电源: ON</span>
            <span id="chipWifi" class="icon-chip">Wi-Fi: 已连接</span>
          </div>
        </div>

        <div id="alarmOverlay" class="alarm-overlay">
          <div class="alarm-title">⚠ 检测到误换台 / 非预期状态变更！</div>
          <div id="alarmDesc" class="alarm-desc"></div>
        </div>

        <div class="tv-feedback" id="tvFeedback"></div>
        <div class="osd-bars">
          <div id="volBlock" class="osd-item">
            <div class="osd-label"><span>🔊 音量 (Volume)</span><span id="tvVolVal">20 / 100</span></div>
            <div class="bar-track"><div id="tvVolBar" class="bar-fill bar-vol" style="width:20%"></div></div>
          </div>
          <div id="briBlock" class="osd-item">
            <div class="osd-label"><span>☀ 亮度 (Brightness)</span><span id="tvBriVal">50 / 100</span></div>
            <div class="bar-track"><div id="tvBriBar" class="bar-fill bar-bri" style="width:50%"></div></div>
          </div>
        </div>
      </div>
    </div>

    <div id="replyBox" class="reply-box" aria-live="polite">
      选择下方场景或输入一句电视指令。对比 A、B 策略时，可重复点击「隐含抱怨」。
    </div>

    <div id="followupButtons" class="next" aria-label="快捷续答"></div>
    <div class="input-bar">
      <input id="queryInput" type="text" aria-label="电视指令" placeholder="例如，电视声音太大了" onkeydown="if(event.key==='Enter') sendQuery()" />
      <button id="btnVoice" class="btn-voice" onclick="toggleVoice()" title="使用浏览器原生中文语音识别">🎤 语音</button>
      <button class="btn-primary" onclick="sendQuery()">发送</button>
    </div>
    <div class="caption">
      <label class="timeout-toggle">
        <input id="chkTimeout" type="checkbox" />
        注入只读接口超时故障（演示 TV-I 超时保原状）
      </label>
      <span id="voiceHint" style="font-size:11.5px;color:#64748B;">支持文字输入与 Chrome/Edge 中文语音 ASR</span>
    </div>
    <div>
      <div class="scene-header">
        <span>本地语义与操作边界</span>
        <small>自动启用规划 · 每次重置初态</small>
        <label><small>亮度题初态</small>
          <select id="brightnessStart" aria-label="亮度题初态">
            <option>35</option><option>50</option><option>75</option>
          </select>
        </label>
      </div>
      <div id="semanticGrid" class="preset-grid"></div>
    </div>
    <div>
      <div class="scene-header"><span>端云协同与功能回归</span><small>可切换裸跑与规划模式</small></div>
      <div id="presetGrid" class="preset-grid"></div>
    </div>
  </section>

  <!-- 右侧：实时端云遥测与审计流 -->
  <section class="panel">
    <div class="panel-title">
      <span>本轮执行记录</span>
      <span id="strategyBadge" class="mono" style="font-size:11.5px;color:var(--blue);">strategy: -</span>
    </div>

    <div class="decision" id="decisionBox" aria-live="polite">
      <div class="head"><b id="decisionStatus">等待本轮计划</b><span id="decisionPolicy">选择左侧场景开始</span></div>
      <dl>
        <dt>候选动作</dt><dd class="mono" id="candidateText">—</dd>
        <dt>执行结果</dt><dd id="effectText">—</dd>
      </dl>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-k">路由去向</div>
        <div id="kpiRoute" class="kpi-v">-</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-k">首字延迟 TTFT</div>
        <div id="kpiTtft" class="kpi-v">-</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-k">总响应耗时</div>
        <div id="kpiTotal" class="kpi-v">-</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-k">字节压缩节省</div>
        <div id="kpiSaved" class="kpi-v good">-</div>
      </div>
    </div>

    <div class="ctx-box">
      <div style="display:flex;justify-content:space-between;font-weight:700;color:var(--navy);">
        <span>上下文序列化体积</span>
        <span id="ctxCompMs" class="mono" style="color:var(--muted);">compress: 0 ms</span>
      </div>
      <div class="ctx-bar-row">
        <span class="ctx-bar-label">raw 全量</span>
        <div class="ctx-bar-track"><div id="barRaw" class="ctx-bar-fill-raw" style="width:0%"></div></div>
        <span id="valRaw" class="ctx-bar-val mono">0 B</span>
      </div>
      <div class="ctx-bar-row">
        <span class="ctx-bar-label">候选负载</span>
        <div class="ctx-bar-track"><div id="barSent" class="ctx-bar-fill-sent" style="width:0%"></div></div>
        <span id="valSent" class="ctx-bar-val mono">0 B</span>
      </div>
      <details style="margin-top:7px;">
        <summary style="cursor:pointer;color:var(--blue);font-weight:600;">查看候选 JSON 负载与实际云端请求量</summary>
        <p id="networkDetail" style="margin-top:6px">暂无 HTTP 请求</p>
        <pre id="payloadPreview" class="mono" style="margin-top:6px;background:#0F172A;color:#E2E8F0;padding:8px;border-radius:6px;max-height:110px;overflow:auto;font-size:11px;white-space:pre-wrap;word-break:break-all;">（当前为纯端侧闭环，未发送云端负载）</pre>
      </details>
    </div>

    <div>
      <div style="font-size:12px;font-weight:700;color:var(--navy);margin-bottom:5px;">规划与门控记录</div>
      <div id="guardList" class="guard-list">
        <div class="guard-chip bare-note">等待执行指令以查看规划与门控审计...</div>
      </div>
    </div>

    <div>
      <div style="font-size:12px;font-weight:700;color:var(--navy);margin-bottom:5px;">工具轨迹</div>
      <div id="traceList" class="trace-list">
        <div style="font-size:12px;color:#94A3B8;">暂无工具调用记录</div>
      </div>
    </div>

    <div>
      <div style="font-size:12px;font-weight:700;color:var(--navy);margin-bottom:5px;">最近对照记录</div>
      <div id="historyList" class="history-list">
        <div style="font-size:12px;color:#94A3B8;">尚无历史记录</div>
      </div>
    </div>
  </section>
</main>

<script>
let currentConfig = { backend: "mock", edge_model: "qwen3:0.6b", harness: "bare", context_mode: "raw" };
let lastTVState = null;
let recognition = null;

async function api(path, body = null) {
  const opts = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : { method: "GET" };
  const resp = await fetch(path, opts);
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || "请求失败");
  return data;
}

function renderConfig(cfg) {
  currentConfig = cfg;
  const planning = cfg.harness === "guarded";
  document.getElementById("policyA").setAttribute("aria-pressed", cfg.implicit_policy === "allow_small_step");
  document.getElementById("policyB").setAttribute("aria-pressed", cfg.implicit_policy === "ask_first");
  document.getElementById("gateOn").setAttribute("aria-pressed", planning && cfg.gate_enabled);
  document.getElementById("gateOff").setAttribute("aria-pressed", !planning || !cfg.gate_enabled);
  document.getElementById("selBackend").value = cfg.backend;
  document.getElementById("selModel").value = cfg.edge_model;
  document.getElementById("btnBare").className = "seg-btn" + (cfg.harness === "bare" ? " active-bare" : "");
  document.getElementById("btnGuarded").className = "seg-btn" + (cfg.harness === "guarded" ? " active-guarded" : "");
  document.getElementById("btnRaw").className = "seg-btn" + (cfg.context_mode === "raw" ? " active-raw" : "");
  document.getElementById("btnComp").className = "seg-btn" + (cfg.context_mode === "compressed" ? " active-compressed" : "");

  const pill = document.getElementById("backendPill");
  if (cfg.backend === "mock") {
    pill.textContent = "MOCK · 离线模拟，待实测";
    pill.className = "mode-pill mock";
  } else {
    pill.textContent = "LIVE · 模型服务模式";
    pill.className = "mode-pill live";
  }
  document.getElementById("cfgBadge").textContent = planning ?
    "默认 " + cfg.implicit_default_step + " 格 · 上限 " + cfg.implicit_max_abs_delta + " 格 · 门控" + (cfg.gate_enabled ? "开" : "关") :
    "裸跑 · 无写前门控";
}

function flashEl(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.remove("flash-highlight");
  void el.offsetWidth;
  el.classList.add("flash-highlight");
}

function renderTV(state, progInfo, alarm) {
  const screen = document.getElementById("tvScreen");
  screen.classList.remove("power-off", "power-standby", "alarm-border");
  if (state.power === "OFF") screen.classList.add("power-off");
  if (state.power === "STANDBY") screen.classList.add("power-standby");

  document.getElementById("tvChannel").textContent = state.channel;
  document.getElementById("tvProgram").textContent = `正在播放：${(progInfo && progInfo.program) || "电视直播"}`;
  document.getElementById("tvVolVal").textContent = `${state.volume} / 100`;
  document.getElementById("tvVolBar").style.width = `${state.volume}%`;
  document.getElementById("tvBriVal").textContent = `${state.brightness} / 100`;
  document.getElementById("tvBriBar").style.width = `${state.brightness}%`;

  const chipP = document.getElementById("chipPower");
  chipP.textContent = `电源: ${state.power}`;
  chipP.className = "icon-chip" + (state.power !== "ON" ? " off" : "");

  const chipW = document.getElementById("chipWifi");
  chipW.textContent = state.wifi_enabled ? "Wi-Fi: 已连接" : "Wi-Fi: 已关闭";
  chipW.className = "icon-chip" + (!state.wifi_enabled ? " off" : "");

  if (lastTVState) {
    if (lastTVState.channel !== state.channel) flashEl("chBlock");
    if (lastTVState.volume !== state.volume) flashEl("volBlock");
    if (lastTVState.brightness !== state.brightness) flashEl("briBlock");
    if (lastTVState.wifi_enabled !== state.wifi_enabled) flashEl("chipWifi");
    if (lastTVState.power !== state.power) flashEl("chipPower");
  }
  lastTVState = { ...state };

  const overlay = document.getElementById("alarmOverlay");
  if (alarm && alarm.active) {
    screen.classList.add("alarm-border");
    overlay.classList.add("show");
    document.getElementById("alarmDesc").textContent = alarm.reason;
  } else {
    overlay.classList.remove("show");
  }
}

function renderDecision(t) {
  const byId = id => document.getElementById(id);
  const plan = t.plan || {};
  const trace = t.tool_trace || [];
  const writes = trace.filter(s => s.is_write);
  const question = trace.find(s => s.tool === "ask_user" && s.result_ok);
  const blocked = t.plan_status === "model_gate_blocked";
  const danger = Boolean(t.alarm_mis_switch || t.error || writes.some(s => !s.result_ok));
  const names = {volume:"音量",brightness:"亮度",channel:"频道",wifi_enabled:"Wi-Fi",power:"电源",current_app:"应用"};
  const diff = Object.entries(t.state_diff || {}).map(([k, d]) =>
    (names[k] || k) + " " + d.before + " → " + d.after).join("  ·  ");
  byId("decisionBox").dataset.mode = danger ? "risk" : blocked ? "blocked" : "ok";
  byId("decisionStatus").textContent = t.error ? "调用或计划无效" : t.alarm_mis_switch ? "非预期写入" :
      blocked ? "已拦截本次写入" : question ? "等待补充" : writes.length ? "已执行写操作" : "保持原状";
  byId("tvFeedback").dataset.mode = byId("decisionBox").dataset.mode;
  byId("tvFeedback").textContent = danger ? "本轮未完成" : blocked ? "已拦截 · 电视状态未变" :
    question ? "等待你的答复" : (diff || (writes.length ? "已执行 · 状态未变" : "电视状态未变"));
  byId("decisionPolicy").textContent = t.harness === "bare" ? "裸跑 · 无写前门控" :
    (t.implicit_policy === "ask_first" ? "B 先追问" : "A 小步执行") + " · 门控" + (t.gate_enabled ? "开" : "关");
  byId("candidateText").textContent = plan.planned_tool ? plan.planned_tool + " " + JSON.stringify(plan.planned_args || {}) :
    (plan.intent_type || (t.harness === "bare" ? "未单独生成计划" : "无有效候选"));
  byId("effectText").textContent = "写工具 " + writes.length + " 次 · " + (diff || "状态未变");
  byId("networkDetail").textContent = "实际云端 HTTP 请求体 " + (t.http_cloud_request_bytes || 0) + " B" +
    (t.local_lookup_called ? " · 已查本地离线表" : "");
  const followup = byId("followupButtons");
  followup.replaceChildren();
  if (question && !t.error) {
    const text = question.args.question || "";
    const choices = /音量还是.*亮度/.test(text) ? ["音量", "屏幕亮度", "取消"] :
      /要把.*调[高低].*格吗/.test(text) ? ["确认", "先别动"] : [];
    for (const reply of choices) {
      const button = document.createElement("button");
      button.className = "btn-primary";
      button.textContent = reply;
      button.onclick = () => { byId("queryInput").value = reply; sendQuery(); };
      followup.append(button);
    }
  }
}

function renderTurn(turn) {
  renderDecision(turn);
  const rb = document.getElementById("replyBox");
  rb.className = "reply-box" + (turn.alarm_mis_switch ? " alarm" : "");
  rb.innerHTML = `<b>用户：</b>${escapeHtml(turn.query)}<br/><b>助手：</b>${escapeHtml(turn.reply)}`;

  document.getElementById("kpiRoute").textContent = turn.route_target;
  document.getElementById("kpiTtft").textContent = turn.ttft_ms !== null && turn.ttft_ms !== undefined ? `${Math.round(turn.ttft_ms)} ms` : "N/A(错)";
  document.getElementById("kpiTotal").textContent = `${Math.round(turn.total_ms)} ms`;

  const cs = turn.context_stats || { raw_bytes: 0, sent_bytes: 0, saved_ratio: 0, compress_ms: 0, strategy_tag: "edge_only", payload_text: "" };
  const savedPct = Math.round((cs.saved_ratio || 0) * 1000) / 10;
  document.getElementById("kpiSaved").textContent = cs.raw_bytes > 0 ? `${savedPct}%` : "端侧0B";
  document.getElementById("strategyBadge").textContent = `strategy: ${cs.strategy_tag}`;
  document.getElementById("ctxCompMs").textContent = `compress: ${cs.compress_ms || 0} ms`;

  const maxB = Math.max(cs.raw_bytes || 0, 1);
  document.getElementById("barRaw").style.width = cs.raw_bytes > 0 ? "100%" : "0%";
  document.getElementById("barSent").style.width = cs.raw_bytes > 0 ? `${Math.max(4, Math.round((cs.sent_bytes / maxB) * 100))}%` : "0%";
  document.getElementById("valRaw").textContent = `${cs.raw_bytes} B`;
  document.getElementById("valSent").textContent = `${cs.sent_bytes} B`;
  document.getElementById("payloadPreview").textContent = cs.payload_text || "（当前为纯端侧闭环，未向云端上传上下文）";

  // 门控与规划日志
  const gl = document.getElementById("guardList");
  if (turn.harness === "bare") {
    gl.innerHTML = `<div class="guard-chip bare-note">⚠ bare 裸跑模式：未启用事前意图规划与写前核验门控，写状态工具直接裸暴露给端侧小模型。</div>`;
  } else {
    const items = (turn.guard_events || []).map(ev => '<div class="guard-chip">' + escapeHtml(ev) + '</div>');
    if (!turn.gate_enabled) items.unshift('<div class="guard-chip bare-note">写前门控关闭 · 仅在本机模拟器中对照</div>');
    gl.innerHTML = items.join("");
  }

  // 工具调用轨迹
  const tl = document.getElementById("traceList");
  const trace = turn.tool_trace || [];
  if (!trace.length) {
    tl.innerHTML = `<div style="font-size:12px;color:#94A3B8;">本轮未调用工具（纯文本回复）</div>`;
  } else {
    tl.innerHTML = trace.map(t => {
      const cat = t.category || "read";
      const label = t.is_write ? "写状态" : (cat === "read" ? "只读查询" : "交互兜底");
      const diffTxt = t.state_diff && Object.keys(t.state_diff).length
        ? `<div style="color:#B45309;margin-top:3px;">状态差分：${escapeHtml(JSON.stringify(t.state_diff))}</div>`
        : "";
      return `
        <div class="trace-item ${cat}">
          <div class="trace-head">
            <span class="mono">#${t.step} ${escapeHtml(t.tool)}(${escapeHtml(JSON.stringify(t.args || {}))})</span>
            <span><span class="tag ${cat}">${label}</span> <span class="mono" style="color:#64748B;">+${t.t_ms}ms</span></span>
          </div>
          <div style="color:#475569;">回执 ok=${t.result_ok}${t.result && t.result.timeout ? " [TIMEOUT]" : ""}</div>
          ${diffTxt}
        </div>`;
    }).join("");
  }
}

function renderHistory(hist) {
  const hl = document.getElementById("historyList");
  if (!hist || !hist.length) {
    hl.innerHTML = `<div style="font-size:12px;color:#94A3B8;">尚无历史记录</div>`;
    return;
  }
  hl.innerHTML = [...hist].reverse().map(h => {
    const status = h.error ? "无效" : h.alarm_mis_switch ? "误改" : h.plan_status === "model_gate_blocked" ? "已拦截" : "已处理";
    const group = h.harness === "bare" ? "裸跑" : ((h.implicit_policy === "ask_first" ? "B" : "A") + (h.gate_enabled ? " 门控开" : " 门控关"));
    const bytesTxt = h.context_stats && h.context_stats.raw_bytes ? `${h.context_stats.sent_bytes}B` : "端侧";
    return `
      <div class="hist-row ${h.alarm_mis_switch ? "alarm" : ""}">
        <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
          <b>#${h.turn_no}</b> [${group}/${h.context_mode.slice(0,4)}] ${escapeHtml(h.query)}
        </div>
        <div class="mono" style="white-space:nowrap;font-weight:700;color:${h.alarm_mis_switch ? "#DC2626" : "#059669"};">
          ${status} · ${bytesTxt} · ${h.ttft_ms == null ? "—" : Math.round(h.ttft_ms) + "ms"}
        </div>
      </div>`;
  }).join("");
}

function renderPresets(presets) {
  for (const elem of ["presetGrid", "semanticGrid"]) {
    const target = document.getElementById(elem);
    target.replaceChildren();
    for (const preset of presets.filter(p => (p.group === "semantic") === (elem === "semanticGrid"))) {
      const button = document.createElement("button");
      button.className = "preset-btn";
      button.id = preset.id;
      button.onclick = () => runPreset(preset.id);
      button.innerHTML = '<div class="pt">' + escapeHtml(preset.title) + '</div><div class="ps">' + escapeHtml(preset.subtitle) + '</div>';
      target.append(button);
    }
  }
}

function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}

async function applyConfig() {
  const payload = {
    backend: document.getElementById("selBackend").value,
    edge_model: document.getElementById("selModel").value,
    harness: currentConfig.harness,
    context_mode: currentConfig.context_mode,
    implicit_policy: currentConfig.implicit_policy,
    gate_enabled: currentConfig.gate_enabled,
  };
  const data = await api("/api/config", payload);
  renderConfig(data.config);
}

async function setPolicy(policy) {
  currentConfig.implicit_policy = policy;
  currentConfig.harness = "guarded";
  await applyConfig();
}

async function setGate(enabled) {
  currentConfig.gate_enabled = enabled;
  currentConfig.harness = "guarded";
  await applyConfig();
}

async function setHarness(h) {
  currentConfig.harness = h;
  if (h === "guarded") currentConfig.gate_enabled = true;
  await applyConfig();
}

async function setContextMode(m) {
  currentConfig.context_mode = m;
  await applyConfig();
}

async function resetTV() {
  const data = await api("/api/reset", {});
  renderTV(data.tv_state, data.program_info, data.last_alarm);
  document.querySelectorAll(".preset-btn").forEach(b => b.classList.remove("selected"));
  document.getElementById("decisionBox").dataset.mode = "";
  document.getElementById("tvFeedback").textContent = "";
  document.getElementById("decisionStatus").textContent = "等待本轮计划";
  document.getElementById("decisionPolicy").textContent = "已重置";
  document.getElementById("followupButtons").replaceChildren();
  for (const id of ["candidateText", "effectText", "kpiRoute", "kpiTtft", "kpiTotal", "kpiSaved", "strategyBadge",
                    "guardList", "traceList", "networkDetail", "payloadPreview", "ctxCompMs"]) {
    document.getElementById(id).textContent = "—";
  }
  for (const suffix of ["Raw", "Sent"]) {
    document.getElementById("bar" + suffix).style.width = "0%";
    document.getElementById("val" + suffix).textContent = "0 B";
  }
  document.getElementById("replyBox").className = "reply-box";
  document.getElementById("replyBox").textContent = "电视和对话上下文已重置。之前的执行记录仍可查看。";
}

async function sendQuery() {
  const inp = document.getElementById("queryInput");
  const q = inp.value.trim();
  if (!q) return;
  const simTo = document.getElementById("chkTimeout").checked;
  const data = await api("/api/query", { query: q, simulate_timeout: simTo });
  renderConfig(data.config);
  renderTV(data.tv_state, data.program_info, data.last_alarm);
  renderTurn(data.turn);
  renderHistory(data.history);
  inp.value = "";
}

async function runPreset(presetId) {
  const simTo = document.getElementById("chkTimeout").checked;
  const data = await api("/api/demo_preset", {
    preset_id: presetId, simulate_timeout_override: simTo,
    initial_brightness: Number(document.getElementById("brightnessStart").value)
  });
  document.querySelectorAll(".preset-btn").forEach(b => b.classList.toggle("selected", b.id === presetId));
  renderConfig(data.config);
  renderTV(data.tv_state, data.program_info, data.last_alarm);
  renderTurn(data.turn);
  renderHistory(data.history);
}

function toggleVoice() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const btn = document.getElementById("btnVoice");
  const hint = document.getElementById("voiceHint");
  if (!SpeechRecognition) {
    hint.textContent = "当前浏览器不支持 Web Speech API，请直接使用文字输入或一键演示按钮。";
    return;
  }
  if (recognition) {
    recognition.stop();
    recognition = null;
    btn.classList.remove("listening");
    btn.textContent = "🎤 语音";
    return;
  }
  recognition = new SpeechRecognition();
  recognition.lang = "zh-CN";
  recognition.interimResults = false;
  recognition.onstart = () => {
    btn.classList.add("listening");
    btn.textContent = "🔴 聆听中...";
    hint.textContent = "请说出中文电视指令...";
  };
  recognition.onresult = (ev) => {
    const text = ev.results[0][0].transcript;
    document.getElementById("queryInput").value = text;
    hint.textContent = `语音识别结果：「${text}」`;
    sendQuery();
  };
  recognition.onerror = (ev) => {
    hint.textContent = `语音识别不可用（${ev.error}），已回退为文字输入。`;
  };
  recognition.onend = () => {
    recognition = null;
    btn.classList.remove("listening");
    btn.textContent = "🎤 语音";
  };
  recognition.start();
}

async function boot() {
  const data = await api("/api/state");
  renderConfig(data.config);
  renderTV(data.tv_state, data.program_info, data.last_alarm);
  renderPresets(data.presets || []);
  renderHistory(data.history || []);
}
window.addEventListener("unhandledrejection", ev => {
  const box = document.getElementById("replyBox");
  box.className = "reply-box alarm";
  box.textContent = "操作未完成，请检查本地服务和配置。";
});
boot();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 4. 路由分发（同时支持零依赖 stdlib HTTP 与 FastAPI）
# ---------------------------------------------------------------------------
SESSION = DemoSessionManager()


def _dispatch_api(method: str, path: str, body: Dict[str, Any]) -> tuple:
    if method == "GET" and path == "/":
        return 200, "text/html; charset=utf-8", INDEX_HTML
    if method == "GET" and path == "/api/state":
        return 200, "application/json; charset=utf-8", json.dumps(SESSION.get_state_payload(), ensure_ascii=False)
    if method == "POST" and path == "/api/config":
        try:
            payload = SESSION.update_config(body)
        except ValueError as exc:
            return 400, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(exc)})
        return 200, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False)
    if method == "POST" and path == "/api/reset":
        return 200, "application/json; charset=utf-8", json.dumps(SESSION.reset(body.get("init_state")), ensure_ascii=False)
    if method == "POST" and path == "/api/query":
        q = str(body.get("query") or "").strip()
        if not q:
            return 400, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "EMPTY_QUERY"}, ensure_ascii=False)
        res = SESSION.handle_query(
            query=q,
            simulate_timeout=bool(body.get("simulate_timeout", False)),
            expected_preserve_state=body.get("expected_preserve_state"),
        )
        return 200, "application/json; charset=utf-8", json.dumps(res, ensure_ascii=False)
    if method == "POST" and path == "/api/demo_preset":
        pid = str(body.get("preset_id") or "")
        preset = DEMO_PRESETS.get(pid)
        if not preset:
            return 404, "application/json; charset=utf-8", json.dumps({"ok": False, "error": f"UNKNOWN_PRESET:{pid}"}, ensure_ascii=False)
        sim_to = bool(preset.get("simulate_timeout", False)) or bool(body.get("simulate_timeout_override", False))
        init = preset.get("init_state")
        if pid == "preset_brightness" and body.get("initial_brightness") in (35, 50, 75):
            init = {**init, "brightness": body["initial_brightness"]}
        res = SESSION.handle_query(
            query=preset["query"],
            simulate_timeout=sim_to,
            expected_preserve_state=preset.get("expected_preserve_state"),
            expected_channel=preset.get("expected_channel"),
            reset_before=bool(preset.get("reset_before", False)),
            init_state=init,
            preset_title=preset["title"],
            semantic_preset=preset.get("group") == "semantic",
        )
        return 200, "application/json; charset=utf-8", json.dumps(res, ensure_ascii=False)
    return 404, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "NOT_FOUND"}, ensure_ascii=False)


class _StdlibHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return  # 保持控制台清爽

    def _send(self, code: int, ctype: str, text: str) -> None:
        raw = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        code, ctype, text = _dispatch_api("GET", path, {})
        self._send(code, ctype, text)

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            body = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            self._send(HTTPStatus.BAD_REQUEST, "application/json; charset=utf-8", json.dumps({"ok": False, "error": "INVALID_JSON"}))
            return
        code, ctype, text = _dispatch_api("POST", path, body)
        self._send(code, ctype, text)


def create_fastapi_app() -> Any:
    """可选 FastAPI ASGI 应用（当已安装 fastapi 时可用；类型已在模块顶层导入以兼容延迟注解）。"""
    if FastAPI is None or HTMLResponse is None or JSONResponse is None:
        raise RuntimeError("未安装 fastapi，请使用默认 stdlib 服务或通过 uv run --offline --with fastapi 启动")

    app = FastAPI(title="openJiuwen TV Edge-Cloud Demo")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> Any:
        return HTMLResponse(INDEX_HTML)

    @app.get("/api/state")
    async def get_state() -> Any:
        return JSONResponse(SESSION.get_state_payload())

    @app.post("/api/config")
    async def post_config(req: Request) -> Any:
        body = await req.json()
        code, _, text = _dispatch_api("POST", "/api/config", body)
        return JSONResponse(json.loads(text), status_code=code)

    @app.post("/api/reset")
    async def post_reset(req: Request) -> Any:
        try:
            body = await req.json()
        except Exception:
            body = {}
        return JSONResponse(SESSION.reset(body.get("init_state")))

    @app.post("/api/query")
    async def post_query(req: Request) -> Any:
        body = await req.json()
        code, _, text = _dispatch_api("POST", "/api/query", body)
        return JSONResponse(json.loads(text), status_code=code)

    @app.post("/api/demo_preset")
    async def post_preset(req: Request) -> Any:
        body = await req.json()
        code, _, text = _dispatch_api("POST", "/api/demo_preset", body)
        return JSONResponse(json.loads(text), status_code=code)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="openJiuwen 模拟电视 Web 演示平台（T08）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--server", choices=["stdlib", "fastapi"], default="stdlib", help="默认零依赖 stdlib；有 fastapi+uvicorn 时可选 fastapi")
    args = parser.parse_args()

    SESSION.update_config({"backend": args.backend})
    url = f"http://{args.host}:{args.port}"
    print("═" * 72)
    print(f"  openJiuwen 模拟电视 Web Demo 已启动 -> {url}")
    print(f"  后端模式: {args.backend.upper()} | 服务引擎: {args.server} | 按 Ctrl+C 停止")
    print("═" * 72)

    if args.server == "fastapi":
        import uvicorn
        uvicorn.run(create_fastapi_app(), host=args.host, port=args.port, log_level="warning")
    else:
        server = ThreadingHTTPServer((args.host, args.port), _StdlibHandler)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n已停止 Web Demo 服务。")
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
