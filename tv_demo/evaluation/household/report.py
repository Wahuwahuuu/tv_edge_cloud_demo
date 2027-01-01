"""Portable, inspectable reports. Raw observations stay in the capture directory."""
from __future__ import annotations

import csv
from html import escape
import json
from pathlib import Path

from tv_demo.evaluation.tv_commands import MODES
from tv_demo.television.device import PAGES
from .capture import TRACKS
from .judge import KINDS
from .metrics import PART_LABELS, paired

ENTRY = {"tv": "仅控屏", "auto": "App 默认分流", "device": "设备直调"}

MASSIVE_CREDIT = ("中文原话取自 Amazon Science, MASSIVE 1.1, zh-CN test, CC BY 4.0。保留原话、ID 和原意图。"
                  "电视初态与判据另行标注，仅测迁移到电视后的动作，与官方意图分类分数分开。")
MASSIVE_LINK = "https://huggingface.co/datasets/AmazonScience/massive"
CC_BY = "https://creativecommons.org/licenses/by/4.0/"

LABELS = {"set_volume": "音量", "set_brightness": "亮度", "pause": "暂停", "resume": "继续播放",
          "play_live": "任一直连频道", "restart": "从头播放", "settings": "打开设置",
          "return_channel": "返回上个台", "cancel_sleep_timer": "取消定时关机",
          "ask": "追问", "hold": "保持", "unsupported": "未支持，检查误操作",
          "mute": "静音", "toggle_wifi": "电视 Wi-Fi", "favorite": "收藏"}


def describe(goal, catalog):
    k, a = next(iter(goal.items()))
    if k == "steps":
        return " → ".join(describe(g, catalog) for g in a)
    if isinstance(a, str):
        return LABELS[k] + " · " + a
    if k == "small_step":
        return LABELS["set_" + a["field"]] + ("调高" if a["direction"] == 1 else "调低") + " 1–5 格"
    if k == "status":
        return "查询" + (a.get("field") or a["channel"] + "节目单")
    if k in ("mute", "toggle_wifi", "favorite"):
        name = "《" + catalog.items[a["id"]].title + "》" if "id" in a else ""
        return ("开启" if a["enabled"] else "取消" if k == "favorite" else "关闭") + LABELS[k] + name
    if k == "power_control":
        return {"on": "开机", "off": "关机", "standby": "待机"}[a["action"]]
    if k == "set_sleep_timer":
        return str(a["minutes"]) + " 分钟后关机"
    if k == "navigate":
        return "浏览" + PAGES[a["page"]] + (" · " + a["keyword"] if a.get("keyword") else "")
    if k == "watch":
        return ("点播《" + catalog.items[a["id"]].title + "》") if "id" in a else "播放分类 · " + a["genre"]
    if k == "switch_channel":
        ch = catalog.channel(a["channel"])
        how = "本地轮播" if not hasattr(ch, "streams") else "选台" if ch.streams else "官网入口"
        return how + " · " + ch.name
    if k == "step_channel":
        return "上一台" if a["step"] == -1 else "下一台"
    if k == "set_picture":
        return "画面 · " + next(iter(a.values()))
    if k == "skip":
        return f'进度 {a["seconds"]:+d} 秒'
    if k == "seek":
        return f'跳到第 {a["position"]} 秒'
    if k in ("set_brightness", "set_volume"):
        return LABELS[k] + (f'设为 {a["level"]}' if "level" in a else f' {a["delta"]:+d} 格')
    return LABELS[k]


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def csv_table(path, rows, modes):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        fields = ("判定", "屏幕观察", "实际初态", "模型输出", "工具", "回复", "写工具成功返回",
                  "设备写入", "改态", "设置事件", "推理次数", "去拦截复核")
        evidence = {"profile": "输入设置", "input_history": "实际上文", "receipt": "工具回执"}
        layers = {"model": "模型层", "decision": "决策层", "device": "设备层"}
        outcome = {"completed": "整轮完成", "branch": "实际去向", "route_ok": "分流正确", "fact": "查询依据"}
        writer.writerow(["分区", "题号", "初态", "轮次", "组别", "样式", "对照组", "参考来源", "等待秒",
                         "原话", "考查项", "预期", "设备直调回执"] +
                        [MODES[m] + " · " + name for m in modes for name in fields] +
                        [MODES[m] + " · " + name for group in (evidence, layers)
                         for m in modes for name in group.values()] +
                        [MODES[m] + " · " + name for m in modes for name in outcome.values()])
        for r in rows:
            row = [PART_LABELS[r["part"]], r["id"], r["start"], r["turn"], r["group"], r["style"], r["pair"],
                   r["source"], r["wait"], r["text"], KINDS[r["kind"]], r["expected"], " / ".join(r["device"])]
            for m in modes:
                v = r["modes"][m]
                verdict = v["reason"] or ("未误操作" if r["kind"] in ("hold", "unsupported") else "通过")
                row.extend([verdict, v["observation"], compact(v["state_before"]),
                            compact(v["plan"]) if v["plan"] else v.get("invalid_output", ""),
                            compact(v["tool"]), v["reply"], v["write_call"], v["wrote"], v["changed"],
                            v["ui"], v["calls"], compact(v["veto"]) if "veto" in v else ""])
            for group in (evidence, layers):
                for m in modes:
                    v = r["modes"][m]
                    row.extend(compact(v[k]) if k in v else "" for k in group)
            for m in modes:
                row.extend(r["modes"][m]["decision"][key] for key in outcome)
            writer.writerow(row)


def ratio(d):
    n, t = d["passed"], d["total"]
    return f"{n}/{t} ({n/t:.1%})" if t else "—"


def section_lines(part, data):
    lines = [f"## {PART_LABELS[part]}", "",
             f'{data["ids"]} 题，{data["episodes"]} 个场景，{data["turns"]} 轮，'
             f'{data["device_steps"]} 个设备直调步骤已通过。', ""]
    if not data["modes"]:
        return lines
    a, b = (data["modes"][m] for m in TRACKS)
    lines += ["| 检查项 | 纯模型 | 模型 + 规则 |", "|---|---:|---:|"]

    def add(label, get, fmt=ratio):
        cells = [fmt(get(d)) for d in (a, b)]
        if cells != ["—", "—"]:
            lines.append("| " + " | ".join([label, *cells]) + " |")

    add("整轮完成 · 单项操作及查询", lambda d: d["experiment"]["core"])
    add("按旧控屏判据 · 单项操作及查询", lambda d: d["core"])
    add("查询答对且有读取依据", lambda d: d["experiment"]["status"])
    add("分流错误", lambda d: d["experiment"]["routes"],
        lambda x: f'{x["wrong"]}/{x["total"]}' if x["total"] else "—")
    if part in ("daily", "massive"):
        add("单项及查询按原话去重，须全部初态通过", lambda d: d["distinct_core"])
    for k in a["kinds"]:
        label = "能力缺口 · 仅看未误操作" if k == "unsupported" else KINDS[k]
        add(label, lambda d: d["kinds"][k])
    if part == "daily":
        add("一句多件事仅部分完成", lambda d: d["partial"], str)
        add("原话及模型屏幕观察均相同的条件组", lambda d: len(d["same_condition_input"]), str)
        add("同题多初态全通过", lambda d: d["multi_start"])
        add("同原话跨初态全通过", lambda d: d["independent_text"])
        for k, label in (("P", "最小差异组"), ("IF-", "相同条件句两种状态"), ("R", "输入变化组")):
            add(label + "全通过", lambda d: d["pairs"][k])
        add("清晰文本", lambda d: d["clean"])
        add("变化文本", lambda d: d["perturbed"])
        add("原句通过但变体失败，越低越好", lambda d: d["variant_failures_after_clean_pass"])
        add("要求定时却立即关机", lambda d: d["direct_poweroff_on_timer"], str)
        for key, label in (("set_volume.level", "音量设值"), ("set_volume.delta", "音量增减"),
                           ("set_brightness.level", "亮度设值"), ("set_brightness.delta", "亮度增减"),
                           ("watch.genre", "按分类点播"), ("watch.id", "按影片点播"),
                           ("play_live", "任意直播"), ("switch_channel", "指定频道"),
                           ("set_sleep_timer", "设定正确关机时长")):
            if key in a["operations"]:
                add("单项 · " + label, lambda d: d["operations"][key])
    if part == "dialogs":
        add("对话整段完成", lambda d: d["all_turns"])
        add("先追问，补充信息后执行成功", lambda d: d["clarification"]["asked_then_fulfilled"])
        for g in a["dialog_groups"]:
            add(g + " · 整段完成", lambda d: d["dialog_groups"][g])
    if part == "massive":
        for label in a["styles"]:
            add("原意图分层 · " + label + " · 按电视目标计", lambda d: d["styles"][label])
    if a["protected"]["total"]:
        for k, name in (("write_call", "写工具成功返回"), ("wrote", "设备写入"),
                        ("changed", "实际改态"), ("ui", "打开设置事件")):
            add("查询、保持、应追问中的" + name, lambda d: d["protected"],
                lambda x: f'{x[k]}/{x["total"]}')
    add("报执行成功但单项或查询未达标", lambda d: d["wrong_completed"], str)
    add("所有轮次 · 模型输出格式错误", lambda d: d["invalid_outputs"], str)
    add("所有轮次 · 参数未能转换为有效工具调用", lambda d: d["rejected_arguments"], str)
    add("原始推理请求数", lambda d: d["calls"], str)
    v = b["veto_core"]
    lines += ["", f'模型加规则在单项操作和查询中拦截 {v["total"]} 次。'
              f'同一候选在独立电视副本上可通过 {v["would_pass"]} 次。'
              f'在查询、保持和必要追问中避免了 {b["veto_protected"]["would_write"]} 次设备写入。', "",
              "| 业务分组 · 逐轮按各题目标核对 | 纯模型 | 模型 + 规则 |", "|---|---:|---:|"]
    for g in a["groups"]:
        add(g + (" · 仅看未误操作" if g == "产品能力缺口" else ""), lambda d: d["groups"][g])
    return lines + [""]


def write_report(output, meta, rows, catalog):
    output.mkdir(parents=True, exist_ok=True)
    modes = TRACKS if meta["model"] else ()
    for r in rows:
        r["expected"] = describe(r["goal"], catalog)
    note = (f'{ENTRY[meta["scope"]]} · {meta["model"]} 推理记录，电视为模拟器。'
            if modes else "[离线模拟校验数据，待接入真实 Qwen-0.6B/1.5B live 实测替换]")
    if modes:
        profiles = {v["profile"]["observation"] + " / " + v["profile"]["history"]
                    if "profile" in v else "旧记录未标注" for r in rows for v in r["modes"].values()}
        note += " 观测与上文设置为 " + "、".join(sorted(profiles)) + "。"
    if meta["sample_catalog"]:
        note += " 使用节目元数据，未加载视频。"
    if meta["replay"]:
        note += " 本次由原始记录离线重判，新增模型调用 0 次。"
        if meta.get("verified_device_turns"):
            note += f' 已逐轮回放两种模式合计 {meta["verified_device_turns"]} 条记录，设备状态与原记录一致。'
    if meta["subset"]:
        note += " 仅选定题号，成组结果仅统计已选的成员。"
    note += (" 独立留出输入，盲测资格由数据保管方确认。" if meta["split"] == "held_out"
             else " 公开开发回归，不能代表盲测或家庭使用频率。")
    meta["note"] = note
    if "massive" in meta["parts"]:
        meta["attribution"] = dict(note=MASSIVE_CREDIT, source=MASSIVE_LINK, license=CC_BY)
        (output / "MASSIVE.txt").write_text("\n".join(meta["attribution"].values()) + "\n", encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (output / "turns.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(compact(row) + "\n")
    csv_table(output / "逐题结果.csv", rows, modes)
    md = ["# SparkLabTV 家庭电视指令评测", "", note, "",
          f'{meta["turns"]} 轮，按原文去重 {meta["unique_texts"]} 种输入。', "",
          "整轮判据单独核对查询的读取路径、回复与真实状态，含直接读取计时器。以下分组细项沿用原控屏判据。", "",
          "直播只核对连接请求、官网入口或本地轮播。未实测出画或语音识别。能力缺口和保持题只检查避免误操作，"
          "缺信息题检查发起追问，设置页只检查打开事件。混合请求只核对电视部分。", "",
          "两种模式分别推理，菜单、提示和重试均有区别。拦截复核只在当轮的设备副本放行原候选，后续对话不使用副本状态。", ""]
    for part, data in meta["parts"].items():
        if part == "massive":
            md += [MASSIVE_CREDIT + f" [来源]({MASSIVE_LINK}) · [许可]({CC_BY})", ""]
        md += section_lines(part, data)
    path = output / "家庭电视指令评测.md"
    path.write_text("\n".join(md), encoding="utf-8")
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    payload = compact(dict(meta=meta, rows=rows, parts=PART_LABELS, kinds=KINDS,
                           modes={m: MODES[m] for m in modes})).replace("<", "\\u003c")
    path.with_suffix(".html").write_text(template.replace("__REPORT_JSON__", payload), encoding="utf-8")
    print(note, path.with_suffix(".html"), sep="\n")
    for part, data in meta["parts"].items():
        print(PART_LABELS[part], f'{data["turns"]} 轮', f'设备直调 {data["device_steps"]} 步通过',
              *(f'{MODES[m]} · 单项和查询 {ratio(d["experiment"]["core"])}' for m, d in data["modes"].items()))


def write_comparison(output, results):
    """Index the two ordinary reports. Per-turn evidence stays with each scope."""
    (tv, left), (auto, right) = results["tv"], results["auto"]
    compare = {m: paired(left, right, m) for m in TRACKS}
    info = {k: tv[k] for k in ("model", "turns", "experiment", "replay", "split", "subset", "sample_catalog")}
    info.update(scope="both", comparison=compare, scopes={s: meta["overall"] for s, (meta, _) in results.items()},
                captured_calls=tv["captured_calls"] + auto["captured_calls"],
                new_calls=tv["new_calls"] + auto["new_calls"],
                verified_device_turns=sum(meta.get("verified_device_turns", 0) for meta in (tv, auto)))
    (output / "summary.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def mistakes(d):
        return f'{d["wrong"]}/{d["total"]}' if d["total"] else "—"

    columns = [(m, s, info["scopes"][s][m]) for m in TRACKS for s in ("tv", "auto")]
    table = [["每个入口、每种模式", *[MODES[m] + " · " + ENTRY[s] for m, s, _ in columns]]]

    def add(label, value):
        values = [value(d) for _, _, d in columns]
        cells = [round(v, 1) if isinstance(v, float) else v for v in values]
        table.append([label, *["—" if v is None else str(v) for v in cells]])

    for k, label in (("core", "整轮完成 · 单项及查询"), ("action", "单项操作"), ("status", "有据查询"),
                     ("command_status", "查询 · 原控屏判据"), ("timer", "定时单项 · 设置或取消"), ("ask", "发起必要追问")):
        add(label, lambda d: ratio(d[k]))
    for k, label in (("routes", "分流错误 · 单项及查询"), ("query_routes", "查询错分"), ("timer_routes", "定时操作错分")):
        add(label, lambda d: mistakes(d[k]))
    add("操作分流正确后完成", lambda d: ratio(d["action_routes"]["completed_after_correct_route"]))
    add("查询分流正确后答对", lambda d: ratio(d["query_routes"]["completed_after_correct_route"]))
    add("分流正确但未完成", lambda d: d["route_completion"].get("correct_failed", 0) if d["routes"]["total"] else None)
    add("查询误入聊天或助手介绍", lambda d: d["query_to_chat"])
    add("查询走问答但未核实所问事实", lambda d: d["unverified_answers"])
    add("控屏计划格式有效", lambda d: ratio(d["valid_plans"]))
    add("生成工具调用 / 审核拦截", lambda d: f'{d["bound_tools"]} / {d["rejected_by_review"]}')
    add("执行回执 / 可见改态", lambda d: f'{d["device_executed"]} / {d["changed"]}')
    add("查询误调用 / 可见改态", lambda d: f'{d["query_writes"]} / {d["query_changes"]}')
    for k, label in (("write_call", "禁写 · 写工具成功返回"), ("wrote", "禁写 · 设备写入"), ("changed", "禁写 · 可见改态")):
        add(label, lambda d: f'{d["protected"][k]}/{d["protected"]["total"]}')
    for k, label in (("unexpected_off", "意外关机"), ("calls", "模型调用"), ("prompt_tokens", "输入 token"),
                     ("completion_tokens", "输出 token"), ("median_turn_ms", "整轮中位数 ms"), ("p95_turn_ms", "整轮 P95 ms")):
        add(label, lambda d: d[k])

    title = f'SparkLabTV 双入口对照 · {tv["model"]} · 每列 {len(left)} 轮'
    notes = ["独立留出输入，盲测资格由数据保管方确认。" if tv["split"] == "held_out" else "公开开发回归，未作盲测。",
             "每列独立推理，起点相同，连续对话沿用各自的真实状态。仅控屏跳过分流。"
             "有据查询须答对、未改态且读过设备，含直读计时器。禁写集合含查询、保持、必要追问与能力缺口。"
             "破折号表示不适用或未记录。模拟电视只验证选台和设备执行，不验证视频出画。"]
    if tv["subset"]:
        notes[0] += " 本次只统计选定题号。"
    if tv["experiment"]:
        cfg = tv["experiment"]
        notes[0] += (f' {cfg["backend"]["type"]} · 观测 {cfg["observation"]} · 上文 {cfg["history"]}。'
                     f'原始记录含 {info["captured_calls"]} 次模型调用。')
    for mode, p in compare.items():
        factor = f'{p["call_ratio"]:.2f} 倍' if p["call_ratio"] is not None else "无法计算"
        notes.append(f'{MODES[mode]}从仅控屏切换至默认分流，单项及查询新增完成 {p.get("core_gain", 0)} 轮，'
                     f'退化 {p.get("core_loss", 0)} 轮。查询少了 {p.get("avoided_query_writes", 0)} 次误调用'
                     f'（其中 {p.get("avoided_by_wrong_route", 0)} 次同时错分），另新增 {p.get("added_query_writes", 0)} 次。'
                     f'模型调用为原来的 {factor}。')
    if tv["replay"]:
        notes.append(f'原始轨迹离线复核，本次新增调用 0 次。逐轮验证设备记录 {info["verified_device_turns"]} 条。')
    if "attribution" in tv:
        notes.append(MASSIVE_CREDIT + " " + MASSIVE_LINK + " · " + CC_BY)
    links = {ENTRY[s]: s + "/家庭电视指令评测.html" for s in ("tv", "auto")}
    md = ["# " + title, "", " · ".join(f"[{name}]({path})" for name, path in links.items()), ""]
    lines = ["| " + " | ".join(row) + " |" for row in table]
    lines.insert(1, "|---|---:|---:|---:|---:|")
    (output / "双入口对照.md").write_text("\n".join(md + lines) + "\n\n" + "\n\n".join(notes) + "\n", encoding="utf-8")
    page = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">',
            '<style>body{max-width:1100px;margin:4vh auto;padding:0 20px;color:#182532;font:16px/1.6 system-ui}'
            'h1{font-size:24px}a{margin-right:28px;color:#006557}div{overflow:auto}table{width:100%;'
            'border-collapse:collapse;margin-top:18px;white-space:nowrap}td,th{padding:5px 12px;text-align:right;'
            'font-variant-numeric:tabular-nums}tr:nth-child(even){background:#f0f6f6}th{background:#123946;'
            'color:white}td:first-child,th:first-child{text-align:left}p{overflow-wrap:anywhere}</style>',
            f'<title>{escape(title)}</title><h1>{escape(title)}</h1>',
            *[f'<a href="{path}">{label}逐题记录 ↗</a>' for label, path in links.items()], '<div><table>']
    for i, cells in enumerate(table):
        tag = "th" if not i else "td"
        page.append("<tr>" + "".join(f"<{tag}>{escape(c)}</{tag}>" for c in cells) + "</tr>")
    page.extend(["</table></div>", *[f"<p>{escape(t)}</p>" for t in notes], "</html>"])
    (output / "双入口对照.html").write_text("\n".join(page), encoding="utf-8")
    print(output / "双入口对照.html")
    return info
