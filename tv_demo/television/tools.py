"""Device commands and argument boundaries shared by every input path.

The old model menus are wire formats. They may choose only a subset of this
catalogue. Nothing here reads a user utterance or infers a missing argument.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

PAGES = {"home": "首页", "guide": "直播节目单", "movies": "电影", "documentaries": "纪录片",
         "library": "点播片库", "saved": "我的", "search": "搜索"}
PICTURE = {"picture_mode": ("标准", "电影", "鲜艳", "柔和"),
           "picture_fit": ("原比例", "放大裁切", "拉伸铺满")}
HARDWARE = {"set_volume", "set_brightness", "power_control", "toggle_wifi", "switch_channel"}


class Unavailable(ValueError):
    """The requested action cannot currently be executed."""
    code = "unavailable"


class BadArguments(Unavailable):
    code = "invalid_arguments"


class Unsupported(Unavailable):
    code = "unsupported"


@dataclass(frozen=True)
class Command:
    name: str
    args: dict


def integer(low, high, *, nonzero=False):
    return {"type": "integer", "minimum": low, "maximum": high, **({"not": {"const": 0}} if nonzero else {})}


def choice(values):
    return {"type": "string", "enum": list(values)}


TEXT = {"type": "string", "minLength": 1}
STRING = {"type": "string"}
BOOL = {"type": "boolean"}
LEVEL = ({"level": integer(0, 100)}, {"delta": integer(-100, 100, nonzero=True)})
EPISODE = integer(1, 99999)
SEASON = integer(1, 9999)
WATCH = ({"id": TEXT}, {"id": TEXT, "start_over": BOOL}, {"genre": TEXT},
         {"series": TEXT}, {"series": TEXT, "season": SEASON},
         {"series": TEXT, "episode": EPISODE},
         {"series": TEXT, "season": SEASON, "episode": EPISODE},
         {"episode": EPISODE}, {"season": SEASON, "episode": EPISODE},
         {"step": integer(-1, 1, nonzero=True)})
STATUS = ("音量", "亮度", "静音", "WiFi", "电源", "频道", "节目", "播放", "电视", "定时关机", "其它")


@dataclass(frozen=True)
class Tool:
    label: str
    variants: tuple = ({},)
    effect: str = "write"
    legacy: bool = True


# Each variant is an exact set of arguments. Optional arguments are explicitly
# represented to avoid accepting mixed forms such as a level AND a delta.
TOOLS = {
    "status": Tool("读取状态", ({}, {"field": choice(STATUS)}, {"channel": TEXT}), "read"),
    "search_library": Tool("查询片库", ({}, {"genre": TEXT}, {"keyword": TEXT},
                                      {"genre": TEXT, "keyword": TEXT}), "read"),
    "set_volume": Tool("调节音量", LEVEL),
    "set_brightness": Tool("调节亮度", LEVEL),
    "mute": Tool("静音", ({"enabled": BOOL},)),
    "toggle_wifi": Tool("电视 Wi-Fi", ({"enabled": BOOL},)),
    "power_control": Tool("电源", ({"action": choice(("on", "standby", "off"))},)),
    "set_sleep_timer": Tool("定时关机", ({"minutes": integer(1, 720)},)),
    "cancel_sleep_timer": Tool("取消定时"),
    "set_picture": Tool("画面模式或比例", tuple({k: choice(v)} for k, v in PICTURE.items()), legacy=False),
    "switch_channel": Tool("指定频道", ({"channel": TEXT},)),
    "step_channel": Tool("上一个或下一个频道", ({"step": integer(-1, 1, nonzero=True)},)),
    "return_channel": Tool("返回原频道"),
    "play_live": Tool("随机直播"),
    "watch": Tool("点播、选集或续播", WATCH),
    "favorite": Tool("收藏或取消收藏", ({"enabled": BOOL}, {"id": STRING, "enabled": BOOL})),
    "navigate": Tool("切换页面", ({"page": choice(PAGES)}, {"page": choice(PAGES), "keyword": STRING})),
    "pause": Tool("暂停"),
    "resume": Tool("继续"),
    "skip": Tool("相对跳转", ({"seconds": integer(-3600, 3600)},)),
    "seek": Tool("跳到指定秒数", ({"position": integer(0, 86400)},), legacy=False),
    "restart": Tool("从头播放"),
    "settings": Tool("打开设置", effect="ui"),
    "ask": Tool("追问", ({}, {"question": TEXT}), "dialogue"),
    "hold": Tool("保持不变", effect="dialogue"),
}


def _valid(value, spec):
    if spec["type"] == "integer":
        return (type(value) is int and spec["minimum"] <= value <= spec["maximum"]
                and ("not" not in spec or value != spec["not"]["const"]))
    if spec["type"] == "boolean":
        return type(value) is bool
    return (isinstance(value, str) and len(value.strip()) >= spec.get("minLength", 0)
            and ("enum" not in spec or value in spec["enum"]))


def validate(command):
    tool = TOOLS.get(command.name) if isinstance(command.name, str) else None
    if tool is None:
        raise Unsupported("这台电视没有这个功能")
    args = command.args
    if not isinstance(args, dict) or not any(
            args.keys() == fields.keys() and all(_valid(args[k], spec) for k, spec in fields.items())
            for fields in tool.variants):
        raise BadArguments(tool.label + "的参数无效")
    return tool


def catalogue():
    """JSON-serializable device contract. Does not change either model prompt."""
    return {name: {"label": tool.label, "effect": tool.effect, "legacy": tool.legacy,
                   "arguments": {"oneOf": [
                       {"type": "object", "properties": deepcopy(fields), "required": list(fields),
                        "additionalProperties": False} for fields in tool.variants]}}
            for name, tool in TOOLS.items()}
