"""Collect the interactive path as it is. Judging can run later without a model."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict
import json
import time

from tv_demo.evaluation.library import catalog_id
from tv_demo.television.policies import factory
from tv_demo.television.server import running_model
from tv_demo.television.observation import InputProfile
from tv_demo.television.session import TVEnvironment
from . import inference
from .scenarios import advance, episode_key, fixture, focus, lines, turns


def conversation(ep, initial, agent, profile, policy):
    # Each scene has a fresh policy, an isolated device and no access to labels.
    session = TVEnvironment(initial.preview_at(initial.clock()), agent, profile, policy=policy)
    start = session.state()
    log = []
    for turn in turns(ep["case"]):
        advance(session, turn.get("wait", 0))
        before = session.state()
        sent = dict(text=turn["text"], focus=focus(ep["scene"], start, before))
        session.tv.read = None
        began = time.monotonic()
        tr = session.converse(sent)["trace"]
        elapsed = round((time.monotonic() - began) * 1000, 2)
        if tr["result"] == "offline":
            raise ConnectionError(f'{ep["case"]["id"]} 模型连接中断。可用 --resume 继续。')
        log.append(dict(trace=tr, before=before, after=session.state(), elapsed_ms=elapsed, read=session.tv.read))
    return log


def collect(episodes, catalog, args):
    profile = InputProfile(args.observation, args.history)
    create = factory(args.strategy, args.adapter)
    first = create()
    config = inference.config(args, first)
    config["catalog_id"] = catalog_id(catalog)
    path = args.out_dir / "raw.jsonl"
    known = set()
    if path.exists():
        if not args.resume:
            raise FileExistsError(f"{path} 已存在，请改用新目录或 --resume")
        by_key = {episode_key(ep): ep for ep in episodes}
        for prev in lines(path):
            key = episode_key(prev)
            ep = by_key.get(key)
            if (prev.get("experiment") != config or prev.get("profile") != asdict(profile)
                    or (ep and any(ep[k] != prev[k] for k in ep)) or key in known):
                raise ValueError(f"{key} 片库、模型、策略、实验配置或场景不一致，请使用新目录")
            known.add(key)
    todo = [ep for ep in episodes if episode_key(ep) not in known]
    if not todo:
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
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
            policy = first if i == 1 else create()
            if (policy.name, policy.protocol) != (config["strategy"], config["protocol"]):
                raise ValueError("同一次采集不能混用不同策略或协议")
            log = conversation(ep, device, agent, profile, policy)
            count = sum(t["trace"]["model_calls"] for t in log)
            calls += count
            record = dict(ep, model=agent.model, initial=device.state(), profile=asdict(profile),
                          strategy=policy.name, protocol=policy.protocol, experiment=config,
                          model_calls=count, turns=log)
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            print(f'{i}/{len(todo)} {ep["case"]["id"]} × {len(turns(ep["case"]))}', flush=True)
    return calls
