"""Fixed tool contract for pure inference. The dispatcher only receives a plan.

Neither the menu nor argument validation has access to the user's utterance.
The numeric patterns below constrain JSON string syntax during decoding.
"""
from __future__ import annotations

from .device import Command, Unavailable


# Keep the existing three string fields for comparison with the original model.
# Each (feature, action) pair has exactly one parameter type.
MENU = {
    "音量 亮度": [("设为 增加 降低", "amount"), ("查询", "empty")],
    "静音 WiFi": [("打开 关闭 查询", "empty")],
    "电源": [("关机 开机 待机 查询", "empty"), ("定时关机", "duration"),
           ("取消定时关机 查询定时关机", "empty")],
    "频道": [("切换 打开 播放", "text"), ("下一台 上一台 返回原频道", "empty"), ("查询", "optional")],
    "播放": [("播放", "optional"), ("暂停 继续", "empty"), ("快进 快退", "seconds"),
           ("从头播放 查询", "empty")],
    "收藏": [("收藏 取消收藏", "empty")],
    "页面": [("首页 片库 收藏 设置", "empty"), ("搜索", "text")],
    "其它": [("追问", "text"), ("保持不变", "empty")],
    "电视 节目": [("查询", "empty")],
    "直播": [("打开直播 播放直播 打开直播节目单", "empty")],
}
GROUPS = [(features, actions, kind) for features, groups in MENU.items() for actions, kind in groups]
ARGUMENTS = {(feature, action): kind for features, actions, kind in GROUPS
             for feature in features.split() for action in actions.split()}
PAGES = {"首页": "home", "片库": "library", "收藏": "saved", "搜索": "search"}
DURATION = "^(半小时|[0-9]{1,3}分钟|[0-9]{1,2}小时)$"
PROMPT = (
    "你是智能电视助手，选择功能和操作，提取参数。功能和操作："
    + "；".join(f"{features}({' '.join(actions for actions, _ in groups)})" for features, groups in MENU.items())
    + "。参数只填时长、数字、频道名、片名或搜索词。定时关机保留时间单位。查询状态选择查询。"
    "数值指定目标用设为，变化量才用增加或降低。打开直播直接播放任意频道，节目单用于浏览。快进快退填秒数，其余无参数时留空。"
)


def _schema():
    params = {
        "amount": {"type": "string", "pattern": "^[0-9]{1,3}$"},
        "seconds": {"type": "string", "pattern": "^[0-9]{1,4}$"},
        "duration": {"type": "string", "pattern": DURATION},
        "text": {"type": "string", "minLength": 1},
        "optional": {"type": "string"},
        "empty": {"const": ""},
    }
    branches = []
    for features, actions, kind in GROUPS:
        fields = {"操作": {"enum": actions.split()}, "功能": {"enum": features.split()},
                  "参数": params[kind]}
        branches.append({"type": "object", "properties": fields, "required": list(fields),
                         "additionalProperties": False})
    return {"type": "json_schema", "json_schema": {"name": "tv_action", "strict": True,
                                                   "schema": {"oneOf": branches}}}


RESPONSE_FORMAT = _schema()


def duration_minutes(value):
    """Convert a typed duration from a tool argument, never from the user's sentence."""
    if value == "半小时":
        return 30
    digits, unit = value[:-2], value[-2:]
    if unit in ("小时", "分钟") and digits.isascii() and digits.isdecimal():
        if len(digits) <= (2 if unit == "小时" else 3):
            minutes = int(digits) * (60 if unit == "小时" else 1)
            if 1 <= minutes <= 720:
                return minutes
    raise Unavailable("定时关机需要带单位的时长，范围为 1 分钟至 12 小时")


def schedule_or_live(action, arg):
    if action == "定时关机":
        return Command("set_sleep_timer", {"minutes": duration_minutes(arg)})
    if action == "取消定时关机":
        return Command("cancel_sleep_timer", {})
    if action == "查询定时关机":
        return Command("status", {"field": "定时关机"})
    if action == "打开直播节目单":
        return Command("navigate", {"page": "guide"})
    if action in ("打开直播", "播放直播"):
        return Command("play_live", {})
    return None


def resolve(plan, catalog, focus=""):
    """Bind only the model-selected tool. Reject invalid arguments without guessing."""
    feature, action, arg = (plan[key] for key in ("功能", "操作", "参数"))
    kind = ARGUMENTS.get((feature, action))
    if kind is None or not isinstance(arg, str):
        raise Unavailable("工具或参数类型无效")
    if kind == "empty" and arg:
        raise Unavailable("该操作不接受参数")
    if kind == "text" and not arg.strip():
        raise Unavailable("模型没有给出所需参数")
    command = schedule_or_live(action, arg)
    if command:
        return command
    if kind in ("amount", "seconds"):
        limit = 3600 if kind == "seconds" else 100
        if not (arg.isascii() and arg.isdecimal() and len(arg) <= len(str(limit))):
            raise Unavailable("模型没有给出有效的整数参数")
        value = int(arg)
        if not (0 if action == "设为" else 1) <= value <= limit:
            raise Unavailable("模型给出的数值超出工具范围")
    arg = arg.strip()
    if feature == "频道" and action in ("切换", "打开", "播放", "查询") and arg:
        channel = catalog.channel(arg)
        if not channel:
            raise Unavailable("节目单中没有这个频道")
        return Command("status" if action == "查询" else "switch_channel", {"channel": channel.name})
    if action == "查询":
        return Command("status", {"field": feature})
    if feature in ("音量", "亮度"):
        name = "set_volume" if feature == "音量" else "set_brightness"
        if action == "设为":
            return Command(name, {"level": value})
        return Command(name, {"delta": value if action == "增加" else -value})
    if feature in ("静音", "WiFi"):
        return Command("mute" if feature == "静音" else "toggle_wifi", {"enabled": action == "打开"})
    if feature == "电源":
        return Command("power_control", {"action": {"开机": "on", "关机": "off", "待机": "standby"}[action]})
    if feature == "频道":
        if action == "返回原频道":
            return Command("return_channel", {})
        return Command("step_channel", {"step": 1 if action == "下一台" else -1})
    if feature == "收藏":
        return Command("favorite", {"id": focus, "enabled": action == "收藏"})
    if feature == "页面":
        if action == "设置":
            return Command("settings", {})
        if len(arg) > 100:
            raise Unavailable("搜索词不能超过 100 个字")
        return Command("navigate", {"page": PAGES[action], "keyword": arg})
    if feature == "其它":
        return Command("ask", {"question": arg}) if action == "追问" else Command("hold", {})
    if action in ("快进", "快退"):
        return Command("skip", {"seconds": value if action == "快进" else -value})
    if action == "播放":
        if not arg:
            if focus not in catalog.items:
                raise Unavailable("没有选中的影片")
            return Command("watch", {"id": focus})
        matches = [item.id for item in catalog.items.values()
                   if arg.casefold() in (item.id.casefold(), item.title.casefold())]
        if len(matches) != 1:
            raise Unavailable("片库中没有唯一匹配的片名")
        return Command("watch", {"id": matches[0]})
    return Command({"暂停": "pause", "继续": "resume", "从头播放": "restart"}[action], {})
