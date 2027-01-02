"""Scenario fixtures and public, labelled Chinese utterances. No model prompts here."""
from __future__ import annotations

import json
from pathlib import Path

from tv_demo import PROJECT_ROOT
from tv_demo.television.device import Television
from tv_demo.television.session import TVEnvironment
from tv_demo.evaluation.tv_commands import remote

DATA = PROJECT_ROOT / "cases" / "tv_household"
PARTS = ("daily", "inventory", "dialogs")
EPOCH = 1_800_000_000.0
SEED = 42


def lines(path):
    with Path(path).open(encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except ValueError as e:
                    raise ValueError(f"{path}:{i} {e}") from e


def turns(case):
    return case["turns"] if "turns" in case else [case]


def massive_cases(source, root):
    """Join original zh-CN test utterances to TV goals by ID. No transcript in Git."""
    if not source:
        raise ValueError("请用 --massive 指定 MASSIVE 1.1 的 zh-CN.jsonl")
    goals = {str(r["id"]): r for r in lines(root / "massive_goals.jsonl")}
    seen = set()
    for r in lines(source):
        if (r["locale"] != "zh-CN" or r["partition"] != "test"
                or not r["intent"].startswith("audio_volume_")):
            continue
        key = str(r["id"])
        if key in seen or key not in goals:
            raise ValueError(f"MASSIVE 1.1 音量分区题号重复或未标注 {key}")
        seen.add(key)
        spec = goals[key]
        yield {"id": "AMZ" + key, "group": spec["group"], "starts": [spec["start"]],
               "text": r["utt"], "style": r["intent"], "source": "massive-1.1",
               "goal": spec["goal"]}
    if seen != goals.keys():
        raise ValueError(f"MASSIVE 1.1 音量分区缺少 {len(goals.keys()-seen)} 条数据")


def load(parts=PARTS, only=(), root=DATA, massive=None):
    scenes = json.loads((root / "scenes.json").read_text(encoding="utf-8"))
    ids, episodes = set(), []
    for part in parts:
        cases = massive_cases(massive, root) if part == "massive" else lines(root / (part + ".jsonl"))
        for c in cases:
            cid = c["id"]
            if cid in ids or not c.get("starts") or len(set(c["starts"])) != len(c["starts"]):
                raise ValueError(f"{cid} 题号或初态重复，或未提供初态")
            ids.add(cid)
            if only and cid not in only:
                continue
            if not all(c[k] for k in ("group", "source", "style")):
                raise ValueError(f"{cid} 缺少分组或来源")
            if (part == "dialogs") != (len(turns(c)) > 1):
                raise ValueError(f"{cid} 单轮和多轮须分开")
            for t in turns(c):
                if not 0 < len(t["text"].strip()) <= 500 or len(t["goal"]) != 1:
                    raise ValueError(f"{cid} 指令为空、过长或缺少唯一目标")
            for start in c["starts"]:
                episodes.append({"part": part, "case": c, "start": start, "scene": scenes[start]})
    if set(only) - ids:
        raise ValueError("本次分区找不到这些题号 " + ", ".join(sorted(set(only) - ids)))
    if not episodes:
        raise ValueError("没有指定任何场景")
    return episodes


class ObservedTV(Television):
    """Observe actual reads on private evaluation copies, without supplying any values."""
    def describe(self, channel="", field=""):
        reply = super().describe(channel, field)
        self.read = dict(path="status", channel=channel, field=field, value=reply)
        return reply

    def timer_status(self):
        reply = super().timer_status()
        self.read = dict(path="timer_status", value=reply, sleep_at=self.sleep_at)
        return reply


def fixture(catalog, scene):
    tv = ObservedTV(catalog, clock=lambda: EPOCH)
    tv.tuner.seed(SEED)
    session = TVEnvironment(tv, None)
    for cmd in scene.get("setup", []):
        if cmd[0] == "signal":
            # A simulated decoder acknowledgement sets up a *previous* watched
            # channel. There is no stream access or claim about reception.
            if not tv.receive({"station": tv.channel().id, "signal": "playing",
                               "width": 1280, "height": 720, "serial": tv.media_serial}):
                raise ValueError("模拟来流需要已选定可直连频道")
        else:
            remote(session, cmd)
    if scene.get("focus") and scene["focus"] not in catalog.items:
        raise ValueError("片库缺少焦点影片 " + scene["focus"])
    return tv


def advance(session, seconds):
    if seconds:
        at = session.tv.clock() + seconds
        session.tv.clock = lambda: at
        session.tick()


def focus(scene, initial, current):
    if current["page"] == initial["page"] and not current["playing"]["mode"]:
        return scene.get("focus", "")
    return {"home": "charge", "movies": "spring", "documentaries": "wild"}.get(current["page"], "")


def episode_key(ep):
    return ep["part"], ep["case"]["id"], ep["start"]
