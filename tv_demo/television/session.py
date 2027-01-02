"""One environment for the running TV, remotes, model adapters and evaluation."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
import json
import threading

from .agent import LocalAgent, ModelClient
from .observation import InputProfile, observe
from .policies import BUILTINS, CatalogView, Request, Services, WeatherView, decide, factory
from .receipt import receipt
from .tools import BadArguments, Command, PICTURE, Unavailable, Unsupported, catalogue
from .trajectory import Snapshot, replay
from .weather import Offline, Weather


class TVEnvironment:
    def __init__(self, tv, agent=None, profile=InputProfile(), *, policy=None, weather=None, event_limit=None):
        self.tv = tv
        self.agent = agent if agent is not None else LocalAgent(None)
        self.policy = policy if policy is not None else factory("app")()
        self.external = self.policy if self.policy.name not in BUILTINS else None
        self._weather = weather if weather is not None else Weather()
        self.lock = threading.RLock()
        self.pending = threading.Lock()
        self.events = deque(maxlen=event_limit)
        self.profile = profile
        self._stream = None

    @property
    def user_history(self):
        with self.lock:
            return [e["query"] for e in reversed(self.events) if e["source"] == "model"]

    @staticmethod
    def tools():
        return catalogue()

    def settings(self):
        return dict(asdict(self.profile), strategy=self.policy.name, protocol=self.policy.protocol,
                    external=self.external.name if self.external else None)

    def configure(self, body):
        with self.lock:
            if not body or set(body) - {"observation", "history", "strategy"}:
                raise BadArguments("请输入助手策略、观测方式或历史设置")
            changes = dict(body)
            strategy = changes.pop("strategy", self.policy.name)
            profile = replace(self.profile, **changes)
            if not isinstance(strategy, str):
                raise BadArguments("未知助手策略")
            if strategy != self.policy.name:
                if self.pending.locked():
                    raise Unavailable("请等本次操作完成后再切换助手策略")
                self.policy = (self.external if self.external and self.external.name == strategy
                               else factory(strategy)())
            self.profile = profile
            self._record("profile", dict(asdict(profile), strategy=strategy))
            return self.settings()

    def observe(self, view="full"):
        with self.lock:
            state = self.state()
            return observe(self.tv.catalog, dict(state, focus=self.tv.focus_id(state)), view)

    def weather(self, body):
        """City search and preference changes require explicit UI actions."""
        if set(body) == {"city"}:
            if not self.state()["wifi_enabled"]:
                raise Offline("电视网络已关闭，联网后才能查找城市")
            return {"cities": self._weather.cities(body["city"])}
        if set(body) != {"default"}:
            raise BadArguments("请选择天气城市")
        with self.lock:
            key = body["default"]
            self.tv.weather_place = None if key is None else self._weather.select(key)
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
            s["profile"] = self.settings()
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
        trace.setdefault("model_calls", 0)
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

    def _converse(self, body):
        if set(body) - {"text", "playhead", "focus", "weather_id", "weather_followup"}:
            raise BadArguments("未知助手参数，请在开发者模式选择策略")
        if "weather_id" in body and type(body["weather_id"]) is not int:
            raise BadArguments("未知天气城市")
        query = body.get("text", "")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 500:
            raise Unavailable("请输入 1 至 500 字的电视指令")
        with self.lock:
            if "playhead" in body:
                self.checkpoint(body["playhead"], save=False)
            if "focus" in body:
                self.focus({"id": body["focus"]})
            self.tick()
            before = self._state(True)
            focus = before["focus"]
            preferred = deepcopy(self.tv.weather_place)
            state = deepcopy(before)
            state["weather_city"] = deepcopy(preferred)
            policy = self.policy
            weather = WeatherView(self._weather.select, self._weather.recent, self._weather.forecast)
            request = Request(
                query=query, state=state, events=deepcopy(tuple(reversed(self.events))),
                tools=self.tools(), catalog=CatalogView.from_catalog(self.tv.catalog),
                services=Services(self.tv.clock, self._timer_status, weather),
                agent=ModelClient(self.agent), profile=self.profile,
                weather_id=body.get("weather_id"), weather_followup=body.get("weather_followup") is True)

        # Do not hold the device lock during inference. Remote, timer and player
        # actions must be able to invalidate a pending proposal.
        decision = decide(policy, request)
        trace = decision.trace()
        trace.update(source="model", model=request.agent.model, query=query,
                     focus=focus, profile=asdict(request.profile),
                     initial={k: before[k] for k in ("power", "page", "channel", "volume", "brightness",
                              "muted", "wifi_enabled", "playing", "sleep_at", *PICTURE)})
        trace.setdefault("input_history", [])
        trace.setdefault("observation", "")
        with self.lock:
            current = self.state()
            command = decision.command
            if command is None:
                trace["stage"] = decision.details.get("stage", "information")
                if (trace["stage"] == "information" and
                        (before["power"] != current["power"] or
                         ("weather_id" not in body and preferred != self.tv.weather_place))):
                    trace.update(stage="state", failure="stale")
                    return self._log(trace, current, "stale", "电视状态已变化，请再试一次")
                return self._log(trace, current, decision.result, decision.answer)
            if (before["rev"] != current["rev"] or
                    before["playing"].get("id") != current["playing"].get("id")):
                trace["stage"] = "state"
                return self._log(trace, current, "stale", "电视已变化，之前的指令未执行")
            if (command.name in ("favorite", "watch") and isinstance(command.args, dict)
                    and "series" not in command.args and focus != self.tv.focus_id(current)):
                trace["stage"] = "state"
                return self._log(trace, current, "stale", "选中的影片已变化，请重新选择")
            trace.update(stage="device", tool=asdict(command))
            try:
                reply = self.tv.apply(command)  # validates every path against tools.py
            except Unavailable as exc:
                if isinstance(exc, (BadArguments, Unsupported)):
                    trace["stage"] = "arguments"
                trace["failure"] = exc.code
                return self._log(trace, current, "blocked", "未执行 · " + str(exc))
            result = command.name if command.name in ("ask", "hold") else "done"
            return self._log(trace, current, result, reply)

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
