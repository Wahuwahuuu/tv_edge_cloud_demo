"""One television per application, shared by the remote, player and local agent."""
from __future__ import annotations

from copy import copy
import json
import math
from pathlib import Path
import random
import time
from typing import Optional

from .broadcasts import Station
from .catalog import Catalog
from .tools import Command, PAGES, PICTURE, Unavailable, Unsupported, validate
from .weather import city_record

SIGNALS = {"tuning": "正在连接", "playing": "直播中", "waiting": "正在缓冲",
           "unlock": "请按确认键继续播放",
           "failed": "暂时无法播放", "unsupported": "需要支持直播的播放器",
           "paused": "已暂停", "offline": "电视 Wi-Fi 已关闭"}


def bounded_int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Unavailable("参数超出可用范围")
    return value


def _load_preferences(path, previous):
    """Seed the combined library once. Never revive removals from an older file."""
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    merged = {}
    sources = sorted((p for p in previous if p.is_file()), key=lambda p: p.stat().st_mtime_ns)
    for source in sources:
        saved = json.loads(source.read_text(encoding="utf-8"))
        for key in ("resume", "last_episodes"):
            saved[key] = {**merged.get(key, {}), **saved.get(key, {})}
        for key in ("favorites", "saved_stations", "recent_stations"):
            saved[key] = list(dict.fromkeys(saved.get(key, []) + merged.get(key, [])))
        merged.update(saved)
    return merged


class Television:
    def __init__(self, catalog: Catalog, preferences: Optional[Path] = None, clock=time.time, *,
                 previous_preferences=()):
        self.catalog = catalog
        self.preferences = preferences
        self.clock = clock
        self.power = "ON"
        self.volume = 25
        self.brightness = 65
        self.wifi_enabled = True
        first = catalog.direct[0] if catalog.direct else next(iter(catalog.channels.values()), None)
        self.channel_name = first.name if first else ""
        self.previous_channel = ""
        self.revision = 0
        self.page = "home"
        self.focus = ""
        self.browse_page = "home"
        self.last_movie = ""
        self.keyword = ""
        self.muted = False
        self.picture = {key: choices[0] for key, choices in PICTURE.items()}
        self.favorites = []
        self.saved_stations = []
        self.recent_stations = []
        self.weather_place = None
        self.signal = self.signal_id = ""
        self.resolution = ""
        self.alternates = ()
        self.tune_serial = 0
        self.resume = {}
        self.last_episodes = {}
        self.mode = ""
        self.movie = ""
        self.paused = True
        self.anchor = clock()
        self.offset = 0.0
        self.media_serial = 0
        self.sleep_at = None
        self.tuner = random.Random()
        if preferences:
            saved = _load_preferences(preferences, previous_preferences)
            self.weather_place = city_record(saved.get("weather_place"))
            for key, choices in PICTURE.items():
                if saved.get(key) in choices:
                    self.picture[key] = saved[key]
            self.favorites = self.favorite_cards(saved.get("favorites", []))
            valid = {ch.id for ch in catalog.stations}
            self.saved_stations = [k for k in saved.get("saved_stations", []) if k in valid]
            self.recent_stations = [k for k in saved.get("recent_stations", []) if k in valid]
            self.resume = {k: v for k, v in saved.get("resume", {}).items() if k in catalog.items}
            # Files first watched before they were grouped still have individual
            # progress. Resume is in viewing order. Explicit episode picks win.
            recorded = {show: key for show, key in saved.get("last_episodes", {}).items()
                        if key in catalog.series.get(show, ())}
            for key in self.resume:
                show = catalog.items[key].show
                if show and show not in recorded:
                    self.last_episodes[show] = key
            self.last_episodes.update(recorded)
            for attr in ("volume", "brightness", "wifi_enabled"):
                if attr in saved:
                    setattr(self, attr, saved[attr])

    def save(self):
        if self.preferences:
            self.preferences.parent.mkdir(parents=True, exist_ok=True)
            data = {k: getattr(self, k) for k in ("volume", "brightness", "wifi_enabled")}
            data.update(self.picture)
            if self.weather_place:
                data["weather_place"] = self.weather_place
            data.update(favorites=self.favorites, resume=self.resume,
                        saved_stations=self.saved_stations, recent_stations=self.recent_stations)
            if self.last_episodes:
                data["last_episodes"] = self.last_episodes
            tmp = self.preferences.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.preferences)

    def preview_at(self, at):
        """Freeze a private TV at input time. No player, preference file or live clock."""
        other = copy(self)
        other.preferences = None
        other.clock = lambda: at
        other.tuner = random.Random()
        other.tuner.setstate(self.tuner.getstate())
        other.favorites = self.favorites.copy()
        other.picture = self.picture.copy()
        other.saved_stations = self.saved_stations.copy()
        other.recent_stations = self.recent_stations.copy()
        other.resume = self.resume.copy()
        other.last_episodes = self.last_episodes.copy()
        # Programme and channel objects are immutable. Discovery can add new keys.
        other.catalog = copy(self.catalog)
        other.catalog.items = self.catalog.items.copy()
        other.catalog.series = self.catalog.series.copy()
        other.catalog.genre_labels = self.catalog.genre_labels.copy()
        other.catalog.channels = self.catalog.channels.copy()
        return other

    def restore(self, saved):
        """Restore in place. A late player callback must never target the restored TV."""
        now, at = self.clock(), saved.clock()
        restored = saved.preview_at(at)
        restored.clock, restored.preferences = self.clock, self.preferences
        restored.catalog = self.catalog
        restored.revision = self.revision + 1
        restored.media_serial = self.media_serial + 1
        restored.tune_serial = restored.media_serial
        restored.offset, restored.anchor = saved.position(at), now
        if restored.sleep_at is not None:
            restored.sleep_at += now - at
        # A restored stream must be decoded again before it counts as playing.
        restored.signal = restored.resolution = restored.signal_id = ""
        if restored.mode == "broadcast":
            restored.signal = ("offline" if not restored.wifi_enabled else
                               "paused" if restored.paused else "tuning")
        self.__dict__.update(vars(restored))

    def focus_id(self, state):
        """The player owns focus during playback. Browsing uses the actual UI selection."""
        if state["power"] != "ON" or state["playing"]["mode"] == "broadcast":
            return ""
        return state["playing"].get("id") or self.focus

    def channel(self):
        return self.catalog.channel(self.channel_name)

    def position(self, now):
        stalled = self.mode == "vod" and self.signal in ("waiting", "failed", "unsupported", "unlock")
        return self.offset + (0 if self.paused or stalled else max(0, now - self.anchor))

    def playback(self, now):
        if self.mode == "broadcast":
            return {"station": self.channel().id, "signal": self.signal, "resolution": self.resolution,
                    "tune": self.tune_serial}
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
        playing = self.playback(now)
        # Include only reception from the programme currently on screen.
        # A local rotating channel can advance without a new tune command.
        if self.signal_id and self.signal_id == playing.get("id"):
            playing.update(signal=self.signal, resolution=self.resolution)
        screen = "点播" if self.mode == "vod" else "电视直播" if self.mode else PAGES[self.page]
        return {"power": self.power, "channel": self.channel_name, "volume": self.volume,
                "brightness": self.brightness, "wifi_enabled": self.wifi_enabled, "current_app": screen,
                **self.picture, "rev": self.revision, "page": self.page, "keyword": self.keyword,
                "sleep_at": self.sleep_at, "browse_page": self.browse_page,
                "muted": self.muted, "favorites": list(self.favorites), "resume": dict(self.resume),
                **({"last_episodes": self.last_episodes.copy()} if self.catalog.series else {}),
                "saved_stations": list(self.saved_stations), "recent_stations": list(self.recent_stations),
                "playing": {**playing, "mode": self.mode, "paused": self.paused,
                            "serial": self.media_serial}, "time": now}

    def _start(self, mode, key, offset):
        self.mode, self.movie = mode, key
        if mode == "vod":
            self.last_movie = key
            item = self.catalog.items[key]
            if item.show:
                self.last_episodes.pop(item.show, None)
                self.last_episodes[item.show] = key
        self.page = "player"
        self._transport(offset, False)

    def _transport(self, offset, paused):
        self.offset, self.paused, self.anchor = offset, paused, self.clock()
        self.media_serial += 1
        self.focus = self.signal = self.signal_id = ""
        self.alternates = ()
        self.resolution = ""
        if self.mode == "broadcast":
            self.signal = "paused" if paused else "tuning"
            if not self.wifi_enabled:
                self.signal = "offline"
            self.tune_serial = self.media_serial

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
        self.browse_page = page
        self._transport(0, True)

    def _tune(self, channel, alternates=()):
        if not channel:
            raise Unavailable("没有找到这个频道")
        self._remember()
        if channel.name != self.channel_name:
            self.previous_channel, self.channel_name = self.channel_name, channel.name
        if isinstance(channel, Station):
            self._start("broadcast", "", 0)
            self.alternates = alternates
            return channel.name + " · " + SIGNALS[self.signal]
        self._start("live", "", self.clock())
        current = self.playback(self.clock())
        return ("本地轮播 · " if self.catalog.stations else "") + channel.name + " · " + self.catalog.items[current["id"]].display_title

    def receive(self, event):
        """Only the active decoder can confirm reception, never a tune command."""
        if self.paused or type(event.get("serial")) is not int or event["serial"] != self.media_serial:
            return False
        network = self.mode == "broadcast"
        if network:
            if not self.wifi_enabled or event.get("station") != self.channel().id:
                return False
        elif self.mode not in ("vod", "live") or event.get("id") != self.playback(self.clock())["id"]:
            return False
        signal = event.get("signal")
        if signal not in ("playing", "waiting", "failed", "unsupported", "unlock"):
            raise Unavailable("未知的播放状态")
        if signal == "playing":
            width = bounded_int(event.get("width"), 1, 16384)
            height = bounded_int(event.get("height"), 1, 16384)
            self.resolution = f"{width}×{height}"
        if not network:
            # While local video is stalled, elapsed wall time is not progress.
            if self.mode == "vod":
                now = self.clock()
                self.offset, self.anchor = self.position(now), now
                if "position" in event:
                    self.checkpoint(self.media_serial, self.movie, event["position"])
            self.signal, self.signal_id = signal, event["id"]
            return True
        if signal == "playing":
            self.alternates = ()  # Never change a successfully watched station on a stall.
            key = self.channel().id
            if self.recent_stations[:1] != [key]:
                self.recent_stations = [key] + [k for k in self.recent_stations if k != key][:7]
                self.save()
        elif signal == "failed" and self.alternates:
            original = self.tune_serial
            self._tune(self.alternates[0], self.alternates[1:])
            self.tune_serial = original
            self.revision += 1
            return True
        self.signal = signal
        return True

    def _play_live(self):
        """Tune now, without needing a channel name or opening a guide first."""
        if self.catalog.stations:
            choices = list(self.catalog.direct)
            if not choices:
                raise Unavailable("暂无可直接收看的网络频道")
            if self.mode == "broadcast" and len(choices) > 1 and self.channel() in choices:
                choices.remove(self.channel())
            self.tuner.shuffle(choices)
            # A random tune may try two more signals. An explicit tune never does.
            return self._tune(choices[0], tuple(choices[1:3]))
        options = list(self.catalog.channels.values())
        if not options:
            raise Unavailable("还没有可播放的频道，请先添加有时长的节目")
        if self.mode == "live" and len(options) > 1:
            options.remove(self.channel())
        # Prefer programmes with time left to watch. The broadcast clock keeps running.
        now = self.clock()
        choices = []
        for channel in options:
            p = channel.airing(now, self.catalog.items)
            length = self.catalog.items[p["id"]].seconds
            if length - p["position"] > min(210, max(8, length * .24)):
                choices.append(channel)
        return self._tune(self.tuner.choice(choices or options))

    def timer_status(self):
        if self.sleep_at is None:
            return "未设置定时关机"
        left = max(0, math.ceil((self.sleep_at - self.clock()) / 60))
        end = time.strftime("%H:%M", time.localtime(self.sleep_at))
        return f"将在 {end} 关机，还剩 {left} 分钟"

    def _transport_key(self, name, args):
        if not self.mode:
            raise Unavailable("请先选择一部影片或一个频道")
        if self.mode == "broadcast":
            if not self.wifi_enabled:
                raise Unavailable(SIGNALS[self.signal])
            if name not in ("pause", "resume"):
                raise Unsupported("网络直播不提供回看或快进")
            self._transport(0, name == "pause")
            return "已暂停，继续时回到直播" if self.paused else "正在重新连接直播"
        now = self.clock()
        pos = self.position(now)
        if name in ("pause", "resume"):
            self._transport(pos, name == "pause")
            return "已暂停" if self.paused else "继续播放"
        current = self.playback(now)
        if name == "restart":
            target = 0
        elif name == "seek":
            target = args["position"]
        else:
            target = current["position"] + args["seconds"]
        duration = self.catalog.items[current["id"]].seconds
        target = max(0, min(target, (duration or 86400) - 0.15))
        if self.mode == "live":
            target = min(now, current["start"] + target)
        self._transport(target, False if name == "restart" else self.paused)
        self._remember()
        return "已跳转到 " + time.strftime("%M:%S", time.gmtime(self.playback(now)["position"]))

    def describe(self, channel="", field=""):
        if field == "定时关机":
            return self.timer_status()
        if channel:
            ch = self.catalog.channel(channel)
            if not ch:
                raise Unavailable("没有找到这个频道")
            if isinstance(ch, Station):
                status = SIGNALS[self.signal] if self.mode == "broadcast" and ch == self.channel() else "网络直播"
                return f"{ch.name} · {status} · {ch.provider}"
            air = ch.airing(self.clock(), self.catalog.items)
            return f"{ch.name} 正在播放《{self.catalog.items[air['id']].display_title}》，接下来是《{self.catalog.items[air['next']].display_title}》"
        current = self.playback(self.clock())
        if self.mode == "broadcast":
            program = self.channel_name + " · " + SIGNALS[self.signal]
            if self.signal == "playing" and self.resolution:
                program += " · " + self.resolution
        elif self.mode:
            label = self.channel_name if self.mode == "live" else "点播"
            title = self.catalog.items[current["id"]].display_title
            program = f"{label}《{title}》" + ("（已暂停）" if self.paused else "")
        else:
            program = PAGES[self.page]
        fields = {"音量": f"音量 {self.volume}{'（静音）' if self.muted else ''}",
                  "亮度": f"亮度 {self.brightness}",
                  "WiFi": f"Wi-Fi {'开' if self.wifi_enabled else '关'}"}
        if field == "静音":
            return "已静音" if self.muted else "未静音"
        if field in fields:
            return fields[field]
        if field == "电源" or self.power != "ON":
            power = {"ON": "已开机", "OFF": "已关机", "STANDBY": "待机中"}[self.power]
            return power + (" · " + self.timer_status() if self.sleep_at else "")
        if field in ("节目", "频道", "播放", "电视"):
            if self.mode == "live":
                program += " · 下一档《" + self.catalog.items[current["next"]].display_title + "》"
            if self.mode == "vod":
                length = self.catalog.items[self.movie].seconds
                if length:
                    remaining = max(0, round(length-current["position"]))
                    program += f" · 还剩 {remaining//60} 分 {remaining%60} 秒"
            if field != "电视":
                return program
        if self.sleep_at is not None:
            fields["定时关机"] = self.timer_status()
        return " · ".join([program, *fields.values()])

    def favorite_cards(self, ids):
        return list(dict.fromkeys(self.catalog.card_id(k) for k in ids if k in self.catalog.items))

    def _episode(self, args):
        catalog = self.catalog
        current = catalog.items.get(self.movie) if self.mode == "vod" else None
        if "step" in args:
            if not current or not current.show:
                raise Unavailable("请先播放一部剧集")
            key = catalog.neighbour(current.id, args["step"])
            if not key:
                raise Unavailable("已经是最后一集" if args["step"] == 1 else "已经是第一集")
            return key
        if "series" in args:
            title = args["series"].strip()
            matches = ([title] if title in catalog.series else
                       [p.show for p in catalog.title_matches(title, series_only=True)])
            if title == "当前剧" and not matches and self.last_episodes:
                matches = [next(reversed(self.last_episodes))]
            if not matches and title != "当前剧":
                matches = [p.show for p in catalog.title_matches(title, series_only=True, partial=True)]
            if not matches:
                raise Unavailable("没有找到这部剧集")
            if len(matches) != 1:
                names = "、".join(f"《{catalog.items[catalog.series[k][0]].series}》" for k in matches[:4])
                raise Unavailable(f"找到多部剧集，想看哪一部？{names}")
            show = matches[0]
        elif current and current.show:
            show = current.show
        else:
            raise Unavailable("请先选择要看的剧集")
        keys = catalog.series[show]
        previous = self.last_episodes.get(show)
        if "season" in args:
            keys = [k for k in keys if catalog.items[k].season == args["season"]]
            if not keys:
                raise Unavailable("片库里没有这一季")
        if "episode" not in args:
            return previous if previous in keys else keys[0]
        season = args.get("season", current.season if current and current.show == show
                          else catalog.items[keys[0]].season)
        matches = [k for k in keys if catalog.items[k].season == season
                   and catalog.items[k].episode == args["episode"]]
        if not matches:
            raise Unavailable(f"片库里没有第{season}季第{args['episode']}集")
        if len(matches) != 1:
            raise Unavailable("有多个同集文件，请在选集页选择")
        return matches[0]

    def _watch(self, args):
        if "genre" in args:
            genre = self.catalog.genre(args["genre"])
            choices = [p.id for p in self.catalog.items.values() if p.genre == genre
                       and (not p.show or p.id == self.last_episodes.get(p.show, self.catalog.series[p.show][0]))]
            if not choices:
                raise Unavailable("这个分类暂时没有可播放的影片")
            if len(choices) > 1 and self.last_movie in choices:
                choices.remove(self.last_movie)
            key = self.tuner.choice(choices)
        elif "series" in args or "episode" in args or "step" in args:
            key = self._episode(args)
        else:
            key = args.get("id")
            if not isinstance(key, str) or key not in self.catalog.items:
                raise Unavailable("没有找到这部影片")
        self._remember()
        if args.get("start_over"):
            self.resume.pop(key, None)
        self._start("vod", key, self.resume.get(key, 0.0))
        return f"播放《{self.catalog.items[key].display_title}》"

    def apply(self, command: Command):
        validate(command)
        name, args = command.name, command.args
        if name == "ask":
            return args.get("question", "想看哪个节目，或调整哪项设置？")
        if name == "hold":
            return "保持当前状态"
        if name == "settings":
            return "电视设置"
        if self.power != "ON" and name not in ("power_control", "status"):
            raise Unavailable("请先打开电视")
        if name == "status":
            return self.describe(args.get("channel", ""), args.get("field", ""))
        if name == "search_library":
            return self.catalog.search_library(**args)
        if name == "switch_channel":
            reply = self._tune(self.catalog.channel(args["channel"]))
        elif name in ("set_volume", "set_brightness"):
            field = "volume" if name == "set_volume" else "brightness"
            level = args["level"] if "level" in args else getattr(self, field) + args["delta"]
            level = min(100, max(0, level))
            setattr(self, field, level)
            if field == "volume":
                self.muted = False
            reply = ("音量 " if field == "volume" else "亮度 ") + str(level)
        elif name == "toggle_wifi":
            changed = self.wifi_enabled != args["enabled"]
            self.wifi_enabled = args["enabled"]
            if self.mode == "broadcast" and changed:
                self._transport(0, self.paused)
            reply = "电视 Wi-Fi 已" + ("开启" if self.wifi_enabled else "关闭")
        elif name == "power_control":
            if args["action"] != "on":
                self.sleep_at = None
                self._browse("home")
            self.power = args["action"].upper()
            reply = {"ON": "已开机", "OFF": "已关机", "STANDBY": "已待机"}[self.power]
        elif name == "set_picture":
            key = next(iter(args))
            self.picture[key] = args[key]
            reply = ("画面模式 · " if key == "picture_mode" else "画面比例 · ") + args[key]
        elif name == "play_live":
            reply = self._play_live()
        elif name == "set_sleep_timer":
            minutes = args["minutes"]
            self.sleep_at = self.clock() + minutes * 60
            reply = self.timer_status()
        elif name == "cancel_sleep_timer":
            if self.sleep_at is None:
                return self.timer_status()
            self.sleep_at = None
            reply = "已取消定时关机"
        elif name == "mute":
            self.muted = args["enabled"]
            reply = "已静音" if self.muted else "已取消静音"
        elif name == "step_channel":
            step = args["step"]
            channels = (list(self.catalog.direct) if self.catalog.stations and self.mode != "live"
                        else list(self.catalog.channels.values()))
            if not channels:
                raise Unavailable("暂无频道")
            index = channels.index(self.channel()) if self.channel() in channels else (-1 if step > 0 else 0)
            reply = self._tune(channels[(index + step) % len(channels)])
        elif name == "return_channel":
            if self.mode == "broadcast":
                last = next((key for key in self.recent_stations if key != self.channel().id), "")
                if not last:
                    raise Unavailable("还没有收看过其他频道")
            else:
                last = self.previous_channel
            reply = self._tune(self.catalog.channel(last))
        elif name == "watch":
            reply = self._watch(args)
        elif name in ("pause", "resume", "seek", "skip", "restart"):
            reply = self._transport_key(name, args)
        elif name == "favorite" and self.mode == "broadcast" and not args.get("id"):
            key = self.channel().id
            self.saved_stations = [k for k in self.saved_stations if k != key]
            if args["enabled"]:
                self.saved_stations.insert(0, key)
            reply = ("已收藏 " if args["enabled"] else "已取消收藏 ") + self.channel().name
        elif name == "favorite":
            key = args.get("id") or self.playback(self.clock()).get("id")
            if key not in self.catalog.items:
                raise Unavailable("请先选择要收藏的影片")
            key = self.catalog.card_id(key)
            if key in self.favorites:
                self.favorites.remove(key)
            if args["enabled"]:
                self.favorites.insert(0, key)
            item = self.catalog.items[key]
            reply = ("已收藏" if args["enabled"] else "已取消收藏") + f"《{item.series or item.title}》"
        elif name == "navigate":
            self._browse(args["page"], str(args.get("keyword", ""))[:100])
            reply = PAGES[self.page]
        else:
            raise Unsupported("这台电视没有这个功能")
        self.revision += 1
        self.save()
        return reply
