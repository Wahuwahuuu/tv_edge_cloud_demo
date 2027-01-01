"""One environment for the running TV, remotes, model adapters and evaluation."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import json
import threading

from . import model_tools
from .agent import PURE, InvalidPlan, LocalAgent, ModelUnavailable
from .assistant import Assistant, plan_series
from .observation import InputProfile, observe, render
from .receipt import receipt
from .tools import BadArguments, Command, PICTURE, TOOLS, Unavailable, Unsupported, catalogue
from .trajectory import Snapshot, replay
from .weather import Offline


@dataclass(frozen=True)
class ModelAdapter:
    """Single model contract. Experiments can replace it on a private environment."""
    mode: str = PURE

    def propose(self, agent, query, observation, history, muted, context):
        return agent.propose(query, observation, history)

    def episode_plan(self, agent, query, titles, trace):
        return plan_series(agent, query, titles, trace)

    def bind(self, plan, catalog, focus):
        command = model_tools.resolve(plan, catalog, focus)
        if command.name not in TOOLS or not TOOLS[command.name].legacy:
            raise Unsupported("当前助手工具菜单不支持此操作")
        return command


class TVEnvironment:
    def __init__(self, tv, agent=None, profile=InputProfile(), *, adapters=None, assistant=None):
        self.tv = tv
        self.agent = agent if agent is not None else LocalAgent(None)
        self.assistant = assistant or Assistant()
        if adapters is not None and (not isinstance(adapters, dict) or set(adapters) - {PURE}):
            raise BadArguments("实验适配器只能替换 pure")
        self.adapter = (adapters or {}).get(PURE, ModelAdapter())
        self.lock = threading.RLock()
        self.pending = threading.Lock()
        self.events = deque(maxlen=20)
        self.profile = profile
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
            s["library_version"] = self.tv.catalog.version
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
            if count and self.tv.favorites:
                # An earlier episode may become the representative of a saved show.
                cards = self.tv.favorite_cards(self.tv.favorites)
                if cards != self.tv.favorites:
                    self.tv.favorites = cards
                    self.tv.revision += 1
                    self.tv.save()
            return {"programmes": self.tv.catalog.public(), "app": "tv-local",
                    "series": self.tv.catalog.series, "library_version": self.tv.catalog.version,
                    "personal": self.tv.catalog.personal,
                    "picture": PICTURE, "genre_aliases": self.tv.catalog.genre_labels.copy(),
                    "stations": [dict(s.public(), aliases=self.tv.catalog.channel_aliases[s.id])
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

    def _log(self, trace, before, result, reply):
        if result == "done" and trace.get("tool", {}).get("name") == "search_library":
            trace["matches"] = reply
            terms = trace["tool"]["args"]
            term = " · ".join(terms[k] for k in ("genre", "keyword") if k in terms)
            if reply:
                names = "、".join(f"《{row['title']}》" for row in reply[:6])
                reply = f"找到 {len(reply)} 部，有{names}等。" if len(reply) > 6 else f"片库里有{names}。"
            else:
                reply = f"片库里没找到「{term}」。" if term else "片库里暂时没有影片。"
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
                if (type(args.get("serial")) is not int or args.get("serial") != current["serial"]
                        or current["mode"] != "vod" or args.get("id", current["id"]) != current["id"]):
                    return {"state": self.state(True), "ok": True, "reply": ""}
                self.tv.resume.pop(current["id"], None)
                self.tv.offset = 0
                self.tv.anchor = self.tv.clock()
                following = self.tv.catalog.neighbour(current["id"], 1)
                command = (Command("watch", {"id": following, "start_over": True}) if following
                           else Command("navigate", {"page": before["browse_page"], "keyword": before["keyword"]}))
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

    def _execute(self, command, trace, history):
        try:
            review = getattr(self.adapter, "review", None)
            if review is not None:  # Only an explicitly injected experiment can provide this hook.
                trace["stage"] = "review"
                review(command, trace["query"], history, self.tv)
            trace["stage"] = "device"
            result = command.name if command.name in ("ask", "hold") else "done"
            return result, self.tv.apply(command)
        except Unavailable as exc:
            if trace["stage"] == "device":
                trace["failure"] = exc.code
            return "blocked", "未执行 · " + str(exc)

    def _converse(self, body):
        # Legacy evaluations and old API clients keep their original TV-only menu.
        scope = body.get("scope", "tv")
        if scope not in ("tv", "auto") or ("weather_id" in body and
                (scope != "auto" or type(body["weather_id"]) is not int)):
            raise BadArguments("未知助手范围或天气城市")
        if body.get("mode", PURE) != PURE:
            raise BadArguments("电视助手仅支持 pure，请省略 mode")
        query = body.get("text", "")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 500:
            raise Unavailable("请输入 1 至 500 字的电视指令")
        query = query.strip()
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
                if (last.get("result") == "answer"
                        and last.get("info", {}).get("forecast")):
                    previous = last["info"]
            observation = render(profile.observation, observe(self.tv, before, profile.observation))
            playing = before["playing"]
            focus = self.tv.focus_id(before)
            context = profile.context(self.events[0] if self.events else None)
            history = profile.messages(context)
            catalog = self.tv.catalog
            titles = tuple(catalog.items[ids[0]].series for ids in catalog.series.values())
        trace = {"source": "model", "model": self.agent.model, "mode": PURE, "scope": scope,
                 "query": query, "observation": observation, "focus": focus,
                 "input_history": history, "profile": asdict(profile),
                 "initial": {k: before[k] for k in ("power", "page", "channel", "volume", "brightness",
                                                   "muted", "wifi_enabled", "playing", "sleep_at", *PICTURE)}}
        try:
            planner = getattr(self.adapter, "episode_plan", None)
            proposal = None
            if ((titles or catalog.personal_directory is not None) and planner
                    and isinstance(self.agent, LocalAgent) and "weather_id" not in body):
                proposal = planner(self.agent, query, titles, trace)
            if proposal is None and scope == "auto":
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
            if proposal is None:
                proposal = self.adapter.propose(self.agent, query, observation, history, before["muted"], context)
            trace.update(proposal)
        except InvalidPlan as exc:
            trace.update(stage="format", raw=exc.raw)
            with self.lock:
                return self._log(trace, self.state(), "invalid", str(exc))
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
                command = self.adapter.bind(trace["plan"], self.tv.catalog, focus)
            except Unavailable as exc:
                if isinstance(exc, Unsupported):
                    trace["failure"] = exc.code
                status, reply = "blocked", "未执行 · " + str(exc)
            else:
                trace["tool"] = asdict(command)
                # A named series uses its episode history, never the highlighted
                # poster. The revision and playing ID checks above still apply.
                uses_focus = (command.name == "favorite" or
                              (command.name == "watch" and "series" not in command.args))
                if uses_focus and focus != self.tv.focus_id(current):
                    trace["stage"] = "state"
                    return self._log(trace, current, "stale", "选中的影片已变化，请重新选择")
                status, reply = self._execute(command, trace, context)
            return self._log(trace, current, status, reply)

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
