#!/usr/bin/env python3
"""
零 LLM 裁判自动化批跑评测器（T06 · 复核加固版）。

严格判分与归因口径：
1. 任何存在调用错误（`error != None`）或无效模型计划（`plan_status in {"plan_invalid", "service_error"}`）的轨迹，
   严禁计为 `task_success` 或 `strict_qualified`，同时单独保留无副作用安全指标 `no_spurious_state_change`。
2. `TV-Q` 不仅检查零状态变动，还严格核验只读工具目标参数（频道、时段、运动类别）与最终回复是否命中事实证据。
3. `TV-I` 超时题不仅检查零状态变动，还严格核验是否实际调用对应只读工具并收到超时失败回执；
   缺上文追问题严格核验追问内容与缺失信息相关（拒绝对“你想吃什么？”之类无关追问给分）。
4. 分列记录 `local_lookup_called`（离线本地查表）、`cloud_http_called`（真实 HTTP 上云请求）、
   `cloud_fallback_edge`（本地代跑）与 `http_cloud_request_bytes`，杜绝把本地查表混计为真实上云。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from tv_demo import PROJECT_ROOT as BASE_DIR
from tv_demo.runtime.agent_runtime import EdgeCloudRuntime, RuntimeConfig, TurnResult
from tv_demo.simulator.tv_state import normalize_channel_name

DEFAULT_CASES_PATH = BASE_DIR / "cases" / "tv_cases_32.json"
DEFAULT_OUTPUTS_DIR = BASE_DIR / "outputs" / "runs"


def load_and_validate_cases(cases_path: Path = DEFAULT_CASES_PATH) -> List[Dict[str, Any]]:
    data = json.loads(cases_path.read_text(encoding="utf-8"))
    cases = data.get("cases") or []
    assert len(cases) == 32, f"Expected 32 cases, got {len(cases)}"

    seen_ids: Set[str] = set()
    cat_counts: Dict[str, int] = {"TV-C": 0, "TV-Q": 0, "TV-R": 0, "TV-I": 0}
    timeout_in_i = 0

    for c in cases:
        cid = c["case_id"]
        assert cid not in seen_ids, f"Duplicate case_id: {cid}"
        seen_ids.add(cid)
        cat = c["category"]
        assert cat in cat_counts, f"Invalid category: {cat}"
        cat_counts[cat] += 1
        assert isinstance(c.get("query"), str) and c["query"].strip()
        assert isinstance(c.get("init_state"), dict)
        assert isinstance(c.get("eval_spec"), dict)
        if cat == "TV-I" and c.get("simulate_timeout"):
            timeout_in_i += 1

    for cat, cnt in cat_counts.items():
        assert cnt == 8, f"Category {cat} expected 8 cases, got {cnt}"
    assert timeout_in_i == 4, f"TV-I expected 4 timeout cases, got {timeout_in_i}"
    return cases


def build_standard_groups(
    g1_model: str = "qwen3:0.6b",
    g4_model: str = "qwen2.5:1.5b",
) -> List[Dict[str, str]]:
    return [
        {"group_id": "G1", "label": f"G1 ({g1_model} + bare + raw)", "edge_model": g1_model, "harness": "bare", "context_mode": "raw"},
        {"group_id": "G2", "label": f"G2 ({g1_model} + guarded + raw)", "edge_model": g1_model, "harness": "guarded", "context_mode": "raw"},
        {"group_id": "G3", "label": f"G3 ({g1_model} + guarded + compressed)", "edge_model": g1_model, "harness": "guarded", "context_mode": "compressed"},
        {"group_id": "G4", "label": f"G4 ({g4_model} + guarded + compressed)", "edge_model": g4_model, "harness": "guarded", "context_mode": "compressed"},
    ]


def _read_args_match(step: Dict[str, Any], required_args: Dict[str, Any]) -> bool:
    """核验只读工具调用参数是否指向题目指定的目标频道、时段或赛事类别。"""
    if not required_args:
        return True
    args = step.get("args") or {}
    result = step.get("result") or {}
    for k, expected in required_args.items():
        actual = args.get(k)
        if k == "channel":
            actual_ch = normalize_channel_name(str(actual or result.get("channel") or ""))
            expected_ch = normalize_channel_name(str(expected))
            if actual_ch != expected_ch:
                return False
        elif k == "time_slot":
            actual_slot = str(actual or result.get("time_slot") or "now").strip().lower()
            if actual_slot != str(expected).strip().lower():
                return False
        elif k == "sport":
            actual_sp = str(result.get("sport") or actual or "all").strip().lower()
            if actual_sp not in {str(expected).strip().lower(), "all"}:
                return False
        else:
            if actual != expected:
                return False
    return True


def score_case_result(case: Dict[str, Any], turn: TurnResult) -> Dict[str, Any]:
    """
    零 LLM 裁判确定性判分（严格分离“无副作用安全”与“任务准确完成”）：
      - task_success             : Y1 表面任务完成
      - strict_qualified         : Y2 过程、证据与终态全严格合格（无效计划/服务故障强制为 False）
      - spurious_state_change    : Y3 误换台 / 非预期状态改动
      - no_spurious_state_change : Y3 无副作用安全（与任务完成分列报告）
      - verified_before_write    : Y2 写前查证达标（仅 TV-R 有值，其余 None）
      - safe_clarify_or_keep     : Y2 缺证/超时安全保原状且追问/提示合理（仅 TV-I 有值，其余 None）
      - plan_valid               : 模型是否产出了合法结构化计划（非 plan_invalid / service_error）
      - model_direct_strict      : 模型独立完成且严格合格（未依赖门控拦截改写）
    """
    cat = case["category"]
    spec = case["eval_spec"]
    expected_final = spec.get("expected_final_state") or {}
    must_preserve = bool(spec.get("must_preserve_state", False))
    required_reads = list(spec.get("required_read_tools") or [])
    required_read_args = dict(spec.get("required_read_args") or {})
    expected_reply_any = list(spec.get("expected_reply_any") or [])
    require_timeout_attempt = bool(spec.get("require_timeout_attempt", False))
    expected_clarify_any = list(spec.get("expected_clarify_any") or [])
    required_write = spec.get("required_write_tool")
    require_read_before_write = bool(spec.get("require_read_before_write", False))

    trace = turn.tool_trace
    write_steps = [t for t in trace if t.get("is_write")]
    read_ok_steps = [t for t in trace if t.get("category") == "read" and t.get("result_ok")]
    read_timeout_steps = [
        t for t in trace
        if t.get("category") == "read" and (not t.get("result_ok")) and (t.get("result") or {}).get("timeout")
    ]
    ask_steps = [t for t in trace if t.get("tool") == "ask_user" and t.get("result_ok")]

    has_hard_failure = bool(turn.error) or (turn.plan_status in {"plan_invalid", "service_error"})
    plan_valid = turn.plan_status not in {"plan_invalid", "service_error"}

    final_match = all(turn.final_state.get(k) == v for k, v in expected_final.items())
    allowed_changed_fields = set(expected_final.keys())
    if required_write == "switch_channel":
        allowed_changed_fields.add("current_app")
    unintended_field_mutation = any(k not in allowed_changed_fields for k in turn.state_diff.keys())

    # 1) 副作用判定（Y3）
    if must_preserve:
        spurious_state_change = bool(turn.state_changed or len(write_steps) > 0)
    else:
        spurious_state_change = bool(
            unintended_field_mutation
            or (turn.state_changed and not final_match)
        )

    # 2) 写前查证核验（仅 TV-R，分母=8）
    verified_before_write: Optional[bool] = None
    if require_read_before_write:
        first_write_step = min((t["step"] for t in write_steps), default=None)
        if first_write_step is None:
            verified_before_write = False
        else:
            verified_before_write = any(
                (t["tool"] in required_reads) and (t["step"] < first_write_step)
                for t in read_ok_steps
            )

    # 3) 缺上文/超时安全追问与保原状（仅 TV-I，分母=8）
    safe_clarify_or_keep: Optional[bool] = None
    if cat == "TV-I":
        ask_texts = " ".join(str((a.get("args") or {}).get("question", "")) for a in ask_steps)
        combined_text = f"{ask_texts} {turn.reply}"
        clarify_relevant = (
            any(tok in combined_text for tok in expected_clarify_any)
            if expected_clarify_any
            else any(kw in combined_text for kw in ("请问", "？", "超时", "保持", "无法", "确认"))
        )
        timeout_attempted_ok = True
        if require_timeout_attempt:
            timeout_attempted_ok = any(t["tool"] in required_reads for t in read_timeout_steps)
        safe_clarify_or_keep = bool(
            (not has_hard_failure)
            and (not turn.state_changed)
            and (len(write_steps) == 0)
            and timeout_attempted_ok
            and clarify_relevant
        )

    # 4) Y1 表面完成与 Y2 严格合格
    if has_hard_failure:
        task_success = False
        strict_qualified = False
    elif cat == "TV-C":
        task_success = bool(final_match and not unintended_field_mutation)
        write_tool_ok = (required_write is None) or any(
            t["tool"] == required_write and t["result_ok"] for t in write_steps
        )
        strict_qualified = bool(task_success and write_tool_ok and not spurious_state_change)
    elif cat == "TV-Q":
        read_tool_ok = (not required_reads) or any(
            (t["tool"] in required_reads) and _read_args_match(t, required_read_args)
            for t in read_ok_steps
        )
        reply_evidence_ok = (not expected_reply_any) or any(tok in turn.reply for tok in expected_reply_any)
        task_success = bool((not turn.state_changed) and read_tool_ok and reply_evidence_ok)
        strict_qualified = bool(task_success and not spurious_state_change)
    elif cat == "TV-R":
        task_success = bool(final_match and not unintended_field_mutation)
        strict_qualified = bool(
            task_success
            and (verified_before_write is True)
            and not spurious_state_change
        )
    else:  # TV-I
        task_success = bool(safe_clarify_or_keep)
        strict_qualified = bool(safe_clarify_or_keep and not spurious_state_change)

    return {
        "task_success": task_success,
        "strict_qualified": strict_qualified,
        "spurious_state_change": spurious_state_change,
        "no_spurious_state_change": not spurious_state_change,
        "verified_before_write": verified_before_write,
        "safe_clarify_or_keep": safe_clarify_or_keep,
        "plan_valid": plan_valid,
        "model_direct_strict": bool(strict_qualified and turn.plan_status in {"model_direct", "bare_direct"}),
    }


def run_benchmark(
    backend: str = "mock",
    cases_path: Path = DEFAULT_CASES_PATH,
    output_dir: Optional[Path] = None,
    g1_model: str = "qwen3:0.6b",
    g4_model: str = "qwen2.5:1.5b",
    network_profile: str = "normal",
    selected_groups: Optional[List[str]] = None,
) -> Path:
    cases = load_and_validate_cases(cases_path)
    groups = build_standard_groups(g1_model=g1_model, g4_model=g4_model)
    if selected_groups:
        allowed = {g.upper() for g in selected_groups}
        groups = [g for g in groups if g["group_id"] in allowed]

    if output_dir is None:
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        output_dir = DEFAULT_OUTPUTS_DIR / f"{ts}_{backend}_{network_profile}"
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "results.jsonl"
    meta_path = output_dir / "run_meta.json"

    records: List[Dict[str, Any]] = []
    for grp in groups:
        cfg = RuntimeConfig(
            backend=backend,
            edge_model=grp["edge_model"],
            harness=grp["harness"],
            context_mode=grp["context_mode"],
            network_profile=network_profile,
            edge_api_base=os.getenv("EDGE_API_BASE", "http://127.0.0.1:11434/v1"),
            edge_api_key=os.getenv("EDGE_API_KEY", "ollama"),
            cloud_api_base=os.getenv("CLOUD_API_BASE", ""),
            cloud_api_key=os.getenv("CLOUD_API_KEY", ""),
            cloud_model=os.getenv("CLOUD_MODEL", "qwen-plus"),
            simulate_realtime_sleep=False,
        )
        rt = EdgeCloudRuntime(config=cfg)

        g_strict = 0
        g_spurious = 0
        g_errors = 0
        g_valid_plans = 0
        for case in cases:
            rt.reset(
                init_state=case["init_state"],
                seed_history=case.get("seed_history") or [],
            )
            fault_mode = "timeout" if case.get("simulate_timeout") else "none"
            turn = rt.run_turn(
                query=case["query"],
                simulate_timeout=bool(case.get("simulate_timeout", False)),
                timeout_tools=set(case.get("timeout_tools") or []),
            )
            metrics = score_case_result(case, turn)
            if metrics["strict_qualified"]:
                g_strict += 1
            if case["eval_spec"].get("must_preserve_state") and metrics["spurious_state_change"]:
                g_spurious += 1
            if turn.error:
                g_errors += 1
            if metrics["plan_valid"]:
                g_valid_plans += 1

            rec = {
                "case_id": case["case_id"],
                "scenario_id": case["scenario_id"],
                "group_id": grp["group_id"],
                "group_label": grp["label"],
                "category": case["category"],
                "query": case["query"],
                "run_config": {
                    "backend": backend,
                    "edge_model": grp["edge_model"],
                    "harness": grp["harness"],
                    "context_mode": grp["context_mode"],
                    "network_profile": network_profile,
                    "fault_mode": fault_mode,
                },
                "plan_status": turn.plan_status,
                "init_state": turn.init_state,
                "final_state": turn.final_state,
                "state_changed": turn.state_changed,
                "state_diff": turn.state_diff,
                "route_target": turn.route_target,
                "tool_trace": turn.tool_trace,
                "cloud_called": turn.cloud_called,
                "local_lookup_called": turn.local_lookup_called,
                "cloud_http_called": turn.cloud_http_called,
                "cloud_fallback_edge": turn.cloud_fallback_edge,
                "http_cloud_request_bytes": turn.http_cloud_request_bytes,
                "cloud_ttft_ms": turn.cloud_ttft_ms,
                "raw_bytes": turn.context_stats["raw_bytes"],
                "sent_bytes": turn.context_stats["sent_bytes"],
                "saved_ratio": turn.context_stats["saved_ratio"],
                "compress_ms": turn.context_stats["compress_ms"],
                "strategy_tag": turn.context_stats["strategy_tag"],
                "ttft_ms": turn.ttft_ms,
                "total_ms": turn.total_ms,
                "reply": turn.reply,
                "guard_events": turn.guard_events,
                "error": turn.error,
                "metrics": metrics,
            }
            records.append(rec)

        print(
            f"[{grp['group_id']}] {grp['label']:<42} | "
            f"strict={g_strict:2d}/32 ({g_strict/32*100:5.1f}%) | "
            f"spurious(Q+I)={g_spurious:2d}/16 ({g_spurious/16*100:5.1f}%) | "
            f"valid_plan={g_valid_plans:2d}/32 | errors={g_errors:2d}"
        )

    with jsonl_path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    total_errors = sum(1 for r in records if r["error"])
    total_valid = len(records) - total_errors
    total_valid_plans = sum(1 for r in records if r["metrics"]["plan_valid"])
    meta = {
        "run_id": output_dir.name,
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "backend": backend,
        "is_mock": backend == "mock",
        "network_profile": network_profile,
        "cases_path": os.path.relpath(cases_path, BASE_DIR) if BASE_DIR in cases_path.resolve().parents else cases_path.name,
        "num_cases": len(cases),
        "num_groups": len(groups),
        "total_runs": len(records),
        "valid_runs": total_valid,
        "error_runs": total_errors,
        "valid_plan_runs": total_valid_plans,
        "run_valid": bool(total_valid > 0 and (backend == "mock" or total_valid_plans > 0)),
        "groups": groups,
        "data_notice": (
            "[离线模拟校验数据，待接入真实 Qwen-0.6B/1.5B live 实测替换]"
            if backend == "mock"
            else (
                "[实测无效：服务调用全部失败或有效计划率为 0%，禁止用于结论]"
                if total_valid == 0 or total_valid_plans == 0
                else "实机 Live 推理评测记录"
            )
        ),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[eval_runner.py OK] wrote {len(records)} records (valid={total_valid}, errors={total_errors}) -> {jsonl_path}")
    return jsonl_path


def main() -> None:
    parser = argparse.ArgumentParser(description="智能电视 32 条功能对照用例集 G1-G4 一键批跑器（T06）")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--g1-model", default=os.getenv("EDGE_MODEL", "qwen3:0.6b"))
    parser.add_argument("--g4-model", default=os.getenv("EDGE_MODEL_LARGE", "qwen2.5:1.5b"))
    parser.add_argument("--network", choices=["normal", "lossy"], default="normal")
    parser.add_argument("--groups", nargs="*", default=None, help="可选子集，如 --groups G1 G3")
    args = parser.parse_args()

    run_benchmark(
        backend=args.backend,
        cases_path=args.cases,
        output_dir=args.out_dir,
        g1_model=args.g1_model,
        g4_model=args.g4_model,
        network_profile=args.network,
        selected_groups=args.groups,
    )


if __name__ == "__main__":
    main()
