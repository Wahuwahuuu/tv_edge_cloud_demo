"""Re-score recorded turns without model access or a shared preference file."""
from __future__ import annotations

from tv_demo.evaluation.library import catalog_id
from tv_demo.television.device import Unavailable
from tv_demo.television.session import TVEnvironment
from .evidence import extend
from .judge import assess, kind_of, reference
from .scenarios import episode_key, fixture, lines, turns


def prepare(episodes, catalog):
    """Check every required fixture and executable target before paying for inference."""
    refs = {}
    for ep in episodes:
        key = episode_key(ep)
        try:
            refs[key] = reference(ep, catalog)
        except (Unavailable, ValueError, KeyError) as exc:
            if ep["part"] == "held_out":
                raise ValueError(f'{key} 无法完成参考步骤，请核对初态、节目目录与目标前提') from exc
            raise ValueError(f"{key} 设备直调失败，请检查用例与本机媒体目录。{exc}") from exc
    return refs


def recordings(episodes, root):
    wanted = {episode_key(ep) for ep in episodes}
    found = {}
    for part in dict.fromkeys(ep["part"] for ep in episodes):
        for record in lines(root / part / "raw.jsonl"):
            key = episode_key(record)
            if key in wanted:
                if key in found:
                    raise ValueError(f"重复采集 {key}")
                found[key] = record
    if wanted - found.keys():
        raise ValueError(f"缺少 {len(wanted-found.keys())} 个场景，例如 {min(wanted-found.keys())}")
    first = next(iter(found.values()))
    for row in found.values():
        if not isinstance(row.get("turns"), list) or not row.get("experiment", {}).get("catalog_id"):
            raise ValueError("缺少策略轨迹或片库标识，请重新采集")
        if any(row.get(k) != first.get(k) for k in ("experiment", "profile", "model", "strategy", "protocol")):
            raise ValueError("同一批次混入不同策略、协议或实验配置")
    return found


def check_capture(ep, record, catalog, *, verify_device=False):
    key = episode_key(ep)
    device = fixture(catalog, ep["scene"])
    if any(record.get(k) != v for k, v in ep.items()) or record.get("initial") != device.state():
        raise ValueError(f"{key} 用例、初态或本机片库与采集时不同")
    script = turns(ep["case"])
    stream = record["turns"]
    if record["model_calls"] != sum(len(r["trace"]["inference"]) for r in stream):
        raise ValueError(f"{key} 推理次数与记录不符")
    if len(stream) != len(script):
        raise ValueError(f"{key} 轮次不完整")
    last = record["initial"]
    for req, rec in zip(script, stream):
        tr = rec["trace"]
        wait = req.get("wait", 0)
        if (any(tr[k] != record[k] for k in ("strategy", "model", "protocol", "profile"))
                or tr["model_calls"] != len(tr["inference"]) or tr["query"] != req["text"] or
                rec["before"]["time"] != last["time"] + wait or (not wait and rec["before"] != last)):
            raise ValueError(f"{key} 发言或状态不连续")
        last = rec["after"]
    if verify_device:
        try:
            TVEnvironment.replay(TVEnvironment(device).snapshot(), stream)
        except ValueError as exc:
            raise ValueError(f"{key} 设备回放失败，{exc}") from exc
    return stream


def score(episodes, catalog, refs, root=None, *, verify_device=False, raw=None):
    if raw is None:
        raw = recordings(episodes, root) if root else {}
    library = catalog_id(catalog)
    if any(r["experiment"].get("catalog_id") != library for r in raw.values()):
        raise ValueError("回放片库与采集时不一致，请使用同一片库重新采集")
    rows = []
    for ep in episodes:
        case, key = ep["case"], episode_key(ep)
        record = raw.get(key)
        if record:
            stream = check_capture(ep, record, catalog, verify_device=verify_device)
        script = turns(case)
        for i, (turn, ref) in enumerate(zip(script, refs[key])):
            goal = turn["goal"]
            row = {k: case[k] for k in ("id", "group", "source", "style")}
            row.update(catalog_id=library, part=ep["part"], start=ep["start"], pair=case.get("pair", ""), turn=i+1,
                       length=len(script), wait=turn.get("wait", 0), text=turn["text"], goal=goal,
                       kind=kind_of(case, goal), device=ref["device"], evaluation=None)
            if record:
                rec = stream[i]
                tr = rec["trace"]
                result = assess(goal, rec, catalog, ref["target"])
                result.update({k: tr.get(k) for k in ("plan", "tool", "stage", "result", "reply",
                                                     "ms", "changes", "focus")})
                for field in ("receipt", "input_history", "profile"):
                    if field in tr:
                        result[field] = tr[field]
                if tr["result"] == "invalid":
                    result["invalid_output"] = tr.get("raw")
                result["observation"] = tr["observation"]
                before = rec["before"]
                result["state_before"] = {k: before[k] for k in ("power", "volume", "brightness", "muted",
                                                                "wifi_enabled", "sleep_at", "channel", "playing")}
                extend(result, rec, goal, row["kind"], catalog)
                row["evaluation"] = result
            rows.append(row)
    model = next(iter(raw.values()))["model"] if raw else None
    return rows, model
