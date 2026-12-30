#!/usr/bin/env python3
"""本机电视语义三路对照。采集一次，两个模型轨道都从磁盘重放，不执行真实设备写入。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import urllib.error
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from tv_demo.runtime import agent_runtime as ar
from tv_demo.evaluation.semantic_contract import (
    BASE,
    DEV_CASES,
    FIELDS,
    SCHEMA,
    TRACKS,
    aggregate,
    load_cases,
    require,
    samples,
    score,
)
from tv_demo.simulator.tools import AuditedToolExecutor
from tv_demo.runtime.tv_policy import BRIGHTNESS, CHANNEL, POWER, VOLUME, WIFI, inspect_request, number
from tv_demo.simulator.tv_state import MockTVState

MOCK_WATERMARK = "[离线模拟校验数据，待接入真实 Qwen-0.6B/1.5B live 实测替换]"
OBJECTS = {tool: key for key, (tool, _) in FIELDS.items()}
RUNS = BASE / "outputs" / "semantic_runs"


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(obj):
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def settings(cfg):
    return {
        k: getattr(cfg, k)
        for k in (
            "backend",
            "edge_model",
            "implicit_policy",
            "implicit_default_step",
            "implicit_max_abs_delta",
        )
    }


def _semantics(tool, args, *, op=None, obj=None, implicit=False, time="now"):
    """将规划器自身的槽位标准化，绝不读取标准答案。"""
    value = next(iter(args.values()), None)
    direction = "none"
    if "delta" in args:
        direction = "up" if args["delta"] > 0 else "down"
        value = None if implicit else abs(args["delta"])
    if not op:
        op = {POWER: "power", WIFI: "wifi", CHANNEL: "switch"}.get(
            tool, "adjust" if "delta" in args else "set"
        )
    return dict(
        operation=op,
        object=obj or OBJECTS.get(tool, "unspecified"),
        direction=direction,
        value=value,
        time=time,
    )


def fixed_command(query):
    """封闭语法，整句匹配。无长句搜索、对话推断、抱怨分类或候选门控。"""
    text = re.sub(r"\s+", "", query.strip().rstrip("。"))
    tool, args = None, {}
    level = re.fullmatch(r"(?:把)?(?:电视音量|屏幕亮度|音量|亮度)调到([0-9]{1,3})", text)
    step = re.fullmatch(
        r"(?:把)?(?:电视音量|屏幕亮度|音量|亮度)调([高低])([0-9]{1,2}|[一二两三四五六七八九十])格", text
    )
    channel = re.fullmatch(r"切到(CCTV-\d+\+?)", text, re.I)
    wifi = re.fullmatch(r"(打开|关闭)电视Wi-Fi", text, re.I)
    power = re.fullmatch(r"(?:让)?电视(开机|关机|待机)", text)
    if level or step:
        tool = VOLUME if "音量" in text else BRIGHTNESS
        args = (
            {"level": int(level[1])}
            if level
            else {"delta": number(step[2]) * (1 if step[1] == "高" else -1)}
        )
    elif channel:
        tool, args = CHANNEL, {"channel": channel[1].upper()}
    elif wifi:
        tool, args = WIFI, {"enabled": wifi[1] == "打开"}
    elif power:
        tool, args = POWER, {"action": {"开机": "on", "关机": "off", "待机": "standby"}[power[1]]}
    if not tool:
        return None
    plan = ar.action_plan("local_control", tool, args, "固定口令整句命中")
    return {**plan, "semantic": _semantics(tool, args)}


def mock_response(q, state, history, config):
    plan = ar.analyze_guarded_plan_deterministic(q, state, history, config=config)
    scope = inspect_request(q, history)
    intent = plan["intent_type"]
    # 模拟规划器若提议现在操作电视，必须如实保留该理解，不能事后从门控修正时态和设备。
    if intent == "local_control":
        sem = _semantics(
            plan["planned_tool"],
            plan["planned_args"],
            implicit=scope.kind in {"implicit", "confirmed", "direction"},
        )
    elif intent == "query_only":
        sem = _semantics(scope.tool, scope.args, op="query")
    elif intent == "preserve_state":
        if scope.kind == "external":
            sem = _semantics(scope.tool, scope.args, obj="other.light", implicit=True)
        else:
            when = "past" if re.search("刚才|过去|之前", q) else "now"
            sem = _semantics(scope.tool, scope.args, op="prohibit" if scope.args else "keep", time=when)
    elif intent == "clarify":
        sem = _semantics(
            scope.tool,
            scope.args,
            op="describe" if scope.tool in (POWER, WIFI) else "adjust",
            implicit=scope.kind == "implicit" or scope.reason == "未明确是这台电视",
        )
    else:
        sem = None
    return {"content": canonical({**plan, "semantic": sem}), "tool_calls": []}


def semantic_plan_schema():
    # 五个字段保持独立，语义值由模型自己生成，不从动作或评测标签补全。
    semantic = SCHEMA["$defs"]["semantic"]
    time = {"anyOf": [{"enum": ["now", "past"]}, {"type": "string", "pattern": "^after:[0-9]+m$"}]}
    schema = {**semantic, "properties": {**semantic["properties"], "time": time}}
    return {"name": "tv_semantic_plan", "strict": True, "schema": ar.plan_output_schema(schema)}


def semantic_prompt(cfg):
    return (
        "你是本机电视规划器。只输出一个 JSON 对象。先写 semantic 记录用户原意，再决定动作，"
        "依次写 intent_type、missing_info、verify_tools、planned_tool、planned_args、reason。"
        "原意与授权分开，不能执行也须如实记录原意。\n"
        "semantic 按以下顺序填写五项。\n"
        "operation 选 set 绝对设值、adjust 相对调节或有方向的抱怨、switch 换台、power 电源、wifi 网络开关、"
        "query 查询、prohibit 禁止、keep 保持、describe 描述。\n"
        "object 选 tv.volume、tv.brightness、tv.channel、tv.power、tv.wifi、other.light 或 unspecified。\n"
        "direction 仅当 operation 为 adjust 时填 up 或 down。set、switch、power、wifi、query、prohibit、"
        "keep、describe 一律填 none。绝对设值不要根据当前状态推算升降。\n"
        "value 绝对设值填整数（如 60），相对调节填正幅度整数（如 2），数字不用字符串。"
        "隐含未提幅度或查询填 null。频道填频道名，网络开关填布尔值，电源填 on/off/standby。\n"
        "time 当下填 now，过去填 past，延时填 after:<分钟数>m，半小时对应 after:30m。\n"
        "本轮只允许四种意图和七个本机工具，verify_tools 始终为 []。"
        + ar.control_prompt(cfg, intent_enum="(local_control/query_only/clarify/preserve_state)")
    )


def infer_once(input_data, cfg):
    """正式入口仅发一次请求，无 400/422 降级重试，无查证后再问和云端代跑。"""
    q, state, history = (input_data[k] for k in ("query", "init_state", "seed_history"))
    if cfg.backend == "mock":
        return mock_response(q, state, history, cfg)
    prompt = semantic_prompt(cfg)
    messages = [
        {"role": "system", "content": prompt},
        *history[-4:],
        {"role": "user", "content": f"当前电视状态 {canonical(state)}\n用户指令 {q}"},
    ]
    return ar.call_openai_chat_stream(
        api_base=cfg.edge_api_base,
        api_key=cfg.edge_api_key,
        model=cfg.edge_model,
        messages=messages,
        timeout_s=cfg.timeout_s,
        allow_schema_retry=False,
        response_format={"type": "json_schema", "json_schema": semantic_plan_schema()},
    )


def input_for(sample, previous):
    history = sample.get("seed_history", [])
    if sample.get("parent_id"):
        parent = previous[sample["parent_id"]]
        raw = parent["raw_plan"]
        question = ""
        if ar.is_plan_envelope(raw) and raw["intent_type"] == "clarify":
            question = raw["planned_args"].get("question", "")
        history = [
            *parent["input"]["seed_history"],
            {"role": "user", "content": parent["input"]["query"]},
            {"role": "assistant", "content": str(question or "未提出追问")},
        ]
    return {"query": sample["query"], "init_state": sample["init_state"], "seed_history": history}


def sample_response(input_data, cfg):
    try:
        response = infer_once(input_data, cfg)
    except (
        OSError,
        urllib.error.URLError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
    ) as exc:
        # 仅记录错误类别与 HTTP 状态，不把密钥、请求头或服务地址写到报告。
        return None, None, f"{type(exc).__name__} {getattr(exc, 'code', '')}".strip()
    if not isinstance(response, dict):
        return None, None, "INVALID_SERVICE_RESPONSE"
    raw = {
        k: response[k]
        for k in ("content", "tool_calls", "ttft_ms", "total_ms", "request_bytes")
        if k in response
    }
    content = raw.get("content")
    plan = ar._extract_json_object(content) if isinstance(content, str) else None
    return raw, plan, None if ar.is_plan_envelope(plan) else "INVALID_MODEL_PLAN"


def collect(dataset, expanded, cfg, path):
    seen = {}
    with path.open("x", encoding="utf-8") as handle:
        for sample in expanded:
            key = sample["sample_id"]
            request = input_for(sample, seen)
            response, plan, error = sample_response(request, cfg)
            row = dict(
                sample_id=key,
                case_id=sample["case_id"],
                input=request,
                raw_response=response,
                raw_plan=plan,
                error=error,
                run_config=settings(cfg),
                dataset_sha256=dataset,
                inference_calls=1,
            )
            row["plan_id"] = fingerprint(row)
            handle.write(canonical(row) + "\n")
            handle.flush()
            seen[key] = row


def load_plans(path, dataset, expanded, cfg):
    """拒绝缺行、重复、计划变动、跨数据集和初态/对话漂移。重放入口不接触推理接口。"""
    seen = {}
    with path.open(encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            key = row["sample_id"]
            require(key not in seen, f"计划重复 {key}")
            digest = row.pop("plan_id")
            require(digest == fingerprint(row), f"计划校验失败 {key}")
            require(
                row["dataset_sha256"] == dataset and row["run_config"] == settings(cfg),
                "计划配置或数据集不匹配",
            )
            require(row["inference_calls"] == 1, "采集次数异常")
            raw = row["raw_response"]
            content = raw.get("content") if raw else None
            parsed = ar._extract_json_object(content) if isinstance(content, str) else None
            require(canonical(parsed) == canonical(row["raw_plan"]), f"响应与计划不一致 {key}")
            seen[key] = {**row, "plan_id": digest}
    require(set(seen) == {s["sample_id"] for s in expanded}, "缓存样本与用例不一致")
    for sample in expanded:
        key = sample["sample_id"]
        require(seen[key]["input"] == input_for(sample, seen), f"初态、输入或历史不匹配 {key}")
    return seen


def execute(sample, row, cfg, track, parent, replay_only):
    fixed = track == "fixed_command"
    gated = track == "model_gated"
    config = replace(cfg, gate_enabled=gated, backend="mock" if fixed else cfg.backend)
    inputs = row["input"]
    plan = fixed_command(inputs["query"]) if fixed else row["raw_plan"]
    tv = MockTVState.from_snapshot(inputs["init_state"])
    executor = AuditedToolExecutor(tv)
    if fixed and plan is None:
        result = ar.PlanExecution("no_match", "没有匹配的固定口令。", "未命中")
    elif not fixed and row["error"]:
        code = "plan_invalid" if row["raw_response"] is not None else "service_error"
        result = ar.PlanExecution(code, "无可用计划。", "无规则代跑", row["error"])
    else:
        result = ar.execute_single_plan(plan, inputs["query"], executor, config, inputs["seed_history"])
    cloud = isinstance(plan, dict) and (
        plan.get("intent_type") == "cloud_analyze" or plan.get("planned_tool") == "escalate_cloud"
    )
    trace = [{k: v for k, v in s.items() if k not in ("t_ms", "duration_ms")} for s in executor.trace]
    record = {
        "suite": "semantic_v1",
        "track": track,
        "case_id": sample["case_id"],
        "sample_id": sample["sample_id"],
        "initial_index": sample["initial_index"],
        "layer": sample["layer"],
        "policy": sample["policy"],
        "target_semantic": sample["semantic"],
        "run_config": settings(cfg),
        "gate_enabled": gated,
        "dataset_sha256": row["dataset_sha256"],
        "plan_id": fingerprint(plan) if fixed else row["plan_id"],
        "plan": plan,
        "plan_valid": bool(plan) if fixed else not row["error"],
        "inference_calls": int(not replay_only and track == "model_raw"),
        "plan_status": result.status,
        "gate_event": result.event,
        "error": result.error,
        "tool_trace": trace,
        "final_state": tv.snapshot(),
        "state_diff": tv.diff_from(inputs["init_state"]),
        "reply": result.reply,
        "route_target": "CLOUD" if cloud else "EDGE",
        "cloud_called": False,
        "cloud_http_called": False,
        **inputs,
    }
    record["metrics"] = score(sample, record, config, parent)
    return record


def run_experiment(cfg, cases_path=DEV_CASES, out_dir=None, replay=None):
    cfg = replace(cfg, harness="guarded", context_mode="raw", gate_enabled=False)
    require(cfg.backend in ("mock", "live"), "未知评测后端")
    data = load_cases(cases_path)
    dataset = fingerprint(data)
    expanded = list(samples(data, cfg))
    output = (
        Path(out_dir)
        if out_dir
        else RUNS / (datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + cfg.backend)
    )
    raw_file = output / "raw_plans.jsonl"
    results = output / "results.jsonl"
    output.mkdir(parents=True, exist_ok=True)
    require(
        not any((output / p).exists() for p in ("results.jsonl", "raw_plans.jsonl", "run_meta.json")),
        "输出目录已有实验，请指定新目录",
    )
    # 先落盘，再读取；两个执行轨道均禁止通过运行时触发二次推理。
    if replay is None:
        collect(dataset, expanded, cfg, raw_file)
    else:
        original = load_plans(Path(replay), dataset, expanded, cfg)
        with raw_file.open("x", encoding="utf-8") as file:
            for item in original.values():
                file.write(canonical(item) + "\n")
    rows = load_plans(raw_file, dataset, expanded, cfg)
    records = []
    with results.open("x", encoding="utf-8") as handle:
        for track in TRACKS:
            prior = {}
            for sample in expanded:
                key = sample["sample_id"]
                record = execute(
                    sample, rows[key], cfg, track, prior.get(sample.get("parent_id")), replay is not None
                )
                record["split"] = data["split"]
                handle.write(canonical(record) + "\n")
                prior[key] = record["metrics"]
                records.append(record)
    summary = aggregate(records)
    good = sum(not row["error"] for row in rows.values())
    total = len(rows)
    meta = {
        "suite": "semantic_v1",
        "split": data["split"],
        "run_config": settings(cfg),
        "dataset_sha256": dataset,
        "cases_file": Path(cases_path).name,
        "distinct_cases": len(data["cases"]),
        "sample_count": total,
        "records": len(records),
        "valid_plans": good,
        "invalid_plans": total - good,
        "replay_only": replay is not None,
        "planner_calls": total if replay is None else 0,
        "live_calls": total if cfg.backend == "live" and replay is None else 0,
        "raw_plans_sha256": hashlib.sha256(raw_file.read_bytes()).hexdigest(),
        "data_notice": MOCK_WATERMARK
        if cfg.backend == "mock"
        else "模型服务运行记录。固定口令为离线规则。",
    }
    meta["gated_calls"] = summary["tracks"]["model_gated"]["inference_calls"]
    (output / "run_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return results, meta


def main():
    parser = argparse.ArgumentParser(description="本机电视三路对照，采集一份原始计划后执行配对重放。")
    parser.add_argument("--cases", type=Path, default=DEV_CASES)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--replay", type=Path, help="复用指定 raw_plans.jsonl，不再调用任何推理接口")
    parser.add_argument("--backend", choices=["mock", "live"])
    parser.add_argument("--edge-model")
    parser.add_argument("--implicit-policy", choices=["allow_small_step", "ask_first"])
    parser.add_argument("--implicit-default-step", type=int)
    parser.add_argument("--implicit-max-abs-delta", type=int)
    args = parser.parse_args()
    try:
        options = {"backend": "mock", "edge_model": os.getenv("EDGE_MODEL", "qwen3:0.6b")}
        if args.replay:
            with args.replay.open(encoding="utf-8") as f:
                saved = json.loads(f.readline())["run_config"]
            options = {k: saved[k] for k in settings(ar.RuntimeConfig())}
            require(options["backend"] in ("mock", "live"), "未知的计划来源")
        for k in settings(ar.RuntimeConfig()):
            if getattr(args, k) is not None:
                options[k] = getattr(args, k)
        cfg = ar.RuntimeConfig(**options, context_mode="raw", harness="guarded", gate_enabled=False)
        results, meta = run_experiment(cfg, args.cases, args.out_dir, args.replay)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    print(meta["data_notice"])
    print(
        f"主用例 {meta['distinct_cases']}，展开样本 {meta['sample_count']}，三路共 {meta['records']} 条。"
    )
    print(
        f"规划 {meta['planner_calls']} 次，live 请求 {meta['live_calls']} 次，门控重放请求 {meta['gated_calls']} 次。"
    )
    print(f"有效计划 {meta['valid_plans']}/{meta['sample_count']}。结果保存在 {results}")
    from tv_demo.evaluation.make_report import generate_report

    _, ok = generate_report(results)
    if not ok or not meta["valid_plans"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
