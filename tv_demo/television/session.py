"""Request coordination. Inference never owns the lock used by the remote."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict
import threading
from uuid import uuid4

from . import model_tools
from .agent import GUARDED, PURE, InvalidPlan, ModelUnavailable, authorize, resolve
from .device import Command, PICTURE, Unavailable


class Session:
    def __init__(self, tv, agent):
        self.tv, self.agent = tv, agent
        self.lock = threading.RLock()
        self.pending = threading.Lock()
        self.events = deque(maxlen=20)
        self.history = []
        self.history_mode = None
        self.asked = False
        self._previews = {}

    def state(self, guide=False):
        with self.lock:
            self.tick()
            s = self.tv.state()
            if guide:
                s["guide"] = self.tv.catalog.guide(s["time"])
                s["library_size"] = len(self.tv.catalog.items)
            return s

    def tick(self):
        """The server owns the sleep clock, including when there are no UI polls."""
        with self.lock:
            if self.tv.sleep_at is None or self.tv.clock() < self.tv.sleep_at:
                return
            before = self.tv.state()
            command = Command("power_control", {"action": "off"})
            self.tv.apply(command)
            self.history, self.history_mode, self.asked = [], None, False
            self._log({"source": "timer", "tool": asdict(command)}, before, "done", "定时结束，电视已关机")

    def library(self, discover=False):
        with self.lock:
            count = self.tv.catalog.discover() if discover else 0
            return {"programmes": self.tv.catalog.public(), "app": "tv-local",
                    "picture": PICTURE, "genre_aliases": self.tv.catalog.genre_labels.copy(),
                    "stations": [s.public() for s in self.tv.catalog.stations],
                    "model": self.agent.model, "added": count}

    def signal(self, body):
        with self.lock:
            self.tick()
            if not self.tv.receive(body):
                return {"ok": False}
            state = self.tv.state()
            for entry in self.events:
                change = entry["changes"].get("playing")
                if change and change[1].get("serial") == self.tv.tune_serial:
                    entry["reception"] = {"channel": state["channel"], **state["playing"]}
                    frames = body.get("frames")
                    if body["signal"] == "playing" and type(frames) is int and frames > 0:
                        entry["reception"]["presented_frames"] = frames
                    break
            return {"ok": True, "state": self.state(guide=True)}

    def checkpoint(self, body, save=True):
        with self.lock:
            ok = self.tv.checkpoint(body.get("serial"), body.get("id"), body.get("position"))
            if ok and save:
                self.tv.save()
            return ok

    def _log(self, trace, before, result, reply, preview=None):
        s = self.state(guide=True)
        trace.update(at=s["time"], result=result, reply=reply, rev=s["rev"])
        fields = ("channel", "volume", "brightness", "muted", "power", "wifi_enabled", "page", "keyword",
                  "favorites", "saved_stations", "sleep_at", *PICTURE)
        trace["changes"] = {key: [before[key], s[key]] for key in fields if before[key] != s[key]}
        if before["playing"]["serial"] != s["playing"]["serial"]:
            trace["changes"]["playing"] = [before["playing"], s["playing"]]
        if len(self.events) == self.events.maxlen:
            self._previews.pop(self.events[-1].get("comparison_id"), None)
        if preview is not None:
            key = uuid4().hex
            trace["comparison_id"] = key
            self._previews[key] = preview
        self.events.appendleft(trace)
        return {"state": s, "trace": trace, "reply": reply, "ok": result in ("done", "ask", "hold")}

    def remote(self, body):
        with self.lock:
            before = self.state()
            args = body.get("args", {})
            if not isinstance(body.get("name"), str) or not isinstance(args, dict):
                raise Unavailable("遥控器参数不完整")
            command = Command(body["name"], args)
            if "playhead" in body:
                self.checkpoint(body["playhead"], save=False)
            if command.name == "ended":
                current = before["playing"]
                if args.get("serial") != current["serial"] or current["mode"] != "vod":
                    return {"state": self.state(True), "ok": True, "reply": ""}
                self.tv.resume.pop(current["id"], None)
                self.tv.offset = 0
                self.tv.anchor = self.tv.clock()
                command = Command("navigate", {"page": before["browse_page"], "keyword": before["keyword"]})
            reply = self.tv.apply(command)
            self.history = []
            self.history_mode = None
            self.asked = False
            return self._log({"source": "remote", "tool": asdict(command)}, before, "done", reply)

    def converse(self, body):
        if not self.pending.acquire(blocking=False):
            raise Unavailable("上一条指令仍在处理")
        try:
            return self._converse(body)
        finally:
            self.pending.release()

    def compare(self, body):
        """Run the other mode once, on the saved pre-action state only."""
        key = body.get("comparison_id")
        if not self.pending.acquire(blocking=False):
            raise Unavailable("上一条指令仍在处理")
        try:
            with self.lock:
                entry = next((e for e in self.events if key and e.get("comparison_id") == key), None)
                if not entry or entry.get("result") == "stale":
                    raise Unavailable("这条操作记录已失效")
                if "comparison" in entry:
                    return {"comparison": entry["comparison"]}
                device, history, asked = self._previews[key]
                mode = GUARDED if entry["mode"] == PURE else PURE
            trial = Session(device, self.agent)
            trial.history, trial.history_mode, trial.asked = history, mode, asked
            result = trial._converse({"text": entry["query"], "focus": entry["focus"], "mode": mode},
                                     preview_only=True)["trace"]
            if result["result"] != "offline":
                with self.lock:
                    entry["comparison"] = result
                    self._previews.pop(key, None)
            return {"comparison": result}
        finally:
            self.pending.release()

    def _converse(self, body, *, preview_only=False):
        mode = body.get("mode", PURE)
        if mode not in (PURE, GUARDED):
            raise Unavailable("未知助手模式，请选择 pure 或 guarded")
        query = body.get("text", "")
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 500:
            raise Unavailable("请输入 1 至 500 字的电视指令")
        query = query.strip()
        with self.lock:
            if "playhead" in body:
                self.checkpoint(body["playhead"], save=False)
            before = self.state()
            observation = "当前屏幕：" + (before["current_app"] if before["power"] == "ON" else "未开机")
            playing = before["playing"]
            if playing.get("id") and playing["paused"]:
                observation += "（暂停中）"
            focus = "" if playing["mode"] == "broadcast" else playing.get("id") or body.get("focus", "")
            if not isinstance(focus, str):
                raise Unavailable("当前影片标识无效")
            history = list(self.history) if self.history_mode == mode else []
            # In pure mode only an actual ask tool can open a clarification turn.
            # No expression matching, no guessed intent and no cross-mode history.
            if mode == PURE and not self.asked:
                history = []
            previous = self.tv.tv.get_previous_channel() if mode == GUARDED else None
            preview = None if preview_only else (self.tv.preview_at(before["time"]), history, self.asked)
        trace = {"source": "model", "model": self.agent.model, "mode": mode, "preview": preview_only,
                 "query": query, "observation": observation, "focus": focus,
                 "initial": {k: before[k] for k in ("power", "page", "channel", "volume", "brightness",
                                                   "muted", "wifi_enabled", "playing", "sleep_at")}}
        try:
            trace.update(self.agent.propose(query, observation, history, before["muted"], mode))
        except InvalidPlan as exc:
            trace.update(stage="format", raw=exc.raw)
            with self.lock:
                return self._log(trace, self.state(), "invalid", str(exc), preview)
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
                bind = model_tools.resolve if mode == PURE else resolve
                command = bind(trace["plan"], self.tv.catalog, focus)
                trace["tool"] = asdict(command)
                if mode == GUARDED:
                    trace["stage"] = "rules"
                    authorize(command, query, history, previous)
                trace["stage"] = "device"
                status = "done"
                if command.name == "ask":
                    status, reply = "ask", command.args.get("question", "想看哪个节目，或调整哪项设置？")
                elif command.name == "hold":
                    status, reply = "hold", "保持当前状态"
                elif command.name == "settings":
                    reply = "电视设置"
                else:
                    reply = self.tv.apply(command)
            except Unavailable as exc:
                status, reply = "blocked", "未执行 · " + str(exc)
            self.history_mode, self.asked = mode, status == "ask"
            self.history = [{"role": "user", "content": query}, {"role": "assistant", "content": reply}]
            return self._log(trace, before, status, reply, preview)
