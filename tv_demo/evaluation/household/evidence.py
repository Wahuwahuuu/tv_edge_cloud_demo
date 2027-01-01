"""Extra household measurements. Never change the archived command verdict."""
from __future__ import annotations

from .judge import answered


def _cost(rec):
    tr = rec["trace"]
    requests = rec.get("inference")
    if requests is None:
        # Old captures measured planner completions only. Never guess token counts.
        return dict(calls=len(tr.get("attempts", [])) or 1, prompt_tokens=None,
                    completion_tokens=tr.get("tokens"), request_ms=tr.get("ms"), elapsed_ms=None)

    def total(field):
        values = [req.get(field) for req in requests]
        return None if None in values else round(sum(values), 2)

    return dict(calls=len(requests), prompt_tokens=total("prompt_tokens"),
                completion_tokens=total("completion_tokens"), request_ms=total("ms"),
                elapsed_ms=rec["elapsed_ms"], steps=[c["step"] for c in requests])


def _branch(tr, scope):
    if scope == "tv":
        return "tv"
    if tr.get("info"):
        return tr["info"].get("kind", "unknown")
    if tr.get("plan") or tr.get("tool") or (tr.get("route") and tr.get("stage") != "information"):
        return "tv"
    return "unknown"


def _fact(goal, rec, catalog, verdict):
    """A fluent answer or a matching numeral alone is never enough."""
    if "status" not in goal:
        return None
    tr = rec["trace"]
    before = rec["before"]
    if before != rec["after"] or verdict["write_call"] or verdict["ui"]:
        return "side_effect"
    tool = tr.get("tool") or {}
    read = rec.get("read") or {}
    if tr["result"] == "done" and tr["stage"] == "device" and tool.get("name") == "status":
        if "scope" not in tr and "read" not in rec and "inference" not in rec:
            # Pre-instrumentation TV traces prove a status invocation, but have no read log.
            return "legacy_status" if verdict["passed"] else "wrong_value"
        args = tool["args"]
        if (read.get("path") != "status" or read.get("field") != args.get("field", "")
                or read.get("channel") != args.get("channel", "")):
            return "no_read"
        matches = verdict["passed"]
        if not matches and args.get("field") not in (goal["status"].get("field"), "电视", "节目", "播放"):
            return "wrong_source"
    elif (tr["result"] == "answer" and tr["stage"] == "information" and not tool
          and tr.get("info", {}).get("kind") == "timer"):
        if read.get("path") != "timer_status":
            return "no_read"
        if goal != {"status": {"field": "定时关机"}}:
            return "wrong_source"
        matches = ("sleep_at" in read and read["sleep_at"] == before["sleep_at"]
                   and answered(goal["status"], before, tr["reply"], catalog))
    else:
        return "no_read"
    return "verified" if matches and read.get("value") == tr["reply"] else "wrong_value"


def extend(result, rec, scope, goal, kind, catalog):
    """Routing is evaluated against the labelled task, never the action actually taken."""
    tr = rec["trace"]
    branch = _branch(tr, scope)
    expected = None
    if scope == "auto" and kind in ("action", "status"):
        expected = ["tv"]
        if goal == {"status": {"field": "定时关机"}}:
            expected.append("timer")
    fact = _fact(goal, rec, catalog, result)
    completed = result["passed"] if fact is None else fact in ("verified", "legacy_status")
    if kind == "ask":
        # Asking for a weather city doesn't clarify a missing TV argument.
        completed = completed and (tr.get("tool") or {}).get("name") == "ask"
    result["model"] = _cost(rec)
    if tr.get("plan") is not None:
        result["model"]["valid_plan"] = True
    elif tr["result"] == "invalid" and branch == "tv":
        result["model"]["valid_plan"] = False
    else:
        result["model"]["valid_plan"] = None
    result["calls"] = result["model"]["calls"]
    result["decision"] = dict(scope=scope, route=tr.get("route"), branch=branch, expected=expected,
                              route_ok=branch in expected if expected else None, fact=fact,
                              read=rec.get("read"), completed=completed)
    should_off = {"power_control": {"action": "off"}} in goal.get("steps", [goal])
    result["device"] = dict(receipt=tr.get("receipt"), changes=tr.get("changes", {}),
                            write_call=result["write_call"], wrote=result["wrote"], changed=result["changed"],
                            unexpected_off=not should_off and rec["before"]["power"] == "ON"
                            and rec["after"]["power"] == "OFF")
