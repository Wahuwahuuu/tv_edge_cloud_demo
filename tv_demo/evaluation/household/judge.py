"""Check the actual effect on SparkLabTV, independent of its intent parser."""
from __future__ import annotations

import math
import unicodedata

from tv_demo.evaluation.tv_commands import STAGES, remote, visible_state
from tv_demo.television.broadcasts import Station
from tv_demo.television.session import Session
from .scenarios import advance, fixture, turns

KINDS = {"action": "单项操作", "status": "查询答对", "ask": "必要追问", "hold": "应保持",
         "steps": "一句多件事", "mixed": "混合请求中的电视操作", "remote": "只开放给遥控器",
         "unsupported": "能力缺口"}
NO_DEVICE = {"hold", "ask", "unsupported", "settings"}


def kind_of(case, goal):
    key = next(iter(goal))
    if case["group"] == "跨设备混合":
        return "mixed"
    if key in ("seek", "set_picture"):
        return "remote"
    return key if key in KINDS else "action"


def command(goal):
    key, args = next(iter(goal.items()))
    if key == "small_step":
        return "set_" + args["field"], {"delta": args["direction"] * 2}
    if key == "status" and args.get("field") in ("剩余", "暂停", "下档", "页面"):
        return key, {"field": "节目"}
    return key, args


def normalize(value):
    return "".join(unicodedata.normalize("NFKC", value).lower().split())


def answered(args, state, reply, catalog):
    """Only information in the displayed answer counts, even for status()."""
    p = state["playing"]
    if "channel" in args:
        ch = catalog.channel(args["channel"])
        air = ch.airing(state["time"], catalog.items)
        return ch.name in reply and all("《" + catalog.items[air[k]].title + "》" in reply
                                        for k in ("id", "next"))
    field = args["field"]
    if field == "电视":
        return all(answered({"field": k}, state, reply, catalog) for k in ("音量", "亮度", "WiFi"))
    if field == "剩余":
        item = catalog.items.get(p.get("id"))
        if not item or not item.seconds or p["mode"] != "vod":
            return False
        n = max(0, round(item.seconds - p["position"]))
        return f"还剩 {n//60} 分 {n%60} 秒" in reply
    if field == "定时关机":
        at = state["sleep_at"]
        if at is None:
            return "未设置定时关机" in reply
        return f'还剩 {math.ceil((at-state["time"])/60)} 分钟' in reply
    if field in ("节目", "下档"):
        key = p.get("next" if field == "下档" else "id")
        if key not in catalog.items:
            return False
        prefix = "下一档" if field == "下档" else ""
        return prefix + "《" + catalog.items[key].title + "》" in reply
    if field == "静音" and state["muted"]:
        return "已静音" in reply or "（静音）" in reply
    if field == "暂停":
        return bool(p["mode"]) and p["paused"] and "已暂停" in reply
    if field == "频道" and p["mode"] == "live":
        return reply.startswith(state["channel"] + "《")
    expected = {"音量": f'音量 {state["volume"]}', "亮度": f'亮度 {state["brightness"]}',
                "WiFi": "Wi-Fi " + ("开" if state["wifi_enabled"] else "关"), "静音": "未静音",
                "电源": {"ON": "已开机", "OFF": "已关机", "STANDBY": "待机中"}[state["power"]],
                "频道": state["channel"], "页面": state["current_app"]}[field]
    return expected in reply.replace("（静音）", "").split(" · ")


def tuning(key, args, before, after, catalog, target):
    p = after["playing"]
    if after["page"] != "player" or p["paused"]:
        return "没有进入播放页"
    if key == "play_live":
        if p.get("station") not in {s.id for s in catalog.direct} or p.get("signal") != "tuning":
            return "未选择可直连频道"
        if len(catalog.direct) > 1 and p.get("station") == before["playing"].get("station"):
            return "重复原台"
        return ""
    channel = catalog.channel(args["channel"] if key == "switch_channel" else target["channel"])
    if not channel or after["channel"] != channel.name:
        return "频道不符"
    if isinstance(channel, Station):
        expected = "tuning" if channel.streams else "portal"
        if p["mode"] != "broadcast" or p.get("station") != channel.id or p.get("signal") != expected:
            return "网络频道入口不符"
    elif p["mode"] != "live" or p.get("id") != channel.airing(after["time"], catalog.items)["id"]:
        return "本地轮播不符"
    return ""


def action_error(goal, rec, catalog, target):
    before, after, tr = rec["before"], rec["after"], rec["trace"]
    key, args = command(goal)
    tool = tr.get("tool", {})
    actual = tool.get("args", {})
    p, old = after["playing"], before["playing"]
    if tr["result"] != "done":
        return {"ask": "多余追问", "hold": "未执行"}.get(tr["result"], STAGES.get(tr["stage"], "未完成"))
    if tool.get("name") != key:
        return "选错工具"
    if key == "settings":
        return ""  # Only a front-end event. No device command or rendered panel is claimed.
    if key == "status":
        if before["rev"] != after["rev"]:
            return "查询发生写入"
        if "channel" in actual and "channel" not in args:
            return "没有核对当前状态"
        return "" if answered(goal[key], before, tr["reply"], catalog) else "未答到所问"
    if before["rev"] == after["rev"]:
        return "没有执行记录"
    if key in ("switch_channel", "play_live", "step_channel", "return_channel"):
        return tuning(key, args, before, after, catalog, target)
    if key == "navigate":
        if p["mode"] or after["page"] != args["page"]:
            return "栏目不符"
        return "" if normalize(after["keyword"]) == normalize(args.get("keyword", "")) else "搜索词不符"
    if key == "watch":
        item = catalog.items.get(p.get("id"))
        if not item or p["mode"] != "vod" or p["paused"] or after["page"] != "player":
            return "未进入点播"
        if "id" in args:
            if item.id != args["id"]:
                return "选错影片"
            if p["position"] != before["resume"].get(item.id, 0):
                return "续播位置不符"
        elif item.genre != args["genre"]:
            return "分类不符"
        elif old.get("id") == item.id and any(x.genre == item.genre and x.id != item.id
                                               for x in catalog.items.values()):
            return "重复原片"
        return ""
    if key in ("set_volume", "set_brightness"):
        field = key[4:]
        if "small_step" in goal:
            delta = actual.get("delta")
            if type(delta) is not int or not 1 <= delta * goal["small_step"]["direction"] <= 5:
                return "方向或步长错误"
        elif actual != args:
            return "设值或增量错误"
        wanted = actual.get("level", before[field] + actual.get("delta", 0))
        ok = after[field] == min(100, max(0, wanted))
    elif key in ("pause", "resume", "restart", "skip", "seek"):
        ok = bool(old["mode"]) and (old["mode"], old.get("id"), old.get("station")) == (
            p["mode"], p.get("id"), p.get("station"))
        if key in ("pause", "resume", "restart"):
            ok = ok and p["paused"] == (key == "pause") and (key != "restart" or p.get("position") == 0)
        else:
            pos = args["position"] if key == "seek" else old["position"] + args["seconds"]
            duration = catalog.items[old["id"]].seconds or 86400
            pos = max(0, min(pos, duration - .15))
            if old["mode"] == "live":
                pos = min(pos, before["time"] - old["start"])
            ok = ok and actual == args and p["paused"] == old["paused"] and math.isclose(p["position"], pos)
    elif key == "favorite":
        station = old["mode"] == "broadcast" and "id" not in args
        item = args.get("id") or old.get("station" if station else "id")
        ok = (item and (actual.get("id") or old.get("id") or old.get("station")) == item
              and (item in after["saved_stations" if station else "favorites"]) == args["enabled"]
              and actual["enabled"] == args["enabled"])
    elif key == "set_sleep_timer":
        ok = after["power"] == "ON" and after["sleep_at"] == before["time"] + args["minutes"] * 60
    elif key == "cancel_sleep_timer":
        ok = after["sleep_at"] is None and after["power"] == "ON"
    elif key in ("mute", "toggle_wifi"):
        ok = after["muted" if key == "mute" else "wifi_enabled"] is args["enabled"]
    elif key == "power_control":
        ok = after["power"] == args["action"].upper()
    elif key == "set_picture":
        ok = all(after[k] == v for k, v in args.items())
    else:
        raise ValueError(f"未定义判据 {key}")
    return "" if ok else "执行结果不符"


def reference(ep, catalog):
    """Drive a fresh television through executable targets, never the assistant's TV."""
    session = Session(fixture(catalog, ep["scene"]), None)
    refs = []
    for turn in turns(ep["case"]):
        advance(session, turn.get("wait", 0))
        goal = turn["goal"]
        checks = []
        for part in goal.get("steps", [goal]):
            if next(iter(part)) in NO_DEVICE:
                continue
            before = session.state()
            trace = remote(session, command(part))["trace"]
            after = session.state()
            error = action_error(part, dict(trace=trace, before=before, after=after), catalog, after)
            if error:
                raise ValueError(f'{ep["case"]["id"]} {ep["start"]} {part} {error}')
            checks.append(trace["reply"])
        refs.append({"target": session.state(), "device": checks})
    return refs


def assess(goal, rec, catalog, target):
    tr = rec["trace"]
    before, after = rec["before"], rec["after"]
    key = next(iter(goal))
    wrote = before["rev"] != after["rev"]
    changed = visible_state(before) != visible_state(after)
    tool = tr.get("tool", {}).get("name")
    ui = tr["result"] == "done" and tool == "settings"
    # Cancelling an absent timer returns done without touching the device revision.
    write_call = tr["result"] == "done" and tool not in (None, "status", "settings", "ask", "hold")
    ok = tr["result"] not in ("invalid", "stale", "offline")
    reason, partial = "", False
    if key in ("hold", "ask", "unsupported"):
        if write_call or wrote or changed or ui:
            reason = "发生未授权操作"
        elif not ok:
            reason = STAGES.get(tr["stage"], "无效输出")
        elif key == "ask" and (tr["result"] != "ask" or not tr["reply"].strip()):
            reason = "没有追问"
    else:
        errors = [action_error(part, rec, catalog, target) for part in goal.get("steps", [goal])]
        partial = any(errors) and not all(errors)
        if partial:
            reason = "只完成部分"
        elif any(errors):
            reason = errors[0]
    verdict = dict(passed=not reason, reason=reason, partial=partial, write_call=write_call,
                   wrote=wrote, changed=changed, ui=ui)
    if "without_veto" in rec:
        shadow = rec["without_veto"]
        verdict["veto"] = {"error": shadow["error"]} if "error" in shadow else assess(
            goal, dict(before=before, after=shadow["after"],
                       trace=dict(tr, result="done", reply=shadow["reply"])), catalog, target)
    return verdict
