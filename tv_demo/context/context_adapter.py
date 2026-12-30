#!/usr/bin/env python3
"""
端云上下文构造与可热插拔压缩适配器（T03 · 方向 C 双人联调硬契约）。

上下文接口约定
    build_cloud_payload(user_query, tv_state, dialog_history, screen_context, mode="compressed") -> dict
固定返回字段：
    {
        "payload_text": str,    # 实际发往云端的文本/JSON（compressed 模式保证合法 JSON）
        "raw_bytes": int,       # raw 模式 UTF-8 字节数（同题基准）
        "sent_bytes": int,      # 实际发送 UTF-8 字节数
        "saved_ratio": float,   # (raw_bytes - sent_bytes) / max(1, raw_bytes)
        "compress_ms": float,   # 本地压缩处理耗时（ms）
        "strategy_tag": str     # 如 "raw_full" / "json_delta_v1" / "student_custom_v1"
    }

================================================================================
【C 组同学热插拔接入指引（3 行替换）】
1. 在独立模块或本文件下方实现自定义压缩函数：
       def my_compress(user_query, tv_state, dialog_history, screen_context):
           # 返回 (可 JSON 序列化的 dict 或 JSON 字符串, 策略标签字符串)
           return {"q": user_query, "tv": {"ch": tv_state.get("channel")}}, "student_custom_v1"
2. 调用 register_custom_compressor(my_compress) 或直接将 CUSTOM_COMPRESSOR = my_compress。
3. 直接运行 `python3 -m tv_demo eval --backend mock`（或 `--backend live`）与 `python3 -m tv_demo report`，
   即可自动对比 raw vs 你的自定义压缩算法在字节数、压缩率与延迟上的变化。
================================================================================
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from tv_demo.simulator.tv_state import MockTVState, build_full_screen_context, normalize_channel_name

CompressorReturn = Tuple[Union[Dict[str, Any], str], str]
CompressorFn = Callable[
    [str, Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]],
    CompressorReturn,
]

# ---------------------------------------------------------------------------
# 【热插拔插件入口】C 组同学直接替换此变量，或调用 register_custom_compressor()
# ---------------------------------------------------------------------------
CUSTOM_COMPRESSOR: Optional[CompressorFn] = None


def register_custom_compressor(fn: CompressorFn) -> None:
    """动态注册自定义上下文压缩算法（用于双人联调与消融实验）。"""
    global CUSTOM_COMPRESSOR
    CUSTOM_COMPRESSOR = fn


def reset_custom_compressor() -> None:
    """恢复为内置默认压缩器 `json_delta_v1`。"""
    global CUSTOM_COMPRESSOR
    CUSTOM_COMPRESSOR = None


# ---------------------------------------------------------------------------
# 内置第一版确定性结构化裁剪压缩器（json_delta_v1）
# 对齐 Week02 HomeBench 统计思路（全屋 ~4.8 KB → 电视精简态 ~300–500 B）
# ---------------------------------------------------------------------------
def _summarize_recent_history(dialog_history: List[Dict[str, Any]], max_turns: int = 2) -> List[Dict[str, str]]:
    """仅保留最近 2 条有效对话/动作摘要，剔除冗长描述。"""
    if not dialog_history:
        return []
    compact: List[Dict[str, str]] = []
    for item in dialog_history[-max_turns:]:
        role = str(item.get("role", "user"))[:1]  # u / a / t
        content = str(item.get("content", "")).strip().replace("\n", " ")
        if len(content) > 48:
            content = content[:47] + "…"
        if content:
            compact.append({"r": role, "c": content})
    return compact


def _extract_relevant_candidates(
    user_query: str,
    screen_context: Dict[str, Any],
) -> List[Dict[str, str]]:
    """按用户当前意图，仅提取最小相关候选频道片段（最多 3 条）。"""
    banner = screen_context.get("epg_full_banner") or []
    if not banner:
        return []

    q_lower = user_query.lower()
    matched: List[Dict[str, str]] = []

    # 1) 显式频道名匹配
    for item in banner:
        ch_name = str(item.get("channel", ""))
        short = ch_name.split(" ")[0].lower()
        if ch_name.lower() in q_lower or (short and short in q_lower):
            matched.append({"ch": ch_name, "now": str(item.get("now", ""))[:26]})

    # 2) 按垂类关键词提取最小候选
    if not matched:
        category_hints = [
            (("篮球", "nba", "cba", "足球", "英超", "中超", "排球", "女排", "比分", "比赛", "球赛"), "体育"),
            (("电影", "大片", "科幻"), "电影"),
            (("新闻", "时讯", "联播"), "新闻"),
            (("少儿", "儿童", "动画", "熊出没"), "少儿"),
            (("纪录片", "纪实"), "纪实"),
        ]
        for kws, target_cat in category_hints:
            if any(kw in q_lower for kw in kws):
                for item in banner:
                    if item.get("category") == target_cat:
                        matched.append({"ch": str(item.get("channel", "")), "now": str(item.get("now", ""))[:26]})
                break

    return matched[:3]


def default_json_delta_compressor(
    user_query: str,
    tv_state: Dict[str, Any],
    dialog_history: List[Dict[str, Any]],
    screen_context: Dict[str, Any],
) -> CompressorReturn:
    """
    第一版内置确定性结构化裁剪压缩器：
    - 仅保留核心 4 字段（power / channel / volume / brightness；仅网络相关时附加 wifi）
    - 仅保留最近 2 轮有效动作摘要
    - 仅提取与当前意图强相关的最小候选节目条目（≤3 条）
    """
    core_tv: Dict[str, Any] = {
        "pw": tv_state.get("power", "ON"),
        "ch": normalize_channel_name(str(tv_state.get("channel", "CCTV-1 综合"))),
        "vol": tv_state.get("volume", 20),
        "bri": tv_state.get("brightness", 50),
    }
    q_lower = user_query.lower()
    if any(k in q_lower for k in ("wifi", "wi-fi", "无线", "网络", "联网")):
        core_tv["wifi"] = bool(tv_state.get("wifi_enabled", True))

    compressed_obj: Dict[str, Any] = {
        "q": user_query,
        "tv": core_tv,
    }
    recent = _summarize_recent_history(dialog_history, max_turns=2)
    if recent:
        compressed_obj["hist"] = recent
    cands = _extract_relevant_candidates(user_query, screen_context)
    if cands:
        compressed_obj["cand"] = cands

    return compressed_obj, "json_delta_v1"


def build_cloud_payload(
    user_query: str,
    tv_state: Dict[str, Any],
    dialog_history: List[Dict[str, Any]],
    screen_context: Optional[Dict[str, Any]],
    mode: str = "compressed",
) -> Dict[str, Any]:
    """
    按统一接口契约构造端到云请求负载，并同步计算 raw 基准字节数与压缩省流比。
    """
    if mode not in {"raw", "compressed"}:
        raise ValueError(f"Unsupported context mode: {mode!r} (expected 'raw' or 'compressed')")

    effective_screen = screen_context if screen_context else build_full_screen_context(tv_state)
    raw_obj = {
        "user_query": user_query,
        "tv_state": tv_state,
        "dialog_history": dialog_history or [],
        "screen_context": effective_screen,
    }
    raw_text = json.dumps(raw_obj, ensure_ascii=False, separators=(",", ":"))
    raw_bytes = len(raw_text.encode("utf-8"))

    if mode == "raw":
        return {
            "payload_text": raw_text,
            "raw_bytes": raw_bytes,
            "sent_bytes": raw_bytes,
            "saved_ratio": 0.0,
            "compress_ms": 0.0,
            "strategy_tag": "raw_full",
        }

    t0 = time.perf_counter()
    compressor = CUSTOM_COMPRESSOR or default_json_delta_compressor
    compressed_data, strategy_tag = compressor(
        user_query,
        tv_state,
        dialog_history or [],
        effective_screen,
    )
    if isinstance(compressed_data, str):
        # 校验返回字符串为合法 JSON
        parsed = json.loads(compressed_data)
        payload_text = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
    else:
        payload_text = json.dumps(compressed_data, ensure_ascii=False, separators=(",", ":"))
    compress_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    sent_bytes = len(payload_text.encode("utf-8"))
    saved_ratio = round((raw_bytes - sent_bytes) / max(1, raw_bytes), 4)
    return {
        "payload_text": payload_text,
        "raw_bytes": raw_bytes,
        "sent_bytes": sent_bytes,
        "saved_ratio": saved_ratio,
        "compress_ms": compress_ms,
        "strategy_tag": str(strategy_tag),
    }


def _self_test() -> None:
    tv = MockTVState().snapshot()
    full_ctx = build_full_screen_context(tv)
    sample_history = [
        {"role": "user", "content": "把音量调到 25"},
        {"role": "assistant", "content": "已将电视音量调整为 25。"},
        {"role": "user", "content": "看看新闻台"},
        {"role": "assistant", "content": "已切换到 CCTV-13 新闻。"},
    ]
    queries = [
        "切到正在直播、分差最小的篮球赛",
        "今晚 CCTV-5 有什么比赛？",
        "推荐三部类似《三体》的高分科幻剧",
        "现在电视 Wi-Fi 打开了吗？",
    ]
    for q in queries:
        raw_res = build_cloud_payload(q, tv, sample_history, full_ctx, mode="raw")
        cmp_res = build_cloud_payload(q, tv, sample_history, full_ctx, mode="compressed")
        assert raw_res["sent_bytes"] == raw_res["raw_bytes"]
        assert raw_res["saved_ratio"] == 0.0
        assert cmp_res["raw_bytes"] == raw_res["raw_bytes"]
        assert cmp_res["saved_ratio"] >= 0.70, f"saved_ratio too low ({cmp_res['saved_ratio']}) for query={q}"
        parsed = json.loads(cmp_res["payload_text"])
        assert isinstance(parsed, dict) and parsed.get("q") == q

    # 测试热插拔自定义压缩器接口
    def _dummy_student_compressor(q, tv_st, hist, scr):
        _ = hist, scr
        return {"q": q, "ch": tv_st["channel"]}, "student_custom_v1"

    register_custom_compressor(_dummy_student_compressor)
    try:
        custom_res = build_cloud_payload("测试自定义插件", tv, sample_history, full_ctx, mode="compressed")
        assert custom_res["strategy_tag"] == "student_custom_v1"
        assert custom_res["saved_ratio"] > 0.95
    finally:
        reset_custom_compressor()

    sample_cmp = build_cloud_payload(queries[0], tv, sample_history, full_ctx, mode="compressed")
    print(
        f"[context_adapter.py self-test OK] raw={sample_cmp['raw_bytes']} B -> "
        f"compressed={sample_cmp['sent_bytes']} B (saved={sample_cmp['saved_ratio']*100:.1f}%, "
        f"compress_ms={sample_cmp['compress_ms']} ms)"
    )


if __name__ == "__main__":
    _self_test()
