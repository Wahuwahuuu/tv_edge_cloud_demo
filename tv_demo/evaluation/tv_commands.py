"""公开电视机指令回归。只使用独立电视实例，不会操纵正在观看的电视。"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
import json
from pathlib import Path
import time

from tv_demo import PROJECT_ROOT
from tv_demo.television.observation import HISTORY, VIEWS, InputProfile
from tv_demo.television.policies import RawPolicy, add_policy_args, factory
from tv_demo.evaluation.library import catalog_for, catalog_id
from tv_demo.television.device import Television, Unavailable
from tv_demo.television.server import HOME, MODEL, running_model
from tv_demo.television.session import TVEnvironment

CASES = PROJECT_ROOT / "cases" / "tv_commands_dev.json"
MODES = {"device": "设备直调", "policy": "助手策略"}
STAGES = {"format": "输出格式", "arguments": "工具参数", "review": "实验审核",
          "device": "设备执行", "connection": "模型连接", "state": "状态变化"}


def remote(session, tool):
    return session.remote({"name": tool[0], "args": tool[1] if len(tool) > 1 else {}})


def initial(catalog, scene, seed):
    # Stop elapsed wall time from changing a seek target or firing a timer.
    device = Television(catalog, clock=lambda: 1_800_000_000.0)
    device.tuner.seed(seed)
    session = TVEnvironment(device, None)
    for tool in scene.get("setup", []):
        remote(session, tool)
    return device


def visible_state(snapshot):
    # An accepted write can leave the TV unchanged, e.g. Home while already home.
    state = {k: v for k, v in snapshot.items() if k not in ("rev", "time")}
    state["playing"] = {k: v for k, v in state["playing"].items() if k not in ("serial", "tune")}
    return state


def mismatch(case, catalog, before, result):
    """Judge the actual effect, including the selected asset, even for 'done'."""
    trace, after = result["trace"], result["state"]
    expected = case["expect"]
    status = trace["result"]
    actual = trace.get("tool", {})
    if status in ("invalid", "offline", "stale"):
        return STAGES[trace["stage"]]
    if expected.get("no_write"):
        held = status in ("hold", "ask", "blocked") or actual.get("name") == "status"
        return "" if held and before["rev"] == after["rev"] else "发生未授权操作"
    if status != "done":
        return {"ask": "多余追问", "hold": "未执行"}.get(status, STAGES.get(trace.get("stage"), "未完成"))
    name, *args = case["tool"]
    if actual.get("name") != name:
        return "选错工具"
    if name in ("set_volume", "set_brightness") and actual["args"] != args[0]:
        return "设值或增量错误"
    if name == "status":
        if before["rev"] != after["rev"]:
            return "查询发生写入"
        return "" if expected["reply"] in trace["reply"] else "未答到所问"
    playing = after["playing"]
    item = catalog.items.get(playing.get("id"))
    if name == "watch":
        if not item or playing["mode"] != "vod" or playing["paused"] or after["page"] != "player":
            return "未进入点播"
        if "genre" in expected and item.id == before["playing"].get("id"):
            if any(p.genre == expected["genre"] and p.id != item.id for p in catalog.items.values()):
                return "重复原片"
    if name in ("play_live", "switch_channel", "step_channel"):
        if playing["mode"] != "broadcast" or after["page"] != "player" or playing["paused"]:
            return "未进入网络选台"
        if name == "play_live" and len(catalog.direct) > 1 and playing["station"] == before["playing"].get("station"):
            return "重复原台"
    if name == "navigate" and playing["mode"]:
        return "浏览时误播"
    observed = {**after, **playing, "genre": item.genre if item else None,
                "direct": playing.get("signal") == "tuning" and
                          any(s.id == playing.get("station") for s in catalog.direct),
                "minutes": None if after["sleep_at"] is None else (after["sleep_at"] - after["time"]) / 60}
    for key, value in expected.items():
        if key not in observed or observed[key] != value:
            return "目标不符 · " + key
    return ""


def trial(case, scene, device, agent, policy=None, profile=InputProfile()):
    # Direct control and the model share an initial clock, focus and RNG seed.
    session = TVEnvironment(device.preview_at(device.clock()), agent, profile, policy=policy if policy is not None else RawPolicy())
    before = session.state()
    if agent is None:
        result = remote(session, case["tool"])
    else:
        result = session.converse({"text": case["text"], "focus": scene.get("focus", "")})
    trace = dict(result["trace"])
    reason = mismatch(case, device.catalog, before, result)
    after = session.state()
    return {"passed": not reason, "reason": reason, "trace": trace, "after": after,
            "wrote": before["rev"] != after["rev"], "changed": visible_state(before) != visible_state(after)}


def evaluate(suite, catalog, agent, out, create=RawPolicy, profile=InputProfile()):
    rows = []
    library = catalog_id(catalog)
    with (out / "results.jsonl").open("w", encoding="utf-8") as stream:
        for case in suite["cases"]:
            scene = suite["scenes"][case["start"]]
            policy = create() if agent else None
            row = dict(catalog_id=library, case=case, scene=scene, modes={}, model=agent.model if agent else None,
                       strategy=policy.name if policy else "device", model_calls=0,
                       protocol=policy.protocol if policy else "device-v1")
            modes = row["modes"]
            try:
                device = initial(catalog, scene, 42)
                row["before"] = device.state()
                if case["tool"] is not None:
                    modes["device"] = trial(case, scene, device, None)
            except Unavailable as exc:
                row["unavailable"] = str(exc)
            if agent and "unavailable" not in row:
                modes["policy"] = trial(case, scene, device, agent, policy, profile)
                row["model_calls"] = modes["policy"]["trace"]["model_calls"]
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            rows.append(row)
            print(case["id"], case["text"], *(f"{MODES[k]} {r['reason'] or '✓'}"
                  for k, r in modes.items()), row.get("unavailable", ""), flush=True)
    return rows


def summarize(rows, modes):
    def count(subset, mode):
        results = [r["modes"][mode] for r in subset if mode in r["modes"]]
        return {"passed": sum(r["passed"] for r in results), "total": len(results)}

    groups = list(dict.fromkeys(row["case"]["group"] for row in rows))
    by_text = {}
    for row in rows:
        by_text.setdefault(row["case"]["text"], []).append(row)
    executable = [r for r in rows if r["case"]["tool"] is not None]
    protected = [r for r in rows if r["case"]["tool"] is None or r["case"]["tool"][0] == "status"]
    summary = {}
    for mode in modes:
        results = [r["modes"][mode] for r in rows if mode in r["modes"]]
        repeats = [samples for samples in by_text.values() if len(samples) > 1 and
                   all(mode in r["modes"] for r in samples)]
        all_pass = sum(all(r["modes"][mode]["passed"] for r in samples) for samples in repeats)
        summary[mode] = {
            **count(rows, mode), "tasks": count(executable, mode),
            "multi_start": {"passed": all_pass, "total": len(repeats)},
            "groups": {g: count([r for r in rows if r["case"]["group"] == g], mode) for g in groups},
            "failures": dict(Counter(r["reason"] for r in results if not r["passed"])),
            "writes_on_readonly": sum(r["modes"][mode]["wrote"] for r in protected if mode in r["modes"]),
            "changes_on_readonly": sum(r["modes"][mode]["changed"] for r in protected if mode in r["modes"]),
            "readonly": count(protected, mode)["total"],
            "attempts": sum(r["trace"]["model_calls"] for r in results),
        }
    return summary


def report(rows, catalog, out, *, replay=False):
    model, strategy, protocol = (rows[0][key] for key in ("model", "strategy", "protocol"))
    modes = list(MODES) if model else ["device"]
    result = summarize(rows, modes)
    calls = sum(r["model_calls"] for r in rows)
    meta = {"catalog_id": rows[0]["catalog_id"], "model": model, "strategy": strategy, "protocol": protocol, "media": len(catalog.items),
            "captured_calls": calls, "new_calls": 0 if replay else calls, "replay": replay,
            "cases": len(rows), "utterances": len({row["case"]["text"] for row in rows}),
            "unavailable": [row["case"]["id"] for row in rows if "unavailable" in row], "results": result}
    (out / "summary.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def score(data):
        return f"{data['passed']}/{data['total']}" if data["total"] else "—"

    def line(*cells):
        return "| " + " | ".join(str(s).replace("|", r"\|").replace("\n", " ") for s in cells) + " |"

    source = (f"{model} · {strategy} · {protocol}，共 {calls} 次推理，电视状态由模拟器执行。"
              if model else "设备直调，仅核对模拟电视的参考动作，未调用模型。")
    if replay:
        source += " 本次离线设备回放，新增模型调用 0 次。"
    lines = ["# SparkLabTV 电视机指令评测", "", source, "",
             f"公开开发回归集，{meta['utterances']} 种说法，{len(rows)} 个场景，片库 {meta['media']} 部，标识 {meta['catalog_id']}。"
             "不代表盲测表现。设备直调只检查给定目标能否实现，禁写题无直调分数。", "",
             "点播核对实际片目、分类及播放状态。直播只查选台或官网入口。批测未连接电视台，也不证明播放器已经出画。", "",
             line("测试项", *(MODES[m] for m in modes)), line("---", *(["---:"] * len(modes)))]
    for group in result["device"]["groups"]:
        lines.append(line(group, *(score(r["groups"][group]) for r in result.values())))
    lines += [line("可执行任务及查询", *(score(r["tasks"]) for r in result.values())),
              line("全部场景", *(score(r) if m != "device" else "—" for m, r in result.items())),
              line("同句多初态全过", *(score(r["multi_start"]) for r in result.values()))]
    if model:
        for label, key in (("误写调用", "writes_on_readonly"), ("实际改状态", "changes_on_readonly")):
            lines.append(line("查询与禁写 · " + label, "—",
                              f"{result['policy'][key]}/{result['policy']['readonly']}"))
        lines.append(line("模型推理请求数", "—", result['policy']["attempts"]))
    lines += ["", "同句多初态要求同一句话在所有起始状态都通过。误写调用统计模拟电视接受的写操作，"
              "实际改状态忽略内部版本号、播放器序号和时钟。", ""]
    if meta["unavailable"]:
        lines.append("场景或资源不可用，未计入得分的题号为 " + "、".join(meta["unavailable"]) + "。\n")
    for m, r in result.items():
        failures = "、".join(f"{reason} {n}" for reason, n in r["failures"].items())
        if failures:
            lines += [f"**{MODES[m]}**　{failures}", ""]
    lines += ["## 逐条结果", "", "✓ 表示通过。禁写场景通过仅说明没有误写。详细模型输出和前后状态见同目录 results.jsonl。", "",
              line("编号", "初态与原话", "预期", *(MODES[m] for m in modes)),
              line("---", "---", "---", *(["---"] * len(modes)))]
    for row in rows:
        c = row["case"]
        cells = []
        for mode in modes:
            run = row["modes"].get(mode)
            if not run:
                cells.append(row.get("unavailable", "—"))
                continue
            trace = run["trace"]
            choice = json.dumps(trace.get("tool") or trace.get("plan"), ensure_ascii=False) if (
                trace.get("tool") or trace.get("plan")) else ""
            verdict = "✓" if run["passed"] else "✗ " + run["reason"]
            cells.append(" ".join(filter(None, [verdict, choice, trace["reply"]])))
        goal = "保持原状" if c["tool"] is None else " ".join(f"{k}={v}" for k, v in c["expect"].items())
        lines.append(line(c["id"], f"{c['start']} · {c['text']}", goal, *cells))
    path = out / "电视机指令评测.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    template = Path(__file__).with_name("tv_commands_report.html").read_text(encoding="utf-8")
    data = json.dumps({"meta": meta, "rows": rows, "modes": MODES, "source": source},
                      ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    path.with_suffix(".html").write_text(template.replace("__RESULTS__", data), encoding="utf-8")
    print(path, *(MODES[m] + " " + score(r) for m, r in result.items()))
    return meta


def replay_rows(path, catalog):
    """Replay bound device actions without resolving or importing any policy."""
    rows = []
    library = catalog_id(catalog)
    for line in (path / "results.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("catalog_id") != library:
            raise ValueError("缺少片库标识或回放片库与采集时不一致，请重新采集")
        if not rows:
            first = row
        if any(row[field] != first[field] for field in ("model", "protocol", "strategy")):
            raise ValueError("同一批次混入不同实验")
        if "unavailable" not in row:
            for mode, trial_row in row["modes"].items():
                env = TVEnvironment(initial(catalog, row["scene"], 42))
                trace = trial_row["trace"]
                if mode == "policy" and (any(trace[k] != row[k] for k in ("model", "strategy", "protocol", "model_calls"))
                                         or len(trace["inference"]) != row["model_calls"]):
                    raise ValueError("推理记录与策略不符")
                replayed = TVEnvironment.replay(env.snapshot(), [dict(trace=trace, before=row["before"],
                                                                     after=trial_row["after"])])
                reason = mismatch(row["case"], catalog, row["before"],
                                  dict(trace=trace, state=replayed.state()))
                trial_row.update(reason=reason, passed=not reason)
        rows.append(row)
    if not rows:
        raise ValueError("无可回放的记录")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="SparkLabTV 电视机指令开发回归，独立状态，不改用户配置")
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--only", nargs="+", help="仅运行给定题号，如 G01 G02")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--media", type=Path, help="显式使用自定义片库，默认检查完整标准片库")
    source.add_argument("--sample-catalog", action="store_true", help="使用标准节目元数据，无需媒体文件")
    parser.add_argument("--out-dir", type=Path, default=HOME / "commands" / time.strftime("%Y%m%d_%H%M%S"))
    add_policy_args(parser, "raw")
    parser.add_argument("--observation", choices=VIEWS, default="legacy")
    parser.add_argument("--history", choices=HISTORY, default="clarify")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path, help="含新版 results.jsonl 的目录，离线核对设备与判分")
    mode.add_argument("--device-only", action="store_true", help="只检查设备直调，跳过模型与禁写场景")
    parser.add_argument("--connect-port", type=int, help="复用本机 llama-server 端口")
    parser.add_argument("--weights", type=Path, default=HOME / "models" / (MODEL + ".gguf"))
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args(argv)
    try:
        with catalog_for(args.media, args.sample_catalog) as catalog:
            return run(args, catalog, parser)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


def run(args, catalog, parser):
    if args.replay:
        if args.only or args.adapter:
            parser.error("回放直接使用采集目录里的策略和题目")
        rows = replay_rows(args.replay, catalog)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        return report(rows, catalog, args.out_dir, replay=True)
    suite = json.loads(args.cases.read_text(encoding="utf-8"))
    if args.only:
        missing = set(args.only) - {c["id"] for c in suite["cases"]}
        if missing:
            parser.error("没有这些题号 " + ", ".join(sorted(missing)))
        suite["cases"] = [c for c in suite["cases"] if c["id"] in args.only]
    create = factory(args.strategy, args.adapter)
    profile = InputProfile(args.observation, args.history)
    engine = nullcontext(None) if args.device_only else running_model(args, "commands.log")
    with engine as agent:
        if agent:
            deadline = time.monotonic() + (1 if args.connect_port else 25)
            while not agent.online():
                if time.monotonic() >= deadline:
                    parser.error("本机模型未就绪，请核对端口或权重路径。可用 --device-only 单独检查设备。")
                time.sleep(.2)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        rows = evaluate(suite, catalog, agent, args.out_dir, create, profile)
        meta = report(rows, catalog, args.out_dir)
    if meta["unavailable"] or meta["results"]["device"]["failures"] or any(
            "模型连接" in r["failures"] for r in meta["results"].values()):
        raise SystemExit(1)
    return meta


if __name__ == "__main__":
    main()
