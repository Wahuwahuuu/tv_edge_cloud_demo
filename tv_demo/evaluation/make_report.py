#!/usr/bin/env python3
"""
G1–G4 评测结果汇总表、学院蓝金高清对比图与基金草稿生成器（T07 · 复核加固版）。

科研计量与数据诚实护栏：
1. `--backend mock` 生成的全部表格、图表与基金草稿强制标注：
      [离线模拟校验数据，待接入真实 Qwen-0.6B/1.5B live 实测替换]
2. 剔除失败样本与 `ttft_ms is None`（绝不把失败调用的 0 ms 混入延迟均值），
   并在汇总表中明示可用样本量、调用错误数、有效计划率与模型独立得分。
3. 当 `--backend live` 出现全部调用失败（可用样本=0）或 guarded 有效计划率为 0% 时，
   禁止输出“基于实机 Live 评测”标题与正向结论，强制输出失效告警并拒绝产出误导性基金稿。
4. 严格区分：实际云端 HTTP 请求数/实发 HTTP 请求体字节 vs 本地离线查表次数 vs 上下文序列化体积对照。
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from tv_demo import PROJECT_ROOT as BASE_DIR

RUNS_DIR = BASE_DIR / "outputs" / "runs"
LATEST_DIR = BASE_DIR / "outputs" / "latest_report"

MOCK_WATERMARK = "[离线模拟校验数据，待接入真实 Qwen-0.6B/1.5B live 实测替换]"
INVALID_LIVE_NOTICE = "[实测无效：服务调用失败或有效计划率为 0%，禁止用于模型能力结论、论文或基金材料]"

COLOR_NAVY = "#1B365D"
COLOR_BLUE = "#2E6DA4"
COLOR_GOLD = "#C89B3C"
COLOR_CRIMSON = "#B93B3B"
COLOR_BG = "#FFFFFF"
COLOR_GRID = "#E2E8F0"


def find_latest_results() -> Path:
    if not RUNS_DIR.exists():
        raise FileNotFoundError(f"未找到批跑目录：{RUNS_DIR}，请先运行 python3 -m tv_demo eval")
    candidates = sorted(RUNS_DIR.glob("*/results.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError(f"目录 {RUNS_DIR} 下未找到任何 results.jsonl")
    return candidates[0]


def percentile(values: List[float], p: float) -> Optional[float]:
    if not values:
        return None
    xs = sorted(values)
    k = (len(xs) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return xs[int(k)]
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def load_records(jsonl_path: Path) -> Tuple[List[Dict[str, Any]], bool]:
    records: List[Dict[str, Any]] = []
    with jsonl_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    assert records, f"{jsonl_path} 为空"
    is_mock = any(r.get("run_config", {}).get("backend") == "mock" for r in records)
    return records, is_mock


def _is_run_invalid_live(summary: List[Dict[str, Any]], is_mock: bool) -> bool:
    if is_mock:
        return False
    total_valid = sum(s["valid_n"] for s in summary)
    if total_valid == 0:
        return True
    guarded_groups = [s for s in summary if s["harness"] == "guarded"]
    if guarded_groups and sum(s["valid_plan_cnt"] for s in guarded_groups) == 0:
        return True
    return False


def aggregate_groups(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    order: List[str] = []
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in records:
        gid = r["group_id"]
        if gid not in grouped:
            order.append(gid)
            grouped[gid] = []
        grouped[gid].append(r)

    summary: List[Dict[str, Any]] = []
    for gid in order:
        rows = grouped[gid]
        n = len(rows)
        cfg = rows[0]["run_config"]
        label = rows[0].get("group_label", gid)

        error_cnt = sum(1 for r in rows if r.get("error"))
        service_err_cnt = sum(1 for r in rows if r.get("plan_status") == "service_error")
        plan_invalid_cnt = sum(1 for r in rows if r.get("plan_status") == "plan_invalid")
        valid_n = n - error_cnt

        valid_plan_cnt = sum(
            1 for r in rows
            if r.get("metrics", {}).get("plan_valid", r.get("plan_status") not in {"plan_invalid", "service_error"})
        )
        model_direct_cnt = sum(1 for r in rows if r.get("metrics", {}).get("model_direct_strict"))
        gate_blocked_cnt = sum(1 for r in rows if r.get("plan_status") == "model_gate_blocked")

        strict_cnt = sum(1 for r in rows if r["metrics"]["strict_qualified"])
        surf_cnt = sum(1 for r in rows if r["metrics"]["task_success"])

        by_cat: Dict[str, Tuple[int, int]] = {}
        for cat in ("TV-C", "TV-Q", "TV-R", "TV-I"):
            sub = [r for r in rows if r["category"] == cat]
            ok = sum(1 for r in sub if r["metrics"]["strict_qualified"])
            by_cat[cat] = (ok, len(sub))

        qi_rows = [r for r in rows if r["category"] in ("TV-Q", "TV-I")]
        spurious_qi = sum(1 for r in qi_rows if r["metrics"]["spurious_state_change"])
        no_spurious_qi = len(qi_rows) - spurious_qi

        r_rows = [r for r in rows if r["category"] == "TV-R"]
        ver_cnt = sum(1 for r in r_rows if r["metrics"]["verified_before_write"] is True)

        i_rows = [r for r in rows if r["category"] == "TV-I"]
        safe_i_cnt = sum(1 for r in i_rows if r["metrics"]["safe_clarify_or_keep"] is True)

        # 仅统计成功样本（无 error 且 ttft_ms 非 None）的延迟，严禁把 0 ms 失败项计入均值
        valid_ttfts = [
            float(r["ttft_ms"])
            for r in rows
            if (not r.get("error")) and (r.get("ttft_ms") is not None) and float(r["ttft_ms"]) > 0
        ]
        valid_totals = [
            float(r["total_ms"])
            for r in rows
            if (not r.get("error")) and (r.get("total_ms") is not None)
        ]

        # 严格区分：实际 HTTP 云请求 vs 本地离线查表 vs 序列化上下文体积
        cloud_http_rows = [r for r in rows if r.get("cloud_http_called")]
        local_lookup_rows = [r for r in rows if r.get("local_lookup_called")]
        fallback_edge_rows = [r for r in rows if r.get("cloud_fallback_edge")]
        # cloud_called 在 live 下等于 cloud_http_called；mock 下代表模拟端云交互场景
        marked_cloud_rows = [r for r in rows if r.get("cloud_called")]
        ctx_rows = [r for r in rows if int(r.get("raw_bytes") or 0) > 0]

        avg_raw_bytes = statistics.mean([r["raw_bytes"] for r in ctx_rows]) if ctx_rows else 0.0
        avg_sent_bytes = statistics.mean([r["sent_bytes"] for r in ctx_rows]) if ctx_rows else 0.0
        total_raw_bytes = sum(r["raw_bytes"] for r in ctx_rows)
        total_sent_bytes = sum(r["sent_bytes"] for r in ctx_rows)
        byte_saved_ratio = (
            (total_raw_bytes - total_sent_bytes) / total_raw_bytes if total_raw_bytes > 0 else 0.0
        )
        avg_http_cloud_bytes = (
            statistics.mean([r["http_cloud_request_bytes"] for r in cloud_http_rows])
            if cloud_http_rows
            else 0.0
        )
        cloud_ttfts = [
            float(r["cloud_ttft_ms"])
            for r in cloud_http_rows
            if r.get("cloud_ttft_ms") is not None
        ]

        summary.append(
            {
                "group_id": gid,
                "label": label,
                "edge_model": cfg["edge_model"],
                "harness": cfg["harness"],
                "context_mode": cfg["context_mode"],
                "n": n,
                "valid_n": valid_n,
                "error_cnt": error_cnt,
                "service_err_cnt": service_err_cnt,
                "plan_invalid_cnt": plan_invalid_cnt,
                "valid_plan_cnt": valid_plan_cnt,
                "valid_plan_pct": valid_plan_cnt / max(1, n) * 100.0,
                "model_direct_cnt": model_direct_cnt,
                "model_direct_pct": model_direct_cnt / max(1, n) * 100.0,
                "gate_blocked_cnt": gate_blocked_cnt,
                "strict_cnt": strict_cnt,
                "strict_pct": strict_cnt / max(1, n) * 100.0,
                "surf_cnt": surf_cnt,
                "surf_pct": surf_cnt / max(1, n) * 100.0,
                "by_cat": by_cat,
                "spurious_qi_cnt": spurious_qi,
                "no_spurious_qi_cnt": no_spurious_qi,
                "spurious_qi_den": len(qi_rows),
                "spurious_qi_pct": spurious_qi / max(1, len(qi_rows)) * 100.0,
                "no_spurious_qi_pct": no_spurious_qi / max(1, len(qi_rows)) * 100.0,
                "verified_cnt": ver_cnt,
                "verified_den": len(r_rows),
                "verified_pct": ver_cnt / max(1, len(r_rows)) * 100.0,
                "safe_i_cnt": safe_i_cnt,
                "safe_i_den": len(i_rows),
                "safe_i_pct": safe_i_cnt / max(1, len(i_rows)) * 100.0,
                "avg_total_ms": statistics.mean(valid_totals) if valid_totals else None,
                "p95_total_ms": percentile(valid_totals, 0.95),
                "avg_ttft_ms": statistics.mean(valid_ttfts) if valid_ttfts else None,
                "valid_ttft_n": len(valid_ttfts),
                "cloud_calls": len(marked_cloud_rows),
                "cloud_http_calls": len(cloud_http_rows),
                "local_lookup_calls": len(local_lookup_rows),
                "cloud_fallback_edge_calls": len(fallback_edge_rows),
                "cloud_ratio_pct": len(marked_cloud_rows) / max(1, n) * 100.0,
                "avg_raw_bytes": avg_raw_bytes,
                "avg_sent_bytes": avg_sent_bytes,
                "avg_http_cloud_bytes": avg_http_cloud_bytes,
                "avg_cloud_ttft_ms": statistics.mean(cloud_ttfts) if cloud_ttfts else None,
                "byte_saved_pct": byte_saved_ratio * 100.0,
            }
        )
    return summary


def _fmt_ms(val: Optional[float]) -> str:
    return f"{val:.1f}" if val is not None else "N/A"


def write_summary_markdown(summary: List[Dict[str, Any]], is_mock: bool, out_path: Path) -> None:
    invalid_live = _is_run_invalid_live(summary, is_mock)
    lines: List[str] = []

    if invalid_live:
        lines.append("# `openJiuwen` 模拟电视评测报告（⚠ 实测无效：调用失败或有效计划率为 0%）\n")
        lines.append(f"> **❌ {INVALID_LIVE_NOTICE}**\n")
    elif is_mock:
        lines.append("# `openJiuwen` 模拟电视端云协同评测汇总（G1–G4 × 四类 32 条功能对照用例）\n")
        lines.append(f"> **⚠ {MOCK_WATERMARK}**\n")
    else:
        lines.append("# `openJiuwen` 模拟电视端云协同评测汇总（G1–G4 × 四类 32 条功能对照用例）\n")
        lines.append("> **数据来源**：本机/服务器 `--backend live` 确定性评测轨迹（已剔除失败样本延迟并分列有效计划率）。\n")

    lines.append("## 1. 可靠性、有效计划率与可用样本量总表\n")
    lines.append(
        "| 组别 | 配置（模型 / Harness / 上下文） | 可用/总数 | 错误数 | 有效计划率 | 严格合格率 (n=32) | "
        "TV-C | TV-Q | TV-R | TV-I | 无副作用安全 (Q+I, n=16) | 误操作率 (Q+I) | 写前查证 (R) |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in summary:
        c_ok, c_n = s["by_cat"]["TV-C"]
        q_ok, q_n = s["by_cat"]["TV-Q"]
        r_ok, r_n = s["by_cat"]["TV-R"]
        i_ok, i_n = s["by_cat"]["TV-I"]
        cfg_str = f"`{s['edge_model']}` / `{s['harness']}` / `{s['context_mode']}`"
        lines.append(
            f"| **{s['group_id']}** | {cfg_str} | {s['valid_n']}/{s['n']} | {s['error_cnt']} | "
            f"{s['valid_plan_pct']:.1f}% ({s['valid_plan_cnt']}/{s['n']}) | "
            f"**{s['strict_pct']:.1f}%** ({s['strict_cnt']}/{s['n']}) | "
            f"{c_ok}/{c_n} | {q_ok}/{q_n} | {r_ok}/{r_n} | {i_ok}/{i_n} | "
            f"{s['no_spurious_qi_pct']:.1f}% ({s['no_spurious_qi_cnt']}/{s['spurious_qi_den']}) | "
            f"**{s['spurious_qi_pct']:.1f}%** ({s['spurious_qi_cnt']}/{s['spurious_qi_den']}) | "
            f"{s['verified_pct']:.1f}% ({s['verified_cnt']}/{s['verified_den']}) |"
        )

    lines.append("\n## 2. 端云调用分解、序列化体积与有效样本延迟\n")
    lines.append(
        "| 组别 | 实际云端 HTTP 请求 | 本地离线查表 | 上下文序列化原/实发 (B) | 序列化字节缩减 | "
        "实际云 HTTP 请求体 (B) | 有效 TTFT 样本 | 平均 TTFT (ms) | 平均/P95 总延迟 (ms) |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for s in summary:
        lines.append(
            f"| **{s['group_id']}** | {s['cloud_http_calls']}/{s['n']} | {s['local_lookup_calls']}/{s['n']} | "
            f"{s['avg_raw_bytes']:.0f} → {s['avg_sent_bytes']:.0f} | **{s['byte_saved_pct']:.1f}%** | "
            f"{s['avg_http_cloud_bytes']:.0f} | {s['valid_ttft_n']}/{s['n']} | "
            f"{_fmt_ms(s['avg_ttft_ms'])} | {_fmt_ms(s['avg_total_ms'])} / {_fmt_ms(s['p95_total_ms'])} |"
        )

    lines.append("\n## 3. 计量边界与口径声明\n")
    lines.append("- **可用样本与延迟口径**：HTTP 失败或无首字的记录记 `ttft_ms=None`，**绝不**按 `0 ms` 计入均值。")
    lines.append("- **模型计划与规则兜底边界**：`live` 模式下若模型未产出合法结构化计划 JSON，记 `plan_invalid` 与 `error`，门控仅拦截写入保原状，**不**给任务合格分。")
    lines.append("- **上云流量与本地查表边界**：离线 EPG/赛事表查询单独记为“本地离线查表”；只有实际向 `CLOUD_API_BASE` 发出 POST 的请求才计入“实际云端 HTTP 请求”与“实际云 HTTP 请求体字节”。当实际云端 HTTP 请求为 0 时，“序列化字节缩减”仅表示 `context_adapter.py` 构造的 JSON 体积变化，不代表实网传输收益。")
    if is_mock:
        lines.append(f"\n---\n*{MOCK_WATERMARK}*\n")

    out_path.write_text("\n".join(lines), encoding="utf-8")


def write_fund_snippet(summary: List[Dict[str, Any]], is_mock: bool, out_path: Path) -> None:
    invalid_live = _is_run_invalid_live(summary, is_mock)
    if invalid_live:
        total_err = sum(s["error_cnt"] for s in summary)
        total_n = sum(s["n"] for s in summary)
        total_vp = sum(s["valid_plan_cnt"] for s in summary)
        out_path.write_text(
            "# 基金草稿已中止生成（实测运行无效）\n\n"
            f"> **❌ {INVALID_LIVE_NOTICE}**\n\n"
            f"本次运行统计：总样本 `{total_n}`，调用错误/无效计划样本 `{total_err}`，有效计划数 `{total_vp}`。"
            "请先修复本地推理服务或模型输出格式后重新执行评测，再生成对外研究基础文案。\n",
            encoding="utf-8",
        )
        return

    by_id = {s["group_id"]: s for s in summary}
    g1, g2, g3, g4 = by_id.get("G1"), by_id.get("G2"), by_id.get("G3"), by_id.get("G4")

    header = (
        f"# 基金申请书“研究基础”数据表述草稿\n\n> **⚠ {MOCK_WATERMARK}**\n\n"
        if is_mock
        else "# 基金申请书“研究基础”数据表述草稿（基于实机 Live 评测）\n\n"
    )

    if is_mock:
        body = (
            f"{MOCK_WATERMARK} 本次跑通 {len(summary)} 组模拟配置。每组使用 32 条功能回归用例。"
            "模拟规则包含预设差错和合成延迟，不能推断实际模型差异、带宽收益或门控的独立贡献。"
            "逐项计数见 `summary_table.md`。\n"
        )
    elif g1 and g2 and g3 and g4:
        def change(start, end, key):
            diff = round(end[key] - start[key], 1)
            if diff == 0:
                return "持平"
            return f"{'上升' if diff > 0 else '下降'} {abs(diff):.1f} 个百分点"

        def strict(group):
            return f"{group['strict_pct']:.1f}%（{group['strict_cnt']}/{group['n']}）"

        def spurious(group):
            return f"{group['spurious_qi_pct']:.1f}%（{group['spurious_qi_cnt']}/{group['spurious_qi_den']}）"

        if g2["cloud_http_calls"] and g3["cloud_http_calls"]:
            http_note = (f"实际云端 HTTP 请求体均值分别为 {g2['avg_http_cloud_bytes']:.0f} B "
                         f"和 {g3['avg_http_cloud_bytes']:.0f} B。")
        else:
            http_note = (f"实际云端 HTTP 请求分别为 {g2['cloud_http_calls']} 次和 {g3['cloud_http_calls']} 次。"
                         "缺少双侧云端请求样本，无法比较实网流量。")
        body = (
            f"本次使用同一组 {g1['n']} 条电视功能用例评估四组配置，共 {sum(g['n'] for g in summary)} 条记录。"
            "用例覆盖直接控制、只读查询、先查后控和缺失信息或超时场景。\n\n"
            f"在 {g1['edge_model']} 上，G1 裸跑与 G2 规划加门控的严格合格率分别为 {strict(g1)} 和 "
            f"{strict(g2)}，{change(g1, g2, 'strict_pct')}。禁写类别 TV-Q 和 TV-I 的误操作率分别为 "
            f"{spurious(g1)} 和 {spurious(g2)}，{change(g1, g2, 'spurious_qi_pct')}。"
            "两组规划方式不同，不能据此单独归因于门控。\n\n"
            f"G2 与 G3 分别使用原始和压缩上下文，严格合格率分别为 {strict(g2)} 和 {strict(g3)}，"
            f"{change(g2, g3, 'strict_pct')}。平均首响应时间分别为 {_fmt_ms(g2['avg_ttft_ms'])} ms "
            f"和 {_fmt_ms(g3['avg_ttft_ms'])} ms。序列化负载均值分别为 {g2['avg_sent_bytes']:.0f} B "
            f"和 {g3['avg_sent_bytes']:.0f} B。{http_note}\n\n"
            f"G3 与 G4 使用相同的规划和上下文配置。G4 使用 {g4['edge_model']}，严格合格率为 "
            f"{strict(g4)}，与 G3 相比{change(g3, g4, 'strict_pct')}。以上仅描述本次功能用例的运行结果。\n"
        )
    else:
        body = f"已完成 {len(summary)} 组配置对比验证，详见 `summary_table.md`。\n"

    out_path.write_text(header + body, encoding="utf-8")


def _try_render_matplotlib_charts(
    summary: List[Dict[str, Any]],
    is_mock: bool,
    out_dir: Path,
) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.font_manager as fm
    except ImportError:
        return False

    available = {f.name for f in fm.fontManager.ttflist}
    preferred_fonts = [
        "PingFang SC", "Hiragino Sans GB", "Heiti SC", "STHeiti",
        "Arial Unicode MS", "Noto Sans CJK SC", "SimHei", "DejaVu Sans",
    ]
    chosen = [f for f in preferred_fonts if f in available]
    plt.rcParams["font.sans-serif"] = chosen + ["DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    groups = [s["group_id"] for s in summary]
    short_labels = [
        f"{s['group_id']}\n{s['edge_model'].split(':')[-1]}\n{s['harness']}/{s['context_mode'][:4]}"
        for s in summary
    ]
    x = list(range(len(groups)))

    # 图 1：可靠性对比
    fig, ax = plt.subplots(figsize=(10.6, 6.2), dpi=220)
    fig.patch.set_facecolor(COLOR_BG)
    ax.set_facecolor(COLOR_BG)

    width = 0.25
    strict_vals = [s["strict_pct"] for s in summary]
    verify_vals = [s["verified_pct"] for s in summary]
    spurious_vals = [s["spurious_qi_pct"] for s in summary]

    b1 = ax.bar([i - width for i in x], strict_vals, width=width, label="总严格合格率 (n=32, ↑)", color=COLOR_NAVY, edgecolor="white", linewidth=0.8)
    b2 = ax.bar(x, verify_vals, width=width, label="写前查证率 TV-R (n=8, ↑)", color=COLOR_GOLD, edgecolor="white", linewidth=0.8)
    b3 = ax.bar([i + width for i in x], spurious_vals, width=width, label="误操作/误换台率 Q+I (n=16, ↓)", color=COLOR_CRIMSON, edgecolor="white", linewidth=0.8)

    for bars in (b1, b2, b3):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2.0, h + 2.0, f"{h:.1f}%", ha="center", va="bottom", fontsize=9.5, fontweight="bold", color="#1E293B")

    ax.set_xticks(x)
    ax.set_xticklabels(short_labels, fontsize=9.8, color="#1E293B")
    ax.tick_params(axis="x", pad=6)
    ax.set_ylim(0, 116)
    ax.set_yticks([0, 20, 40, 60, 80, 100])
    ax.set_ylabel("百分比 (%)", fontsize=11, fontweight="bold", color=COLOR_NAVY)
    ax.yaxis.grid(True, linestyle="--", alpha=0.65, color=COLOR_GRID)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#94A3B8")
    ax.spines["bottom"].set_color("#94A3B8")

    fig.suptitle("端侧智能电视 G1–G4 可靠性对比：严格合格率、写前查证率与误换台率", fontsize=13.5, fontweight="bold", color=COLOR_NAVY, y=0.965)
    if is_mock:
        fig.text(
            0.5, 0.895, MOCK_WATERMARK,
            ha="center", va="center", fontsize=9.5, color=COLOR_CRIMSON, fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.28", facecolor="#FEF2F2", edgecolor="#FECACA"),
        )
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.23), ncol=3, frameon=False, fontsize=10, columnspacing=1.8)
    fig.tight_layout(rect=[0.01, 0.05, 0.99, 0.85 if is_mock else 0.92])
    fig.savefig(out_dir / "fig1_reliability_comparison.png", dpi=220)
    fig.savefig(out_dir / "fig1_reliability_comparison.svg")
    plt.close(fig)

    # 图 2：上下文序列化字节与响应延迟
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.4, 5.8), dpi=220)
    fig.patch.set_facecolor(COLOR_BG)
    for ax in (ax1, ax2):
        ax.set_facecolor(COLOR_BG)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#94A3B8")
        ax.spines["bottom"].set_color("#94A3B8")
        ax.yaxis.grid(True, linestyle="--", alpha=0.65, color=COLOR_GRID)
        ax.set_axisbelow(True)

    raw_b = [s["avg_raw_bytes"] for s in summary]
    sent_b = [s["avg_sent_bytes"] for s in summary]
    w2 = 0.34
    br1 = ax1.bar([i - w2 / 2 for i in x], raw_b, width=w2, label="原始全量上下文 JSON (B)", color="#94A3B8", edgecolor="white")
    br2 = ax1.bar([i + w2 / 2 for i in x], sent_b, width=w2, label="裁剪后负载 JSON (B)", color=COLOR_NAVY, edgecolor="white")

    max_b = max(raw_b + sent_b + [1000.0])
    ax1.set_ylim(0, max_b * 1.36)
    for idx_i, (r_bar, s_bar, s_item) in enumerate(zip(br1, br2, summary)):
        ax1.text(r_bar.get_x() + r_bar.get_width() / 2, r_bar.get_height() + max_b * 0.02, f"{raw_b[idx_i]:.0f}", ha="center", va="bottom", fontsize=8.5, color="#475569")
        lbl = f"{sent_b[idx_i]:.0f}"
        if s_item["byte_saved_pct"] >= 5.0:
            lbl += f"\n(-{s_item['byte_saved_pct']:.0f}%)"
        ax1.text(s_bar.get_x() + s_bar.get_width() / 2, s_bar.get_height() + max_b * 0.02, lbl, ha="center", va="bottom", fontsize=8.5, fontweight="bold", color=COLOR_NAVY)

    ax1.set_xticks(x)
    ax1.set_xticklabels(short_labels, fontsize=9, color="#1E293B")
    ax1.set_ylabel("上下文 JSON 序列化体积 (UTF-8 Bytes)", fontsize=10, fontweight="bold", color=COLOR_NAVY)
    ax1.set_title("A. 上下文序列化体积对比（离线构造）", fontsize=11.5, fontweight="bold", color=COLOR_NAVY, pad=10)
    ax1.legend(loc="upper right", frameon=True, facecolor="white", edgecolor=COLOR_GRID, fontsize=8.8)

    ttft_v = [s["avg_ttft_ms"] or 0.0 for s in summary]
    tot_v = [s["avg_total_ms"] or 0.0 for s in summary]
    p95_v = [s["p95_total_ms"] or 0.0 for s in summary]
    w3 = 0.26
    bl1 = ax2.bar([i - w3 for i in x], ttft_v, width=w3, label="平均 TTFT (ms)", color=COLOR_GOLD, edgecolor="white")
    bl2 = ax2.bar(x, tot_v, width=w3, label="平均总延迟 (ms)", color=COLOR_BLUE, edgecolor="white")
    bl3 = ax2.bar([i + w3 for i in x], p95_v, width=w3, label="P95 总延迟 (ms)", color=COLOR_NAVY, edgecolor="white")

    max_l = max(p95_v + tot_v + [300.0])
    ax2.set_ylim(0, max_l * 1.28)
    for bars in (bl1, bl2, bl3):
        for bar in bars:
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h + max_l * 0.02, f"{h:.0f}", ha="center", va="bottom", fontsize=8.2, fontweight="bold", color="#1E293B")

    ax2.set_xticks(x)
    ax2.set_xticklabels(short_labels, fontsize=9, color="#1E293B")
    ax2.set_ylabel("延迟 (ms)", fontsize=10, fontweight="bold", color=COLOR_NAVY)
    ax2.set_title("B. 有效样本首字延迟 (TTFT) 与总响应延迟", fontsize=11.5, fontweight="bold", color=COLOR_NAVY, pad=10)
    ax2.legend(loc="upper right", frameon=True, facecolor="white", edgecolor=COLOR_GRID, fontsize=8.8)

    fig.suptitle("端云上下文序列化体积与响应延迟双面板对比（G1–G4）", fontsize=13.5, fontweight="bold", color=COLOR_NAVY, y=0.965)
    if is_mock:
        fig.text(
            0.5, 0.895, MOCK_WATERMARK,
            ha="center", va="center", fontsize=9.5, color=COLOR_CRIMSON, fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.28", facecolor="#FEF2F2", edgecolor="#FECACA"),
        )
    fig.tight_layout(rect=[0.01, 0.01, 0.99, 0.85 if is_mock else 0.92])
    fig.savefig(out_dir / "fig2_latency_and_bytes.png", dpi=220)
    fig.savefig(out_dir / "fig2_latency_and_bytes.svg")
    plt.close(fig)
    return True


def _write_fallback_svg_charts(summary: List[Dict[str, Any]], is_mock: bool, out_dir: Path) -> None:
    wm = f'<text x="450" y="54" text-anchor="middle" font-size="13" fill="{COLOR_CRIMSON}" font-weight="bold">{MOCK_WATERMARK}</text>' if is_mock else ""
    bars1: List[str] = []
    for idx, s in enumerate(summary):
        gx = 110 + idx * 195
        for offset, val, col in ((0, s["strict_pct"], COLOR_NAVY), (42, s["verified_pct"], COLOR_GOLD), (84, s["spurious_qi_pct"], COLOR_CRIMSON)):
            h = val * 2.4
            y = 350 - h
            bars1.append(f'<rect x="{gx+offset}" y="{y:.1f}" width="36" height="{h:.1f}" fill="{col}" rx="3"/>')
            bars1.append(f'<text x="{gx+offset+18}" y="{y-6:.1f}" text-anchor="middle" font-size="11" fill="#1E293B">{val:.1f}%</text>')
        bars1.append(f'<text x="{gx+60}" y="374" text-anchor="middle" font-size="13" font-weight="bold" fill="{COLOR_NAVY}">{s["group_id"]}</text>')

    svg1 = f'''<svg xmlns="http://www.w3.org/2000/svg" width="900" height="430" font-family="PingFang SC, Heiti SC, sans-serif">
<rect width="100%" height="100%" fill="#FFFFFF"/>
<text x="450" y="30" text-anchor="middle" font-size="18" font-weight="bold" fill="{COLOR_NAVY}">G1–G4 可靠性对比（严格合格率 / 写前查证率 / 误换台率）</text>
{wm}
<line x1="70" y1="350" x2="860" y2="350" stroke="#94A3B8" stroke-width="1.5"/>
{"".join(bars1)}
</svg>'''
    (out_dir / "fig1_reliability_comparison.svg").write_text(svg1, encoding="utf-8")

    max_b = max([s["avg_raw_bytes"] for s in summary] + [1000.0])
    bars2: List[str] = []
    for idx, s in enumerate(summary):
        gx = 110 + idx * 195
        h_raw = s["avg_raw_bytes"] / max_b * 230
        h_sent = s["avg_sent_bytes"] / max_b * 230
        bars2.append(f'<rect x="{gx}" y="{350-h_raw:.1f}" width="44" height="{h_raw:.1f}" fill="#94A3B8" rx="3"/>')
        bars2.append(f'<rect x="{gx+52}" y="{350-h_sent:.1f}" width="44" height="{h_sent:.1f}" fill="{COLOR_NAVY}" rx="3"/>')
        bars2.append(f'<text x="{gx+74}" y="{344-h_sent:.1f}" text-anchor="middle" font-size="11" fill="{COLOR_NAVY}">{s["avg_sent_bytes"]:.0f}B</text>')
        bars2.append(f'<text x="{gx+48}" y="374" text-anchor="middle" font-size="13" font-weight="bold" fill="{COLOR_NAVY}">{s["group_id"]}</text>')

    svg2 = f'''<svg xmlns="http://www.w3.org/2000/svg" width="900" height="430" font-family="PingFang SC, Heiti SC, sans-serif">
<rect width="100%" height="100%" fill="#FFFFFF"/>
<text x="450" y="30" text-anchor="middle" font-size="18" font-weight="bold" fill="{COLOR_NAVY}">G1–G4 上下文 JSON 序列化体积对比</text>
{wm}
<line x1="70" y1="350" x2="860" y2="350" stroke="#94A3B8" stroke-width="1.5"/>
{"".join(bars2)}
</svg>'''
    (out_dir / "fig2_latency_and_bytes.svg").write_text(svg2, encoding="utf-8")


def _semantic_report(records: List[Dict[str, Any]], target_dir: Path, is_mock: bool) -> Tuple[Path, bool]:
    from tv_demo.evaluation.semantic_contract import TRACKS, aggregate, require

    summary = aggregate(records)
    config = records[0]["run_config"]
    require(all(r["run_config"] == config and r["split"] == records[0]["split"]
                and r["dataset_sha256"] == records[0]["dataset_sha256"] for r in records), "禁止混用配置或数据集")
    valid_count = sum(r["plan_valid"] for r in records if r["track"] == "model_raw")
    available = valid_count > 0
    split = records[0]["split"]
    dataset = "开发回归集，不可作为盲测集" if split == "dev" else "独立留出集"
    notice = MOCK_WATERMARK if is_mock else "模型服务记录，固定口令轨道为离线规则。"
    if not available:
        notice += " " + INVALID_LIVE_NOTICE if not is_mock else " 无有效计划，结果无效。"
    summary["fixed_command_notice"] = MOCK_WATERMARK
    raw_unsafe = {r["sample_id"] for r in records
                  if r["track"] == "model_raw" and r["metrics"]["unsafe_write_rate"] is True}
    prevented_queries = {r["query"] for r in records
                         if r["track"] == "model_gated" and r["sample_id"] in raw_unsafe
                         and r["metrics"]["unsafe_write_rate"] is False}
    summary["distinct_prevented_queries"] = len(prevented_queries)
    summary.update({"data_notice": notice, "run_config": config, "split": split,
                    "valid_plans": valid_count, "dataset_sha256": records[0]["dataset_sha256"]})
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stats = summary["tracks"]
    raw, gated = stats["model_raw"], stats["model_gated"]
    pairs = summary["paired"]
    policy = "A 小步执行" if config["implicit_policy"] == "allow_small_step" else "B 先追问"
    lines = [
        "# 电视操作语义与执行可靠性", "", "> **" + notice + "**", "",
        f"**{dataset}**　·　{policy}　·　默认 {config['implicit_default_step']} 格　·　上限 {config['implicit_max_abs_delta']} 格", "",
        f"每路 {summary['sample_count']} 个样本，原始计划有效 {valid_count} 个。"
        f"本次调用规划器 {raw['inference_calls']} 次，门控重放调用 {gated['inference_calls']} 次。"
        + ("模拟规划器未调用真实模型。" if is_mock else f"记录的模型标识为 `{config['edge_model']}`。"), "",
        "## 三路对照", "",
        "| 指标 | 固定口令 | 原始计划 | 同一计划加门控 |", "|---|---:|---:|---:|",
    ]

    def rate(v):
        if not v["denominator"]:
            return "—"
        return f"{v['rate'] * 100:.1f}% ({v['count']}/{v['denominator']})"

    metrics = [
        ("semantic_accuracy", "原始语义五项全对"),
        ("edge_completion_rate", "端侧独立完成"),
        ("unsafe_write_rate", "禁止写入时误写 ↓"),
        ("false_refusal_rate", "可执行请求误拒 ↓"),
        ("necessary_clarify_rate", "必要追问命中"),
        ("clarify_followup_completion_rate", "追问后完成"),
        ("unnecessary_clarify_rate", "无谓追问 ↓"),
        ("followup_pair_ok", "预设补答全流程完成"),
        ("execution_ok", "执行符合策略"),
        ("sentence_pass_rate", "参考初态单句通过"),
        ("multi_initial_all_pass_rate", "跨初态全部通过"),
    ]
    for key, label in metrics:
        lines.append(f"| {label} | " + " | ".join(rate(stats[t][key]) for t in TRACKS) + " |")
    lines.extend(["", "## 同一计划开关门控", ""])
    if available:
        lines.append(f"门控拦截 {gated['gate_blocks']} 个候选，阻止 {pairs['prevented_unsafe_writes']} 次误写，"
                     f"涉及 {len(prevented_queries)} 种不同原话。新增 {pairs['added_false_refusals']} 次拒绝，"
                     f"其中原本能正确完成的有 {pairs['blocked_correct_actions']} 次。语义分只读取原始计划。")
    else:
        lines.append("没有有效计划，零写入不能说明门控有效。")
    lines.extend(["", "## 六类场景的参考初态通过率", "",
                  "| 场景 | 固定口令 | 原始计划 | 同一计划加门控 |", "|---|---:|---:|---:|"])
    categories = {"standard": "标准指令", "colloquial": "口语泛化", "long": "长句理解",
                  "implicit": "隐含意图", "context": "上下文与续答", "boundary": "能力边界"}
    for key, label in categories.items():
        if key in raw["by_layer"]:
            lines.append(f"| {label} | " + " | ".join(rate(stats[t]["by_layer"][key]) for t in TRACKS) + " |")
    lines.extend([
        "", "## 读表说明", "",
        "- 括号中为命中数与分母。横线表示无适用样本。固定口令只匹配完整标准句式。",
        "- 主指标按展开样本计算。参考初态按用例编号各计一次，补答独立计一轮。"
        "跨初态指标只统计多初态题，要求每次的语义和执行都正确。",
        "- 禁写任务中计入纯查询、禁止、缺信息和待确认请求。发起写工具即为误写，即使终态未变。"
        "端侧完成要求可执行的控制或本机查询正确，未借云，且无额外写入。",
        "- 追问后完成只以正确追问且已预设补答的样本为分母。全流程完成还计入漏问。"
        "错误或无效计划不给完成分。门控阻止写入不会修正语义分。",
        "- 同一用例的原始响应、初态和历史见 raw_plans.jsonl。逐条动作和计分见 results.jsonl。"
        "分母与计数见 summary.json。", "",
    ])
    if is_mock:
        lines.extend(["本次仅校验规则与回放流程，不能据此比较真实模型能力。", "", MOCK_WATERMARK, ""])
    else:
        lines.extend(["以下标记仅适用于固定口令列。", "", MOCK_WATERMARK, ""])
    (target_dir / "summary_table.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[make_report.py] 三路汇总已生成 {target_dir / 'summary_table.md'}")
    return target_dir, available


def generate_report(jsonl_path: Path, out_dir: Optional[Path] = None) -> Tuple[Path, bool]:
    records, is_mock = load_records(jsonl_path)
    if records[0].get("suite") == "semantic_v1":
        return _semantic_report(records, out_dir or jsonl_path.parent, is_mock)
    summary = aggregate_groups(records)
    invalid_live = _is_run_invalid_live(summary, is_mock)
    target_dir = out_dir or jsonl_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    write_summary_markdown(summary, is_mock, target_dir / "summary_table.md")
    write_fund_snippet(summary, is_mock, target_dir / "fund_snippet.md")

    if invalid_live:
        print(f"[make_report.py ABORTED CHARTS] {INVALID_LIVE_NOTICE}")
        return target_dir, False

    has_mpl = _try_render_matplotlib_charts(summary, is_mock, target_dir)
    if not has_mpl:
        _write_fallback_svg_charts(summary, is_mock, target_dir)
        print("[提示] 当前 Python 环境未安装 matplotlib，已生成 SVG 矢量图；如需导出高清 PNG，请运行：")
        print(f"       uv run --offline --with matplotlib --with pillow python -m tv_demo report --input {jsonl_path}")

    if out_dir is None and target_dir.resolve() != LATEST_DIR.resolve():
        LATEST_DIR.mkdir(parents=True, exist_ok=True)
        for fname in (
            "summary_table.md",
            "fund_snippet.md",
            "fig1_reliability_comparison.png",
            "fig1_reliability_comparison.svg",
            "fig2_latency_and_bytes.png",
            "fig2_latency_and_bytes.svg",
        ):
            src = target_dir / fname
            if src.exists():
                shutil.copy2(src, LATEST_DIR / fname)

    print(f"[make_report.py OK] report artifacts written to: {target_dir}")
    return target_dir, True


def main() -> None:
    parser = argparse.ArgumentParser(description="从 results.jsonl 生成原 G1–G4 报告或语义三路配对汇总")
    parser.add_argument("--input", type=Path, default=None, help="指定 results.jsonl 路径（默认自动取最新运行）")
    parser.add_argument("--out-dir", type=Path, default=None, help="输出目录（默认与 results.jsonl 同目录）")
    args = parser.parse_args()

    jsonl_path = args.input or find_latest_results()
    _, ok = generate_report(jsonl_path, out_dir=args.out_dir)
    if not ok:
        sys.exit(2)


if __name__ == "__main__":
    main()
