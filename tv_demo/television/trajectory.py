"""Short, in-memory starting point plus an optional stream of actual events."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json

from .tools import Command


@dataclass(frozen=True)
class Snapshot:
    tv: object
    profile: object
    _events: tuple

    @classmethod
    def capture(cls, env):
        entries = tuple(env.events)
        return cls(env.tv.preview_at(env.tv.clock()), env.profile, deepcopy(entries))

    def events(self):
        return deepcopy(self._events)


def replay(environment, snapshot, lines):
    """Replay bound commands or household trace rows, never prompts or live URLs."""
    tv = snapshot.tv.preview_at(snapshot.tv.clock())
    trial = environment(tv, profile=snapshot.profile)
    trial.events.extend(snapshot.events())
    for line in lines:
        row = json.loads(line) if isinstance(line, str) else line
        trace = row.get("trace", row)
        at = row.get("at", trace.get("at"))
        if not isinstance(at, (float, int)) or at < tv.clock():
            raise ValueError("轨迹缺少时间或时间倒退")
        tv.clock = lambda at=at: at
        if "profile" in row and "source" not in row:
            # Replaying a recording must never load the policy or run Python from it.
            profile = {k: v for k, v in row["profile"].items() if k in ("history", "observation")}
            if profile:
                trial.configure(profile)
        elif "weather_place" in row and "source" not in row:
            tv.weather_place = row["weather_place"]
        elif "focus" in row and "source" not in row:
            trial.focus(row["focus"])
        elif "checkpoint" in row:
            if not trial.checkpoint(row["checkpoint"]):
                raise ValueError("播放进度与当前影片不一致")
        elif "signal" in row:
            if not trial.signal(row["signal"])["ok"]:
                raise ValueError("解码回执与当前节目不一致")
        else:
            if trace["source"] == "timer":
                trial.tick()
                continue
            if ("before" in row or "source" in row) and trace.get("focus") is not None and not tv.mode:
                trial.focus({"id": trace["focus"]})
            before = trial.state()
            if "before" in row and before != row["before"]:
                raise ValueError("回放初态与记录不同")
            event = {k: v for k, v in trace.items() if k not in ("reception", "receipt", "changes")}
            event.update(preview=True, model_calls=0, inference=[])
            status, reply = trace["result"], trace["reply"]
            if status in ("done", "ask", "hold") and trace.get("tool"):
                if trace.get("ended"):
                    trial.remote({"name": "ended", "args": {"serial": tv.media_serial}})
                    continue
                reply = tv.apply(Command(**trace["tool"]))
            trial._log(event, before, status, reply)
            if "after" in row and trial.state() != row["after"]:
                raise ValueError("轨迹回放与记录的设备状态不同")
    return trial
