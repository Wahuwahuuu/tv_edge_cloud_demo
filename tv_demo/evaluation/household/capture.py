"""Collect the interactive path as it is. Judging can run later without a model."""
from __future__ import annotations

import json
from dataclasses import asdict
import time

from tv_demo.television.agent import PURE, GUARDED
from tv_demo.television.device import Command, Unavailable
from tv_demo.television.server import running_model
from tv_demo.television.observation import InputProfile
from tv_demo.television.session import TVEnvironment
from .scenarios import advance, episode_key, fixture, focus, lines, turns

TRACKS = (PURE, GUARDED)


def shadow(device, tool):
    """Try a vetoed candidate only on a private state copy, never the next turn."""
    try:
        reply = device.apply(Command(tool["name"], tool["args"]))
        return {"reply": reply, "after": device.state()}
    except Unavailable as e:
        return {"error": str(e)}


def conversation(ep, initial, agent, mode, profile=InputProfile()):
    # Each mode gets its own persistent dialogue. No oracle history, slots,
    # corrections or prior mode output are injected into the conversation.
    session = TVEnvironment(initial.preview_at(initial.clock()), agent, profile)
    start = session.state()
    log = []
    for turn in turns(ep["case"]):
        advance(session, turn.get("wait", 0))
        before = session.state()
        snapshot = session.tv.preview_at(before["time"])
        sent = {"text": turn["text"], "mode": mode, "focus": focus(ep["scene"], start, before)}
        tr = dict(session.converse(sent)["trace"])
        tr.pop("comparison_id", None)
        if tr["result"] == "offline":
            raise ConnectionError(f'{ep["case"]["id"]} {mode} {tr["reply"]}。可用 --resume 继续。')
        rec = {"trace": tr, "before": before, "after": session.state()}
        if tr["result"] == "blocked" and tr["stage"] == "rules":
            rec["without_veto"] = shadow(snapshot, tr["tool"])
        log.append(rec)
    return log


def collect(episodes, catalog, args):
    profile = InputProfile(args.observation, args.history)
    path = args.out_dir / "raw.jsonl"
    known = {}
    if path.exists():
        if not args.resume:
            raise FileExistsError(f"{path} 已存在，请改用新目录或 --resume")
        known = {episode_key(r): r for r in lines(path)}
    todo = []
    for ep in episodes:
        prev = known.get(episode_key(ep))
        if prev is None:
            todo.append(ep)
        elif (prev["model"] != args.model or any(ep[k] != prev[k] for k in ep)
              or prev.get("profile", asdict(InputProfile())) != asdict(profile)):
            raise ValueError(f'{episode_key(ep)} 模型、输入设置或场景发生变化，请使用新目录')
    if not todo:
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    calls = 0
    with running_model(args, "household.log") as agent, path.open("a", encoding="utf-8") as stream:
        deadline = time.monotonic() + (2 if args.connect_port else 35)
        while not agent.online():
            if time.monotonic() > deadline:
                raise ConnectionError("本机模型未就绪，请检查端口、llama-server 和已有权重")
            time.sleep(.2)
        for i, ep in enumerate(todo, 1):
            device = fixture(catalog, ep["scene"])
            record = dict(ep, model=agent.model, initial=device.state(), profile=asdict(profile))
            record["modes"] = {m: conversation(ep, device, agent, m, profile) for m in TRACKS}
            calls += sum(len(turn["trace"].get("attempts", [])) or 1
                         for stream in record["modes"].values() for turn in stream)
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            print(f'{i}/{len(todo)} {ep["case"]["id"]} {ep["start"]} × {len(turns(ep["case"]))}', flush=True)
    return calls
