"""One television per application, shared by the remote, player and local agent."""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass
import json
import math
from pathlib import Path
import time
from typing import Optional

from tv_demo.runtime.tv_policy import valid_write_args
from tv_demo.simulator.tools import execute_tv_tool
from tv_demo.simulator.tv_state import MockTVState
from .catalog import Catalog

PAGES = {"home": "首页", "guide": "直播", "library": "片库", "saved": "我的", "search": "搜索"}
HARDWARE = {"set_volume", "set_brightness", "power_control", "toggle_wifi", "switch_channel"}


class Unavailable(ValueError):
    """A command could not be carried out on this device."""


@dataclass(frozen=True)
class Command:
    name: str
    args: dict


def bounded_int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Unavailable("参数超出可用范围")
    return value


class Television:
    def __init__(self, catalog: Catalog, preferences: Optional[Path] = None, clock=time.time):
        self.catalog = catalog
        self.preferences = preferences
        self.clock = clock
        self.tv = MockTVState(volume=25, brightness=65, current_app="首页")
        if catalog.channels:
            self.tv.channel = next(iter(catalog.channels.values())).name
        self.revision = 0
        self.page = "home"
        self.keyword = ""
        self.muted = False
        self.favorites = []
        self.resume = {}
        self.mode = ""
        self.movie = ""
        self.paused = True
        self.anchor = clock()
        self.offset = 0.0
        self.media_serial = 0
        if preferences and preferences.exists():
            saved = json.loads(preferences.read_text(encoding="utf-8"))
            self.favorites = [k for k in saved.get("favorites", []) if k in catalog.items]
            self.resume = {k: v for k, v in saved.get("resume", {}).items() if k in catalog.items}
            for attr in ("volume", "brightness", "wifi_enabled"):
                if attr in saved:
                    setattr(self.tv, attr, saved[attr])

    def save(self):
        if self.preferences:
            self.preferences.parent.mkdir(parents=True, exist_ok=True)
            data = {k: getattr(self.tv, k) for k in ("volume", "brightness", "wifi_enabled")}
            data.update(favorites=self.favorites, resume=self.resume)
            tmp = self.preferences.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.preferences)

    def preview_at(self, at):
        """Freeze a private TV at input time. No player, preference file or live clock."""
        other = copy(self)
        other.preferences = None
        other.clock = lambda: at
        other.tv = copy(self.tv)
        other.tv.mutation_log = list(self.tv.mutation_log)
        other.favorites = self.favorites.copy()
        other.resume = self.resume.copy()
        # Programme and channel objects are immutable. Discovery can add new keys.
        other.catalog = copy(self.catalog)
        other.catalog.items = self.catalog.items.copy()
        other.catalog.channels = self.catalog.channels.copy()
        return other

    def channel(self):
        return self.catalog.channel(self.tv.channel)

    def position(self, now):
        return self.offset + (0 if self.paused else max(0, now - self.anchor))

    def playback(self, now):
        if self.mode == "live":
            # In live mode offset is an absolute broadcast time. Pausing freezes it.
            at = self.position(now)
            return {**self.channel().airing(at, self.catalog.items), "behind": max(0, round(now - at))}
        if self.mode == "vod":
            length = self.catalog.items[self.movie].seconds
            pos = self.position(now)
            return {"id": self.movie, "position": min(pos, length) if length else pos}
        return {}

    def state(self):
        now = self.clock()
        return {**self.tv.snapshot(), "rev": self.revision, "page": self.page, "keyword": self.keyword,
                "muted": self.muted, "favorites": list(self.favorites), "resume": dict(self.resume),
                "playing": {**self.playback(now), "mode": self.mode, "paused": self.paused,
                            "serial": self.media_serial}, "time": now}

    def _start(self, mode, key, offset):
        self.mode, self.movie = mode, key
        self.page = "player"
        self.tv.apply_changes("player", {"current_app": "电视直播" if mode == "live" else "点播"})
        self._transport(offset, False)

    def _transport(self, offset, paused):
        self.offset, self.paused, self.anchor = offset, paused, self.clock()
        self.media_serial += 1

    def checkpoint(self, serial, key, position):
        """Prefer the player's actual playhead over elapsed wall time, including buffering."""
        if (self.mode != "vod" or serial != self.media_serial or key != self.movie or
                type(position) not in (float, int) or not math.isfinite(position) or position < 0):
            return False
        length = self.catalog.items[self.movie].seconds
        self.offset = min(length or 86400, position)
        self.anchor = self.clock()
        self.resume.pop(key, None)
        if self.offset > 1 and (not length or self.offset < length - 2):
            self.resume[key] = round(self.offset, 2)
        return True

    def _remember(self):
        if self.mode == "vod":
            self.checkpoint(self.media_serial, self.movie, self.position(self.clock()))

    def _browse(self, page, keyword=""):
        self._remember()
        self.mode = self.movie = ""
        self.page, self.keyword = page, keyword
        self.tv.apply_changes("navigate", {"current_app": PAGES[page]})
        self._transport(0, True)

    def _tune(self, channel):
        if not channel:
            raise Unavailable("当前没有这个模拟频道")
        self._remember()
        execute_tv_tool(self.tv, "switch_channel", {"channel": channel.name})
        self._start("live", "", self.clock())
        current = self.playback(self.clock())
        return channel.name + " · " + self.catalog.items[current["id"]].title

    def _hardware(self, name, args):
        if not valid_write_args(name, args):
            raise Unavailable("电视参数无效")
        if name == "switch_channel":
            return self._tune(self.catalog.channel(args["channel"]))
        if name == "power_control" and args["action"] != "on":
            self._browse("home")
        result = execute_tv_tool(self.tv, name, args)
        if not result["ok"]:
            raise Unavailable("电视没有完成操作")
        if name == "set_volume":
            self.muted = False
            return f"音量 {self.tv.volume}"
        if name == "set_brightness":
            return f"亮度 {self.tv.brightness}"
        if name == "toggle_wifi":
            return "电视 Wi-Fi 已" + ("开启" if self.tv.wifi_enabled else "关闭")
        return {"ON": "已开机", "OFF": "已关机", "STANDBY": "已待机"}[self.tv.power]

    def _transport_key(self, name, args):
        if not self.mode:
            raise Unavailable("请先选择一部影片或一个频道")
        now = self.clock()
        pos = self.position(now)
        if name in ("pause", "resume"):
            self._transport(pos, name == "pause")
            return "已暂停" if self.paused else "继续播放"
        current = self.playback(now)
        if name == "restart":
            target = 0
        elif name == "seek":
            target = bounded_int(args.get("position"), 0, 86400)
        else:
            target = current["position"] + bounded_int(args.get("seconds"), -3600, 3600)
        duration = self.catalog.items[current["id"]].seconds
        target = max(0, min(target, (duration or 86400) - 0.15))
        if self.mode == "live":
            target = min(now, current["start"] + target)
        self._transport(target, False if name == "restart" else self.paused)
        self._remember()
        return "已跳转到 " + time.strftime("%M:%S", time.gmtime(self.playback(now)["position"]))

    def describe(self, channel="", field=""):
        if channel:
            ch = self.catalog.channel(channel)
            if not ch:
                raise Unavailable("没有找到这个频道")
            air = ch.airing(self.clock(), self.catalog.items)
            return f"{ch.name} 正在播放《{self.catalog.items[air['id']].title}》，接下来是《{self.catalog.items[air['next']].title}》"
        current = self.playback(self.clock())
        if self.mode:
            label = self.tv.channel if self.mode == "live" else "点播"
            title = self.catalog.items[current["id"]].title
            program = f"{label}《{title}》" + ("（已暂停）" if self.paused else "")
        else:
            program = PAGES[self.page]
        fields = {"音量": f"音量 {self.tv.volume}{'（静音）' if self.muted else ''}",
                  "亮度": f"亮度 {self.tv.brightness}",
                  "WiFi": f"Wi-Fi {'开' if self.tv.wifi_enabled else '关'}"}
        if field == "静音":
            return "已静音" if self.muted else "未静音"
        if field in fields:
            return fields[field]
        if field == "电源" or self.tv.power != "ON":
            return {"ON": "已开机", "OFF": "已关机", "STANDBY": "待机中"}[self.tv.power]
        if field in ("节目", "频道", "播放", "电视"):
            if self.mode == "live":
                program += " · 下一档《" + self.catalog.items[current["next"]].title + "》"
            if self.mode == "vod":
                length = self.catalog.items[self.movie].seconds
                if length:
                    remaining = max(0, round(length-current["position"]))
                    program += f" · 还剩 {remaining//60} 分 {remaining%60} 秒"
            if field != "电视":
                return program
        return " · ".join([program, *fields.values()])

    def apply(self, command: Command):
        name, args = command.name, command.args
        if self.tv.power != "ON" and name not in ("power_control", "status"):
            raise Unavailable("请先打开电视")
        if name == "status":
            return self.describe(args.get("channel", ""), args.get("field", ""))
        if name in HARDWARE:
            reply = self._hardware(name, args)
        elif name == "mute":
            if type(args.get("enabled")) is not bool:
                raise Unavailable("缺少静音状态")
            self.muted = args["enabled"]
            reply = "已静音" if self.muted else "已取消静音"
        elif name == "step_channel":
            step = bounded_int(args.get("step"), -1, 1)
            channels = list(self.catalog.channels.values())
            if not channels:
                raise Unavailable("暂无频道")
            reply = self._tune(channels[(channels.index(self.channel()) + step) % len(channels)])
        elif name == "return_channel":
            reply = self._tune(self.catalog.channel(self.tv.get_previous_channel() or ""))
        elif name == "watch":
            key = args.get("id")
            if key not in self.catalog.items:
                raise Unavailable("没有找到这部影片")
            self._remember()
            self._start("vod", key, self.resume.get(key, 0.0) if not args.get("start_over") else 0)
            reply = f"播放《{self.catalog.items[key].title}》"
        elif name in ("pause", "resume", "seek", "skip", "restart"):
            reply = self._transport_key(name, args)
        elif name == "favorite":
            key = args.get("id") or self.playback(self.clock()).get("id")
            if key not in self.catalog.items or type(args.get("enabled")) is not bool:
                raise Unavailable("请先选择要收藏的影片")
            if key in self.favorites:
                self.favorites.remove(key)
            if args["enabled"]:
                self.favorites.insert(0, key)
            reply = ("已收藏" if args["enabled"] else "已取消收藏") + f"《{self.catalog.items[key].title}》"
        elif name == "navigate" and args.get("page") in PAGES:
            self._browse(args["page"], str(args.get("keyword", ""))[:100])
            reply = PAGES[self.page]
        else:
            raise Unavailable("这台电视没有这个功能")
        self.revision += 1
        self.save()
        return reply
