"""One environment for the running TV, remotes, model adapters and evaluation."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import json
import threading
from uuid import uuid4

from . import model_tools
from .agent import GUARDED, PURE, InvalidPlan, LocalAgent, ModelUnavailable, authorize, resolve
from .assistant import Assistant
from .observation import InputProfile, observe, render
from .receipt import receipt
from .tools import BadArguments, Command, PICTURE, TOOLS, Unavailable, Unsupported, catalogue
from .trajectory import Snapshot, replay
from .weather import Offline


@dataclass(frozen=True)
class ModelAdapter:
    """Translate one legacy menu. No device or conversation lives here."""
    mode: str

    def propose(self, agent, query, observation, history, muted, context):
        if self.mode == GUARDED and context != history:
            return agent.propose(query, observation, history, muted, self.mode, rule_context=context)
        return agent.propose(query, observation, history, muted, self.mode)

    def bind(self, plan, catalog, focus):
        bind = model_tools.resolve if self.mode == PURE else resolve
        command = bind(plan, catalog, focus)
        if command.name not in TOOLS or not TOOLS[command.name].legacy:
            raise Unsupported("当前助手工具菜单不支持此操作")
        return command

    def review(self, command, query, history, tv):
        if self.mode == GUARDED:
            authorize(command, query, history, tv.tv.get_previous_channel(), tv.catalog)


ADAPTERS = {mode: ModelAdapter(mode) for mode in (PURE, GUARDED)}


class TVEnvironment:
    def __init__(self, tv, agent=None, profile=InputProfile(), *, adapters=None, assistant=None):
        self.tv = tv
        self.agent = agent if agent is not None else LocalAgent(None)
        self.assistant = assistant or Assistant()
        # Experiments can replace a planner for one TV without patching a
        # process-wide registry or creating a separate execution path.
        self.adapters = {**ADAPTERS, **(adapters or {})}
        self.lock = threading.RLock()
        self.pending = threading.Lock()
        self.events = deque(maxlen=20)
        self.profile = profile
        self._previews = {}
        self._stream = None

    @property
    def history(self):
        """Compatibility view of the latest exchange, never a model input."""
        with self.lock:
            last = self.events[0] if self.events else None
            if not last or last["source"] != "model":
                return []
            return [{"role": "user", "content": last["query"]},
                    {"role": "assistant", "content": last["reply"]}]

    @property
    def user_history(self):
        with self.lock:
            return [e["query"] for e in reversed(self.events) if e["source"] == "model"]

    @staticmethod
    def tools():
        return catalogue()

    def configure(self, body):
        with self.lock:
            if not body or set(body) - {"observation", "history"}:
                raise BadArguments("请输入观测方式或历史设置")
            self.profile = replace(self.profile, **body)
            self._record("profile", asdict(self.profile))
            return asdict(self.profile)

    def observe(self, view="full"):
        with self.lock:
            return observe(self.tv, self.state(), view)

    def weather(self, body):
        """City search and preference changes require explicit UI actions."""
        if set(body) == {"city"}:
            if not self.state()["wifi_enabled"]:
                raise Offline("电视网络已关闭，联网后才能查找城市")
            return {"cities": self.assistant.weather.cities(body["city"])}
        if set(body) != {"default"}:
            raise BadArguments("请选择天气城市")
        with self.lock:
            key = body["default"]
            self.tv.weather_place = None if key is None else self.assistant.weather.select(key)
            self.tv.save()
            self._record("weather_place", self.tv.weather_place)
            return {"state": self.state(guide=True)}

    def focus(self, body):
        """The browser supplies a catalogue id, never a title inferred from text."""
        with self.lock:
            s = self.state()
            if body.get("rev", s["rev"]) != s["rev"]:
                return {"ok": False, "focus": self.tv.focus_id(s)}
            key = body.get("id")
            if not isinstance(key, str) or (key and key not in self.tv.catalog.items):
                raise BadArguments("当前影片标识无效")
            if not s["playing"]["mode"] and s["power"] == "ON" and key != self.tv.focus:
                self.tv.focus = key
                self._record("focus", {"id": key})
            return {"ok": True, "focus": self.tv.focus_id(s)}

    def state(self, guide=False):
        with self.lock:
            self.tick()
            return self._state(guide)

    def _timer_status(self):
        with self.lock:
            self.tick()
            return self.tv.timer_status()

    def _state(self, guide):
        s = self.tv.state()
        if guide:
            s["guide"] = self.tv.catalog.guide(s["time"])
            s["library_size"] = len(self.tv.catalog.items)
            s["focus"] = self.tv.focus_id(s)
            s["profile"] = asdict(self.profile)
            place = self.tv.weather_place
            s["weather_city"] = {k: place[k] for k in ("name", "region")} if place else None
        return s

    def tick(self):
        """The server owns the sleep clock, including when there are no UI polls."""
        with self.lock:
            if self.tv.sleep_at is None or self.tv.clock() < self.tv.sleep_at:
                return
            before = self.tv.state()
            command = Command("power_control", {"action": "off"})
            self.tv.apply(command)
            self._log({"source": "timer", "tool": asdict(command)}, before, "done", "定时结束，电视已关机")

    def library(self, discover=False):
        with self.lock:
            count = self.tv.catalog.discover() if discover else 0
            return {"programmes": self.tv.catalog.public(), "app": "tv-local",
                    "picture": PICTURE, "genre_aliases": self.tv.catalog.genre_labels.copy(),
                    "stations": [dict(s.public(), aliases=self.tv.catalog.channel_names.aliases[s.id])
                                 for s in self.tv.catalog.stations],
                    "model": self.agent.model, "added": count}

    def signal(self, body):
        with self.lock:
            self.tick()
            if not self.tv.receive(body):
                return {"ok": False}
            self._record("signal", body)
            state = self.tv.state()
            serial = self.tv.tune_serial if self.tv.mode == "broadcast" else self.tv.media_serial
            result = {"ok": True, "serial": serial, "resolution": self.tv.resolution}
            for entry in self.events:
                change = entry["changes"].get("playing")
                if change and change[1].get("serial") == serial:
                    entry["reception"] = {**state["playing"], "signal": self.tv.signal,
                                          "resolution": self.tv.resolution}
                    if self.tv.mode != "vod":
                        entry["reception"]["channel"] = state["channel"]
                    frames = body.get("frames")
                    if body["signal"] == "playing" and type(frames) is int and frames > 0:
                        entry["reception"]["presented_frames"] = frames
                    entry["receipt"] = receipt(entry)
                    result["receipt"] = entry["receipt"]
                    result["reception"] = entry["reception"]
                    break
            return {**result, "state": self.state(guide=True)}

    def checkpoint(self, body, save=True):
        with self.lock:
            ok = self.tv.checkpoint(body.get("serial"), body.get("id"), body.get("position"))
            if ok:
                self._record("checkpoint", body)
            if ok and save:
                self.tv.save()
            return ok

    def _log(self, trace, before, result, reply, preview=None):
        s = self._state(True)
        trace.update(at=s["time"], result=result, reply=reply, rev=s["rev"])
        fields = ("channel", "volume", "brightness", "muted", "power", "wifi_enabled", "page", "keyword",
                  "favorites", "saved_stations", "sleep_at", *PICTURE)
        trace["changes"] = {key: [before[key], s[key]] for key in fields if before[key] != s[key]}
        if before["playing"]["serial"] != s["playing"]["serial"]:
            trace["changes"]["playing"] = [before["playing"], s["playing"]]
        trace["receipt"] = receipt(trace)
        # Reproduce when the action started. Saving preferences and generating
        # the reply may take time, but must not move a timer or a playhead.
        self._record("trace", trace, at=before["time"])
        if len(self.events) == self.events.maxlen:
            self._previews.pop(self.events[-1].get("comparison_id"), None)
        if preview is not None:
            key = uuid4().hex
            trace["comparison_id"] = key
            self._previews[key] = preview
        self.events.appendleft(trace)
        return {"state": s, "trace": trace, "reply": reply, "receipt": trace["receipt"],
                "ok": result in ("done", "ask", "hold", "answer")}

    def remote(self, body):
        with self.lock:
            args = body.get("args", {})
            if not isinstance(body.get("name"), str) or not isinstance(args, dict):
                raise BadArguments("遥控器参数不完整")
            command = Command(body["name"], args)
            if "playhead" in body:
                self.checkpoint(body["playhead"], save=False)
            before = self.state()
            if command.name == "ended":
                current = before["playing"]
                if args.get("serial") != current["serial"] or current["mode"] != "vod":
                    return {"state": self.state(True), "ok": True, "reply": ""}
                self.tv.resume.pop(current["id"], None)
                self.tv.offset = 0
                self.tv.anchor = self.tv.clock()
                command = Command("navigate", {"page": before["browse_page"], "keyword": before["keyword"]})
            trace = {"source": "remote", "stage": "device", "tool": asdict(command)}
            if body["name"] == "ended":
                trace["ended"] = True
            try:
                reply = self.tv.apply(command)
            except Unavailable as exc:
                trace["failure"] = exc.code
                self._log(trace, before, "blocked", "未执行 · " + str(exc))
                raise
            result = command.name if command.name in ("ask", "hold") else "done"
            return self._log(trace, before, result, reply)

    def converse(self, body):
        if not self.pending.acquire(blocking=False):
            raise Unavailable("上一条指令仍在处理")
        try:
            return self._converse(body)
        finally:
            self.pending.release()

    def compare(self, body):
        """By default flip only the review on the already bound command.

        An explicit replan retains the original two-planner comparison. Neither
        preview is allowed to consume the other one's clock or random state.
        """
        key = body.get("comparison_id")
        kind = body.get("kind", "audit")
        if kind not in ("audit", "replan"):
            raise Unavailable("请选择同一动作对比或换模式重新推理")
        cache = "comparison" if kind == "audit" else "replan"
        if not self.pending.acquire(blocking=False):
            raise Unavailable("上一条指令仍在处理")
        try:
            with self.lock:
                entry = next((e for e in self.events if key and e.get("comparison_id") == key), None)
                if not entry or entry.get("result") == "stale":
                    raise Unavailable("这条操作记录已失效")
                if cache in entry:
                    return {"comparison": entry[cache]}
                saved, profile, context = self._previews[key]
                device = saved.preview_at(saved.clock())
                mode = GUARDED if entry["mode"] == PURE else PURE
            trial = TVEnvironment(device, self.agent, profile, adapters=self.adapters)
            if kind == "audit":
                result = trial._replay(entry, mode, context)
            else:
                result = trial._converse({"text": entry["query"], "focus": entry["focus"], "mode": mode},
                                         preview_only=True, context=context)["trace"]
                result["kind"] = "replan"
            if result["result"] != "offline":
                with self.lock:
                    entry[cache] = result
            return {"comparison": result}
        finally:
            self.pending.release()

    def _replay(self, entry, mode, history):
        """No model call, argument rebinding, live player or preference writes."""
        trace = {k: entry[k] for k in ("source", "model", "id", "query", "observation", "focus",
                                         "initial", "plan", "raw", "order", "tool", "stage",
                                         "profile", "input_history") if k in entry}
        trace.update(kind="audit", preview=True, model_calls=0, source_mode=entry["mode"],
                     mode=mode, review_enabled=mode == GUARDED)
        before = self.state()
        if "tool" in entry:
            status, reply = self._execute(Command(**entry["tool"]), trace, history)
        else:
            # Format and binding failures happen before the optional check.
            status, reply = entry["result"], entry["reply"]
            if "failure" in entry:
                trace["failure"] = entry["failure"]
        return self._log(trace, before, status, reply)["trace"]

    def _execute(self, command, trace, history):
        try:
            trace["stage"] = "rules"
            self.adapters[trace["mode"]].review(command, trace["query"], history, self.tv)
            trace["stage"] = "device"
            result = command.name if command.name in ("ask", "hold") else "done"
            return result, self.tv.apply(command)
        except Unavailable as exc:
            if trace["stage"] == "device":
                trace["failure"] = exc.code
            return "blocked", "未执行 · " + str(exc)

    def _converse(self, body, *, preview_only=False, context=None):
        mode = body.get("mode", PURE)
        # Legacy evaluations and old API clients keep their original TV-only menu.
        scope = body.get("scope", "tv")
        if scope not in ("tv", "auto") or ("weather_id" in body and
                (scope != "auto" or type(body["weather_id"]) is not int)):
            raise BadArguments("未知助手范围或天气城市")
        if mode not in (PURE, GUARDED):
            raise Unavailable("未知助手模式，请选择 pure 或 guarded")
        query = body.get("text", "")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 500:
            raise Unavailable("请输入 1 至 500 字的电视指令")
        query = query.strip()
        adapter = self.adapters[mode]
        with self.lock:
            if "playhead" in body:
                self.checkpoint(body["playhead"], save=False)
            if "focus" in body:
                self.focus({"id": body["focus"]})
            before = self.state()
            profile = self.profile
            preferred = self.tv.weather_place
            previous = None
            if body.get("weather_followup") is True and self.events and profile.history != "none":
                last = self.events[0]
                if (last.get("mode") == mode and last.get("result") == "answer"
                        and last.get("info", {}).get("forecast")):
                    previous = last["info"]
            observation = render(profile.observation, observe(self.tv, before, profile.observation))
            playing = before["playing"]
            focus = self.tv.focus_id(before)
            if context is None:
                context = profile.context(self.events[0] if self.events else None, mode)
            history = profile.messages(context)
            preview = None if preview_only else (self.tv.preview_at(before["time"]), profile, context)
        trace = {"source": "model", "model": self.agent.model, "mode": mode, "preview": preview_only,
                 "query": query, "observation": observation, "focus": focus,
                 "input_history": history, "profile": asdict(profile),
                 "initial": {k: before[k] for k in ("power", "page", "channel", "volume", "brightness",
                                                   "muted", "wifi_enabled", "playing", "sleep_at", *PICTURE)}}
        try:
            if scope == "auto":
                answer = self.assistant.respond(self.agent, trace, self.state, self.tv.clock, self._timer_status,
                                                preferred, body.get("weather_id"), previous)
                if answer is not None:
                    with self.lock:
                        now = self.state()
                        if before["power"] != now["power"] or (
                                "weather_id" not in body and trace["info"]["kind"] == "weather"
                                and preferred != self.tv.weather_place):
                            trace.update(stage="state", failure="stale")
                            return self._log(trace, now, "stale", "电视状态已变化，请再试一次")
                        return self._log(trace, now, *answer)
            trace.update(adapter.propose(self.agent, query, observation, history, before["muted"], context))
        except InvalidPlan as exc:
            trace.update(stage="format", raw=exc.raw)
            with self.lock:
                return self._log(trace, self.state(), "invalid", str(exc),
                                 preview if scope == "tv" or (trace.get("route") and not trace.get("info")) else None)
        except ModelUnavailable as exc:
            trace["stage"] = "connection"
            with self.lock:
                return self._log(trace, self.state(), "offline", str(exc))
        with self.lock:
            current = self.state()
            if before["rev"] != current["rev"] or playing.get("id") != current["playing"].get("id"):
                trace["stage"] = "state"
                return self._log(trace, self.state(), "stale", "电视已变化，之前的指令未执行")
            try:
                trace["stage"] = "arguments"
                command = adapter.bind(trace["plan"], self.tv.catalog, focus)
            except Unavailable as exc:
                if isinstance(exc, Unsupported):
                    trace["failure"] = exc.code
                status, reply = "blocked", "未执行 · " + str(exc)
            else:
                trace["tool"] = asdict(command)
                if command.name in ("watch", "favorite") and focus != self.tv.focus_id(current):
                    trace["stage"] = "state"
                    return self._log(trace, current, "stale", "选中的影片已变化，请重新选择")
                status, reply = self._execute(command, trace, context)
            return self._log(trace, current, status, reply, preview)

    def snapshot(self):
        with self.lock:
            self.tick()
            return Snapshot.capture(self)

    def reset(self, snapshot=None):
        """Reset in place without replacing the live TV or writing preferences."""
        with self.lock:
            if self.pending.locked() or self._stream is not None:
                raise Unavailable("请在推理或录制结束后重置")
            if snapshot is None:
                fresh = type(self.tv)(self.tv.catalog, clock=self.tv.clock)
                snapshot = TVEnvironment(fresh, profile=self.profile).snapshot()
            self.tv.restore(snapshot.tv)
            self.profile = snapshot.profile
            self.events.clear()
            self.events.extend(snapshot.events())
            self._previews.clear()
            return self.state()

    @contextmanager
    def record(self, stream):
        """Opt-in JSONL for this interval only. The caller owns the stream."""
        with self.lock:
            if self._stream is not None or self.pending.locked():
                raise Unavailable("请在推理或录制结束后开始录制")
            start = self.snapshot()
            self._stream = stream
        try:
            yield start
        finally:
            with self.lock:
                self._stream = None

    @classmethod
    def replay(cls, snapshot, lines):
        return replay(cls, snapshot, lines)

    def _record(self, kind, data, *, at=None):
        if self._stream is not None:
            when = self.tv.clock() if at is None else at
            self._stream.write(json.dumps({"at": when, kind: data}, ensure_ascii=False) + "\n")


# Existing callers and archived evaluation entry points use this name.
Session = TVEnvironment
