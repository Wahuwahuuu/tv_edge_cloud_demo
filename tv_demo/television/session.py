"""Request coordination. Inference never owns the lock used by the remote."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict
import threading

from .agent import ModelUnavailable, authorize, resolve
from .device import Command, Unavailable


class Session:
    def __init__(self, tv, agent):
        self.tv, self.agent = tv, agent
        self.lock = threading.RLock()
        self.pending = threading.Lock()
        self.events = deque(maxlen=20)
        self.history = []

    def state(self, guide=False):
        with self.lock:
            s = self.tv.state()
            if guide:
                s["guide"] = self.tv.catalog.guide(s["time"])
                s["library_size"] = len(self.tv.catalog.items)
            return s

    def library(self, discover=False):
        with self.lock:
            count = self.tv.catalog.discover() if discover else 0
            return {"programmes": self.tv.catalog.public(), "app": "tv-local",
                    "model": self.agent.model, "added": count}

    def checkpoint(self, body, save=True):
        with self.lock:
            ok = self.tv.checkpoint(body.get("serial"), body.get("id"), body.get("position"))
            if ok and save:
                self.tv.save()
            return ok

    def _log(self, trace, before, result, reply):
        s = self.state(guide=True)
        trace.update(at=s["time"], result=result, reply=reply, rev=s["rev"])
        fields = ("channel", "volume", "brightness", "muted", "power", "wifi_enabled", "page", "favorites")
        trace["changes"] = {key: [before[key], s[key]] for key in fields if before[key] != s[key]}
        if before["playing"]["serial"] != s["playing"]["serial"]:
            trace["changes"]["playing"] = [before["playing"], s["playing"]]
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
                command = Command("navigate", {"page": "home"})
            reply = self.tv.apply(command)
            self.history = []
            return self._log({"source": "remote", "tool": asdict(command)}, before, "done", reply)

    def converse(self, body):
        if not self.pending.acquire(blocking=False):
            raise Unavailable("上一条指令仍在处理")
        try:
            return self._converse(body)
        finally:
            self.pending.release()

    def _converse(self, body):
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
            focus = playing.get("id") or body.get("focus", "")
            history = list(self.history)
            previous = self.tv.tv.get_previous_channel()
        trace = {"source": "model", "model": self.agent.model, "query": query, "observation": observation,
                 "focus": focus}
        try:
            trace.update(self.agent.propose(query, observation, history, before["muted"]))
        except ModelUnavailable as exc:
            with self.lock:
                return self._log(trace, self.state(), "offline", str(exc))
        with self.lock:
            if before["rev"] != self.tv.revision or playing.get("id") != self.state()["playing"].get("id"):
                return self._log(trace, self.state(), "stale", "电视已变化，之前的指令未执行")
            try:
                command = resolve(trace["plan"], self.tv.catalog, focus)
                trace["tool"] = asdict(command)
                authorize(command, query, history, previous)
                status = "done"
                if command.name == "ask":
                    status, reply = "ask", "想看哪个节目，或调整哪项设置？"
                elif command.name == "hold":
                    status, reply = "hold", "保持当前状态"
                elif command.name == "settings":
                    reply = "电视设置"
                else:
                    reply = self.tv.apply(command)
            except Unavailable as exc:
                status, reply = "blocked", "未执行 · " + str(exc)
            self.history = [{"role": "user", "content": query}, {"role": "assistant", "content": reply}]
            return self._log(trace, before, status, reply)
