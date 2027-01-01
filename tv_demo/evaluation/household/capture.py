"""Collect the interactive path as it is. Judging can run later without a model."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict
import json
import time

from tv_demo.television.agent import PURE, GUARDED
from tv_demo.television.device import Command, Unavailable
from tv_demo.television.server import running_model
from tv_demo.television.observation import InputProfile
from tv_demo.television.session import TVEnvironment
from . import inference
from .scenarios import advance, episode_key, fixture, focus, lines, turns

TRACKS = (PURE, GUARDED)


def shadow(device, tool):
    """Try a vetoed candidate only on a private state copy, never the next turn."""
    try:
        reply = device.apply(Command(tool["name"], tool["args"]))
        return {"reply": reply, "after": device.state()}
    except Unavailable as e:
        return {"error": str(e)}


def conversation(ep, initial, agent, mode, profile=InputProfile(), *, scope="tv", adapter=None):
    # Each arm gets its own dialogue and adapter. No labels, previous arm's actions or
    # oracle corrections are passed to the agent.
    options = adapter(mode=mode, scope=scope) if adapter else {}
    if not isinstance(options, dict) or options.keys() - {"assistant", "adapters"}:
        raise ValueError("适配器工厂应返回仅含 assistant 或 adapters 的环境参数字典")
    session = TVEnvironment(initial.preview_at(initial.clock()), agent, profile, **options)
    start = session.state()
    log = []
    for turn in turns(ep["case"]):
        advance(session, turn.get("wait", 0))
        before = session.state()
        snapshot = session.tv.preview_at(before["time"])
        sent = dict(text=turn["text"], mode=mode, scope=scope, focus=focus(ep["scene"], start, before))
        session.tv.read = None
        with inference.measure(agent) as calls:
            began = time.perf_counter()
            tr = dict(session.converse(sent)["trace"])
            elapsed = round((time.perf_counter() - began) * 1000, 2)
        tr.pop("comparison_id", None)
        tr["scope"] = scope
        if tr["result"] == "offline":
            raise ConnectionError(f'{ep["case"]["id"]} {scope}/{mode} {tr["reply"]}。可用 --resume 继续。')
        rec = dict(trace=tr, before=before, after=session.state(), inference=calls,
                   elapsed_ms=elapsed, read=session.tv.read)
        if tr["result"] == "blocked" and tr["stage"] == "rules":
            rec["without_veto"] = shadow(snapshot, tr["tool"])
        log.append(rec)
    return log


def arms(scope):
    # Keep the original raw.modes layout for a single scope and the tv arm of a pair.
    return {"tv": "modes", "auto": "auto_modes"} if scope == "both" else {scope: "modes"}


def collect(episodes, catalog, args, *, added=None):
    profile = InputProfile(args.observation, args.history)
    config = inference.config(args)
    path = args.out_dir / "raw.jsonl"
    known = set()
    if path.exists():
        if not args.resume:
            raise FileExistsError(f"{path} 已存在，请改用新目录或 --resume")
        by_key = {episode_key(ep): ep for ep in episodes}
        for prev in lines(path):
            key = episode_key(prev)
            ep = by_key.get(key)
            if (prev["model"] != args.model or prev.get("profile", asdict(InputProfile())) != asdict(profile)
                    or prev.get("scope", "tv") != args.scope or prev.get("experiment") != config
                    or (ep and any(ep[k] != prev[k] for k in ep)) or key in known):
                raise ValueError(f"{key} 模型、实验配置或场景不一致，请使用新目录。旧记录可用 --replay")
            known.add(key)
    todo = [ep for ep in episodes if episode_key(ep) not in known]
    if not todo:
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    adapter = inference.factory(args.adapter)
    provider = (nullcontext(inference.ApiAgent(args)) if args.api_base
                else running_model(args, args.out_dir.resolve() / "llama.log"))
    calls = 0
    with provider as agent, path.open("a", encoding="utf-8") as stream:
        deadline = time.monotonic() + (2 if args.connect_port else 35)
        while not args.api_base and not agent.online():
            if time.monotonic() > deadline:
                raise ConnectionError("本机模型未就绪，请检查端口、llama-server 和已有权重")
            time.sleep(.2)
        for i, ep in enumerate(todo, 1):
            device = fixture(catalog, ep["scene"])
            record = dict(ep, model=agent.model, initial=device.state(), profile=asdict(profile),
                          scope=args.scope, experiment=config)
            for scope, field in arms(args.scope).items():
                record[field] = {m: conversation(ep, device, agent, m, profile, scope=scope,
                                                 adapter=adapter) for m in TRACKS}
                count = sum(len(t["inference"]) for trial in record[field].values() for t in trial)
                calls += count
                if added is not None:
                    added[scope] += count
            # One JSON line commits every mode and scope of a complete conversation.
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            print(f'{i}/{len(todo)} {ep["case"]["id"]} × {len(turns(ep["case"]))}', flush=True)
    return calls
