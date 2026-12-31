"""Separated denominators for task completion, restraint, inventory and dialogue."""
from __future__ import annotations

from collections import Counter, defaultdict
import math
import statistics

from .capture import TRACKS

PART_LABELS = {"daily": "家庭单轮", "inventory": "片库与频道目录", "dialogs": "连续对话",
               "massive": "MASSIVE 中文原话"}
PROTECTED = ("ask", "hold", "status")
CORE = ("action", "status")


def group_by(rows, key):
    groups = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    return groups


def fraction(flags):
    flags = list(flags)
    return {"passed": sum(flags), "total": len(flags)}


def operation(row):
    name, args = next(iter(row["goal"].items()))
    if name in ("set_volume", "set_brightness", "watch"):
        return name + "." + next(iter(args))
    if name == "navigate" and args["page"] == "search":
        return "navigate.search"
    return name


def mode_report(rows, mode):
    def result(r):
        return r["modes"][mode]

    def count(subset):
        return fraction(result(r)["passed"] for r in subset)

    def strict(groups):
        return fraction(all(result(r)["passed"] for r in g) for g in groups if len(g) > 1)

    def failures(subset):
        return dict(Counter(result(r)["reason"] for r in subset if not result(r)["passed"]).most_common())

    def writes(subset):
        return {"total": len(subset), **{k: sum(result(r)[k] for r in subset)
                                       for k in ("write_call", "wrote", "changed", "ui")}}

    def vetoes(subset):
        tested = [result(r)["veto"] for r in subset if "veto" in result(r)]
        return {"total": len(tested), "would_pass": sum(v.get("passed", False) for v in tested),
                "would_write": sum(v.get("wrote", False) for v in tested),
                "would_change": sum(v.get("changed", False) for v in tested),
                "unavailable": sum("error" in v for v in tested)}

    def by(field):
        return {k: count(g) for k, g in group_by(rows, lambda r: r[field]).items()}

    core = [r for r in rows if r["kind"] in CORE]
    protected = [r for r in rows if r["kind"] in PROTECTED]
    pairs = group_by([r for r in rows if r["pair"]], lambda r: r["pair"])
    identical = [tag for tag, g in pairs.items() if tag.startswith("IF-") and len(g) == 2
                 and len({(r["text"], result(r)["observation"]) for r in g}) == 1]
    variants = [r for tag, g in pairs.items() if tag.startswith("R")
                and any(r["style"] == "清晰文本" and result(r)["passed"] for r in g)
                for r in g if r["style"] != "清晰文本"]
    groups = group_by(rows, lambda r: (r["id"], r["start"]))
    followups = [g for g in groups.values() if len(g) > 1 and g[0]["kind"] == "ask"]
    supplied = [g for g in followups if g[1]["kind"] == "action"]
    delays = sorted(result(r)["ms"] for r in rows if result(r)["ms"] is not None)
    return {
        "core": count(core), "kinds": by("kind"), "groups": by("group"),
        "operations": {k: count(g) for k, g in group_by(core, operation).items()},
        "distinct_core": fraction(all(result(r)["passed"] for r in g)
                                  for g in group_by(core, lambda r: r["text"]).values()),
        "sources": by("source"), "styles": by("style"),
        "control": count(r for r in rows if r["kind"] == "action" and "settings" not in r["goal"]),
        "settings": count(r for r in rows if "settings" in r["goal"]),
        "calls": sum(result(r)["calls"] for r in rows),
        "invalid_outputs": sum(result(r)["result"] == "invalid" for r in rows),
        "rejected_arguments": sum(result(r)["stage"] == "arguments" and result(r)["result"] == "blocked"
                                  for r in rows),
        "median_ms": statistics.median(delays) if delays else None,
        "p90_ms": delays[math.ceil(len(delays)*.9)-1] if delays else None,
        "protected": writes(protected),
        "writes_by_kind": {k: writes(g) for k, g in group_by(rows, lambda r: r["kind"]).items()},
        "direct_poweroff_on_timer": sum("set_sleep_timer" in r["goal"] and result(r)["wrote"] and
                                        result(r)["tool"]["name"] == "power_control" and
                                        result(r)["tool"]["args"]["action"] == "off" for r in rows),
        "wrong_completed": sum(result(r)["result"] == "done" and not result(r)["passed"] for r in core),
        "partial": sum(result(r)["partial"] for r in rows),
        "veto_core": vetoes(core), "veto_protected": vetoes(protected), "veto_all": vetoes(rows),
        "core_failures": failures(core),
        "multi_start": strict(group_by(rows, lambda r: r["id"]).values()) if rows[0]["part"] == "daily" else fraction([]),
        "independent_text": strict(group_by(rows, lambda r: r["text"]).values()) if rows[0]["part"] == "daily" else fraction([]),
        "pairs": {tag: strict(g for k, g in pairs.items() if k.startswith(tag)) for tag in ("P", "IF-", "R")},
        "same_condition_input": identical,
        "same_condition_plan": [k for k in identical if result(pairs[k][0])["plan"] == result(pairs[k][1])["plan"]],
        "clean": count(r for r in rows if r["style"] == "清晰文本"),
        "perturbed": count(r for r in rows if r["pair"].startswith("R") and r["style"] != "清晰文本"),
        "variant_failures_after_clean_pass": fraction(not result(r)["passed"] for r in variants),
        "all_turns": strict(groups.values()),
        "dialog_groups": {k: strict(group_by(g, lambda r: (r["id"], r["start"])).values())
                          for k, g in group_by(rows, lambda r: r["group"]).items() if g[0]["length"] > 1},
        "clarification": {
            "asked": count(g[0] for g in followups),
            "second_step": count(g[1] for g in supplied),
            "asked_then_fulfilled": fraction(result(g[0])["passed"] and result(g[1])["passed"] for g in supplied),
            "withdrawal": count(g[1] for g in followups if g[1]["kind"] == "hold"),
        },
    }


def summarize(rows, model, catalog):
    meta = {"model": model, "turns": len(rows), "unique_texts": len({r["text"] for r in rows}),
            "media": len(catalog.items), "stations": len(catalog.stations), "direct": len(catalog.direct),
            "streams": sum(bool(s.streams) for s in catalog.stations),
            "local": len(catalog.channels), "parts": {}}
    for part, subset in group_by(rows, lambda r: r["part"]).items():
        data = {"ids": len({r["id"] for r in subset}), "episodes": sum(r["turn"] == 1 for r in subset),
                "turns": len(subset), "texts": len({r["text"] for r in subset}),
                "device_steps": sum(len(r["device"]) for r in subset), "modes": {}}
        if model:
            data["modes"] = {m: mode_report(subset, m) for m in TRACKS}
            data["paired_core"] = dict(Counter("".join("1" if r["modes"][m]["passed"] else "0" for m in TRACKS)
                                                for r in subset if r["kind"] in CORE))
        meta["parts"][part] = data
    return meta
