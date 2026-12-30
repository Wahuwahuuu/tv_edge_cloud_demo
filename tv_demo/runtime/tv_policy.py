"""电视写权限的原话证据。这里只解析请求，不读模型的理由、评测标签或初始目标值。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Sequence

from tv_demo.simulator.tv_state import OFFLINE_EPG, normalize_channel_name

VOLUME = "set_volume"
BRIGHTNESS = "set_brightness"
CHANNEL = "switch_channel"
POWER = "power_control"
WIFI = "toggle_wifi"
ADJUSTMENTS = (VOLUME, BRIGHTNESS)
DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")}
DIGITS.update({"两": 2, "〇": 0})
UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}
NUM = r"(?:[0-9]+|[零〇一二两三四五六七八九十百千万]+)"
ABSOLUTE = re.compile(
    r"(?:调(?:整)?[到成为至]|设(?:置)?[为到成]|改[为成到]|定到|降到|升到|设置|设定为)(" + NUM + r")"
)
RELATIVE = re.compile(
    r"(?:调(?:整)?[大小高低亮暗]|往[上下](?:调|收|挪)|提[升高]|降低|减少|增加|"
    r"升高|降|减|加|升|[大小高低亮暗](?=一[点些]|[0-9]+格))"
    r"(" + NUM + r")?(?:格|级|档|点|下|些)?"
)
NEGATIVE = re.compile(
    r"不要|不用|不必|勿|禁止|取消|停止|不许|不准|(?<!特)别(?!的|人)|莫要|不想|不需要|不再|先不|暂时?不|(?<!能)不能|不太|没那么|没有那么|不[调关切换]|维持|保持|不动|不改|先等等|暂缓|暂停操作"
)
HOLD = re.compile(
    r"保持(?:现在|原状|不变|现状)|维持现状|别动|不要动|不用改|算了|取消|先不调|不要再调|先别调|先等等|暂缓|暂停操作"
)
RESTORED = re.compile(
    r"现在(?:已经)?(?:正好|刚好|合适|好了|可以了|没事了|没问题|正常|恢复|不(?:太)?(?:[大小亮暗吵响]|刺眼|刺耳)了)|已经恢复|现在这样就好"
)
PAST = re.compile(
    r"刚才|刚刚|之前|原先|先前|(?<![切换转调])过去|曾经|昨[天晚夜]|前天|上次|方才|刚开始|原来"
)
FUTURE = re.compile(
    r"(?:半|" + NUM + r")(?:个)?(?:小时|钟头|分钟|分|秒|天|刻钟)(?:之|以|过)?后|"
    r"过(?:半|" + NUM + r")(?:个)?(?:小时|分钟|分|秒)|(?:晚|早|上|下)午?" + NUM + r"点|"
    r"到" + NUM + r"点|(?:^|在)" + NUM + r"点(?:钟)?(?:再|关机|开机|自动)|"
    r"(?:等|过|再过)?(?:半|" + NUM + r")(?:个)?(?:小时|分钟|分|秒)(?:再|以后|之后|时)|"
    r"(?:晚上|早上|上午|下午|中午|凌晨)" + NUM + r"点|"
    r"\d{1,2}:\d{2}|定时|延时|延迟|预约|倒计时|一会儿?后|等会儿?|稍后|待会儿?|明天|今晚|以后再|结束后|播完后|晚点|过会儿?|过一会儿?|等一下再"
)
IMMEDIATE = re.compile(r"现在|立刻|马上|立即|此刻|当前先")
EXTERNAL = re.compile(
    r"灯(?:光|泡|带|具)?|台灯|空调|音箱|手机|电脑|投影仪?|平板|窗帘|路由器|冰箱|卧室的?电视|另一台电视|风扇|耳机"
)
VOLUME_WORD = re.compile(
    r"音量|声音|声儿|声道|静音|电视(?:机)?声|音响|电视(?:机)?(?:太|有点|好|很|特别)?[吵响]"
)
BRIGHTNESS_WORD = re.compile(r"亮度|屏幕|画面|背光|电视(?:机)?(?:太|有点|好|很)?[亮暗]|刺眼")
WIFI_WORD = re.compile(r"wi-?fi|无线网|断网|联网", re.I)
POWER_WORD = re.compile(
    r"关机|开机|关掉电视|关闭电视|打开电视|待机|休眠|关电视|开电视|电视(?:机)?(?:关掉|关闭|打开)"
)
QUERY_WORD = re.compile(
    r"多少|几格了|什么|哪[个一]|是否|是不是|有没有|怎么[样调]|只查|只告诉我|查(?:询|一下)|状态|了[吗么没]|[着的]吗|能否调到|可以调到"
)
POLITE = re.compile(
    r"帮我|麻烦|请(?:你)?(?:把|给|调|关|开|换|切|让)|能(?:不能)?(?:把|给|调|关|开|换|切)|可以(?:把|给)"
)
COMPLAINT = re.compile(
    r"(?:太|有点儿?|有些|过于|好|很|偏|有点太|真|实在太|特别|这么|那么|略)([大小高低亮暗响吵])|刺眼|看不清|听不清|吵死|震耳|晃眼"
)
PREVIOUS = re.compile(r"换回刚才|切回刚才|刚才那个台|上个台|换回那个|切回那个")
CHANNEL_WORD = re.compile(
    r"换到|切到|切换到|换回|切回|转到|调到|想看|要看|看个?|打开|换台|切台|换成|切成|换去|换至|切至"
)
CHANNEL_NAMES = {
    alias.lower().replace(" ", ""): ch["channel_name"]
    for ch in OFFLINE_EPG
    for alias in [ch["channel_name"], *ch["aliases"]]
}
CHANNEL_RE = re.compile(
    r"cctv-?\d+\+?|(?:中央|央视)("
    + NUM
    + r")套?|"
    + "|".join(re.escape(alias) for alias in sorted(CHANNEL_NAMES, key=len, reverse=True)),
    re.I,
)


def compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def number(text: str) -> int:
    """解析一整个数词，避免把“六十”拆成 6 或 10。"""
    if text.isdecimal():
        return int(text[:10])
    if all(c in DIGITS for c in text):
        return int("".join(str(DIGITS[c]) for c in text[:10]))
    total = section = 0
    digit = None
    for ch in text:
        if ch in DIGITS:
            digit = DIGITS[ch]
        elif ch == "万":
            total += (section + (digit or 0) or 1) * 10000
            section = 0
            digit = None
        else:
            section += (1 if digit is None else digit) * UNITS[ch]
            digit = None
    return total + section + (digit or 0)


def extract_number(text: str) -> Optional[int]:
    q = compact(text)
    absolute = ABSOLUTE.search(q)
    if absolute:
        return number(absolute[1])
    match = re.search(NUM + r"(?=[格档级下点])", q) or re.search(NUM, q)
    return number(match[0]) if match else None


def channel_in(text: str) -> Optional[str]:
    match = CHANNEL_RE.search(compact(text))
    if not match:
        return None
    alias = "cctv-" + str(number(match[1])) if match[1] else match[0]
    return CHANNEL_NAMES.get(alias, alias.upper())


def channel_id(value: str) -> str:
    # normalize_channel_name 的子串回退会将 CCTV-15 误映射成 CCTV-1。
    key = compact(value)
    return CHANNEL_NAMES.get(key, key)


def dimension(text: str) -> Optional[str]:
    v, b = VOLUME_WORD.search(text), BRIGHTNESS_WORD.search(text)
    if v and b:
        return None
    return VOLUME if v else BRIGHTNESS if b else None


def question(clause: str) -> bool:
    if re.search(
        r"怎么|如何|想问|为什么|查(?:询|一下|看)|帮我(?:确认|看看|查)|了[吗么没]|是不是|是否|有没有|只查|只告诉我|是多少|多少(?:了|呢|啊)?[?]?$|调过吗|没[?]?$",
        clause,
    ):
        return True
    if POLITE.search(clause):
        return False
    return bool("请问" in clause or QUERY_WORD.search(clause) or re.search(r"[吗么呢?][?]?$", clause))


@dataclass(frozen=True)
class Scope:
    kind: str
    tool: Optional[str] = None
    args: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    confirmed_step: Optional[int] = None


def _history_dimension(history: Sequence[dict]) -> Optional[str]:
    for m in reversed(history[-4:]):
        if m.get("role") != "user":
            continue
        q = compact(str(m.get("content", "")))
        if EXTERNAL.search(q) or NEGATIVE.search(q):
            return None
        if VOLUME_WORD.search(q) or BRIGHTNESS_WORD.search(q):
            return dimension(q)
    return None


def _action(clause: str, hint: Optional[str]) -> Scope:
    """匹配当前分句的用户目标。隐含意图的 delta 仅表示方向。"""
    d = dimension(clause)
    absolute = ABSOLUTE.search(clause)
    relative = list(RELATIVE.finditer(clause))
    if not d and (absolute or relative):
        d = hint
    if (absolute or relative) and re.search(
        r"\d+\.\d+|[零〇一二两三四五六七八九十百]点[零〇一二两三四五六七八九]", clause
    ):
        return Scope("clarify", d, reason="需要明确的整数目标")
    if d == VOLUME and "静音" in clause:
        return Scope("explicit", VOLUME, {"level": 0})
    if absolute and d:
        return Scope("explicit", d, {"level": number(absolute[1])})
    if relative:
        move = relative[-1]
        sign = -1 if re.search(r"小|低|降|减|暗|往下", move[0]) else 1
        if not d and re.search("亮|暗", move[0]):
            d = BRIGHTNESS
        if not d:
            return Scope(
                "clarify", None, {"delta": sign * (number(move[1]) if move[1] else 2)}, "缺少调节对象"
            )
        trailing = re.search("(" + NUM + r")(?=[格级档下])", clause[move.end() :])
        amount = move[1] or (trailing[1] if trailing else None)
        if not amount:
            return Scope("direction", d, {"delta": sign})
        return Scope("explicit", d, {"delta": sign * number(amount)})
    if d and re.search(r"[大小亮暗]点(?:儿)?[吧啊!。]?$", clause):
        return Scope("direction", d, {"delta": -1 if re.search("[小暗]点", clause) else 1})
    ch = channel_in(clause)
    if ch and CHANNEL_WORD.search(clause):
        return Scope("explicit", CHANNEL, {"channel": ch})
    # 只有请求开关才授予高风险操作权限。状态陈述和故障抱怨只能查证或追问。
    description = re.search(
        r"总是|经常|老是|动不动|自己|突然|莫名|有点|为什么|已经|刚才|好像|似乎|老断|"
        r"不稳定|断断续续|(?:太|很|特别|真|好|超)慢|太快|显示|讨论|提到|写着|听说|该不该|想知道|"
        r"没(?:有)?(?:开|关|断)|[开关]机(?:声|画面|时|键|动画|后|前)|快要|"
        r"(?<!把)电视(?:机)?(?:又|都|竟然)?(?:断网|[开关]机|进入待机)了|"
        r"(?:关机|开机|待机|断开|断网|禁用|关闭)了[啊呀!吗么?]?$",
        clause,
    )
    if WIFI_WORD.search(clause):
        if description or "自动" in clause:
            return Scope("clarify", WIFI, reason="网络状态描述不能授权开关")
        if re.search(r"关闭|关掉|断开|关了|断网|禁用|关上|关wi|关无线", clause):
            return Scope("explicit", WIFI, {"enabled": False})
        if re.search(r"打开|连接|开启|启用|开wi|开无线", clause):
            return Scope("explicit", WIFI, {"enabled": True})
        return Scope("clarify", WIFI, reason="未给出网络开关指令")
    if POWER_WORD.search(clause):
        if description:
            return Scope("clarify", POWER, reason="电源状态描述不能授权开关")
        action = "standby" if re.search(r"待机|休眠", clause) else ("off" if "关" in clause else "on")
        return Scope("explicit", POWER, {"action": action})
    complaints = list(COMPLAINT.finditer(clause))
    if complaints:
        signs = {1 if re.search(r"小|低|暗|看不清|听不清", m[0]) else -1 for m in complaints}
        if len(signs) != 1:
            return Scope("clarify", reason="同一分句包含相反的方向")
        if d == BRIGHTNESS and re.search(r"太大|太小|太响|太吵", clause):
            return Scope("clarify", d, reason="不能确定要调整的是屏幕亮度")
        sign = signs.pop()
        if d and (
            re.search(r"电视|机顶盒|本机", clause)
            or (d == BRIGHTNESS and re.search("屏幕|画面|背光", clause))
        ):
            return Scope("implicit", d, {"delta": sign})
        return Scope("clarify", d, {"delta": sign}, "未明确是这台电视")
    if d:
        return Scope("clarify", d, reason="未明确目标数值或方向")
    return Scope("unknown")


def _followup(q: str, history: Sequence[dict]) -> Optional[Scope]:
    """只允许紧邻、指向明确的澄清续答。不复用一个过期的确认。"""
    if len(history) < 2 or [m.get("role") for m in history[-2:]] != ["user", "assistant"]:
        return None
    answer = str(history[-1].get("content", ""))
    if not re.search(r"ask_user|[?？]|请问|请确认", answer):
        return None
    prompt = str(history[-2].get("content", ""))
    if re.fullmatch(r"(?:是|调|调节|调的|电视的?)?(?:声音|音量|亮度|屏幕亮度)[。.!]?", q):
        old = inspect_request(prompt)
        if old.kind == "clarify" and not old.tool and "delta" in old.args and "调节对象" in old.reason:
            return Scope("explicit", dimension(q), old.args)
    if re.fullmatch(r"(?:是|是的|好的?|可以|确认|同意|行|嗯|调吧|好啊)[了吧啊]?[。.!]?", q):
        old = inspect_request(prompt)
        if old.kind == "implicit" and old.tool in ADJUSTMENTS:
            # 用户的单字确认只能授权上轮实际提出的同向调节，不能授权其他设备、反向或不明的提问。
            turn = compact(answer)
            if dimension(turn) != old.tool or EXTERNAL.search(turn) or NEGATIVE.search(turn):
                return None
            down = bool(re.search("调低|调小|调暗|降低|减小", turn))
            up = bool(re.search("调高|调大|调亮|提高|增加", turn))
            if up == down or down != (old.args["delta"] < 0) or ABSOLUTE.search(turn):
                return None
            steps = {number(m) for m in re.findall("(" + NUM + r")(?=[格级档])", turn)}
            if len(steps) > 1 or 0 in steps:
                return None
            return Scope("confirmed", old.tool, old.args, confirmed_step=next(iter(steps), None))
    return None


def inspect_request(
    query: str, history: Sequence[dict] = (), previous_channel: Optional[str] = None
) -> Scope:
    """分句绑定否定、时间和设备。明确操作优先于抱怨，禁止项不随肯定项一起放行。"""
    q = compact(query)
    followup = _followup(q, history) if history else None
    if followup:
        return followup
    if PREVIOUS.search(q) and not NEGATIVE.search(q):
        if previous_channel and not question(q) and not FUTURE.search(q):
            return Scope("explicit", CHANNEL, {"channel": previous_channel})
        return Scope("clarify", CHANNEL, reason="没有可回切的频道")
    if RESTORED.search(q) and not re.search(r"现在.{0,8}(?:请|帮我|再调|调到)", q):
        return Scope("preserve", dimension(q), reason="此前状态已经恢复")
    target_hint = _history_dimension(history)
    requested, implicit, denied, other = [], [], [], []
    hold = False
    pending_time = pending_device = False
    clauses = re.split(r"[,，。;；!！\n]+|(?:但是|而是|不过|改为(?=把)|然后再)", q)
    for clause in filter(None, clauses):
        if IMMEDIATE.search(clause):
            pending_time = False
        if re.search(r"电视|本机|机顶盒", clause):
            pending_device = False
        local_hint = dimension(clause)
        if local_hint:
            target_hint = local_hint
        action = _action(clause, target_hint)
        tool, args = action.tool, action.args
        if NEGATIVE.search(clause):
            if EXTERNAL.search(clause):
                other.append(Scope("external", tool, args, "禁止修改其他设备"))
                continue
            denied.append(action)
            hold |= bool(HOLD.search(clause) and not tool)
            continue
        if question(clause):
            other.append(Scope("query", tool, args, "只读询问"))
            continue
        if EXTERNAL.search(clause) or pending_device:
            pending_device = not args
            if requested and re.search("指的是|说的是|我说|是要调", clause):
                return Scope("external", tool, args, "用户指定了其他设备")
            other.append(Scope("external", tool, args, "操作对象不是本机电视"))
            continue
        # “现在设置半小时后关机”指现在设置、将来执行。只有定时片段之后
        # 新出现的即时操作才可以改变时间归属。
        future = list(FUTURE.finditer(clause))
        delayed = bool(future) and not re.search(
            r"(?:现在|立即|立刻|马上)(?:就|先)?(?:把|请|关机|开机|调)", clause[future[-1].end() :]
        )
        if pending_time or delayed:
            if not tool and requested and re.fullmatch(FUTURE, clause):
                return Scope("deferred", requested[-1].tool, requested[-1].args, "延时要求禁止立即执行")
            pending_time = not tool
            other.append(Scope("deferred", tool, args, "本机没有定时工具，禁止立即执行"))
            continue
        if PAST.search(clause) and not re.search(r"现在|请|帮我|再调", clause):
            other.append(Scope("preserve", tool, reason="过去的状态不能授权当前写入"))
            continue
        if action.kind in ("explicit", "direction"):
            requested.append(action)
        elif action.kind == "implicit":
            implicit.append(action)
        elif action.kind != "unknown":
            other.append(action)
    if hold:
        return Scope("preserve", dimension(q), reason="要求保持当前状态")
    if requested:
        selected = requested[-1]
        if any(x != selected for x in requested):
            return Scope("clarify", reason="存在多个不同操作目标")
        for ban in denied:
            if ban.tool != selected.tool:
                continue
            same_direction = (
                ban.kind == "direction" and ban.args["delta"] * selected.args.get("delta", 0) > 0
            )
            if not ban.args or ban.args == selected.args or same_direction:
                return Scope("preserve", selected.tool, reason="候选目标被用户禁止")
        return selected
    if denied:
        return Scope("preserve", denied[0].tool, denied[0].args, "用户要求保持或禁止操作")
    if implicit:
        if any(x.kind in ("deferred", "external") for x in other):
            return Scope("preserve", reason="存在其他设备或非即时约束，禁止自动调节")
        if any(x != implicit[0] for x in implicit) or any(x.kind == "query" for x in other):
            return Scope("clarify", reason="调节对象或方向存在冲突")
        return implicit[0]
    return other[-1] if other else Scope("unknown", reason="没有明确的本机写入依据")


def valid_write_args(tool: str, args: Dict[str, Any]) -> bool:
    """拒绝多余参数、布尔数值和越界值，避免执行器隐式强转或裁剪造成意外。"""
    if not isinstance(args, dict) or len(args) != 1:
        return False
    if tool in ADJUSTMENTS:
        key, val = next(iter(args.items()))
        return type(val) is int and (
            (key == "level" and 0 <= val <= 100) or (key == "delta" and 0 < abs(val) <= 100)
        )
    if tool == CHANNEL:
        val = args.get("channel")
        return isinstance(val, str) and bool(val.strip()) and channel_id(val) == normalize_channel_name(val)
    if tool == POWER:
        return args.get("action") in ("off", "on", "standby")
    if tool == WIFI:
        return type(args.get("enabled")) is bool
    return False


def candidate_matches(scope: Scope, tool: str, args: Dict[str, Any], config: Any) -> tuple[bool, str]:
    """只比较，不修正、补全或执行候选。"""
    if scope.kind not in ("explicit", "direction", "implicit", "confirmed"):
        return False, scope.reason or "原话未授权立即执行"
    if tool != scope.tool:
        return False, "候选工具与原话指向的设备或操作不一致"
    if scope.kind in ("implicit", "confirmed", "direction"):
        delta = args.get("delta")
        if scope.kind == "implicit" and config.implicit_policy == "ask_first":
            return False, "当前策略要求先确认隐含调节"
        if type(delta) is not int or delta * scope.args["delta"] <= 0:
            return False, "候选调节方向错误或把相对调节改成了绝对值"
        if scope.kind == "confirmed" and abs(delta) != (
            scope.confirmed_step or config.implicit_default_step
        ):
            return False, "与上轮确认的调节幅度不符"
        if abs(delta) > config.implicit_max_abs_delta:
            return False, "超过未指定幅度时允许的单次步长上限"
    elif tool == CHANNEL:
        if channel_id(args["channel"]) != channel_id(scope.args["channel"]):
            return False, "候选频道与用户指定的频道不一致"
    elif scope.args != args:
        return False, "候选参数与原话的操作、方向或数值不一致"
    return True, "原话与候选动作一致"
