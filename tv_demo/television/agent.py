"""Local model → typed TV tool. No test cases, mock planner or scripted replies."""
from __future__ import annotations

import http.client
import json
import re
import time

from tv_demo.runtime.agent_runtime import check_prewrite_permission_gate, RuntimeConfig
from tv_demo.runtime.tv_policy import (EXTERNAL, FUTURE, NEGATIVE, NUM, POWER_WORD, channel_in,
                                      compact, inspect_request, number, question)
from . import model_tools
from .device import Command, HARDWARE, Unavailable

PURE = "pure"
GUARDED = "guarded"

TOOLS = {
    "音量 亮度": "设为 增加 降低 查询",
    "静音 WiFi": "打开 关闭 查询",
    "电源": " ".join(actions for actions, _ in model_tools.MENU["电源"]),
    "频道": "切换 下一台 上一台 返回原频道 查询",
    "播放": "播放 暂停 继续 快进 快退 从头播放 查询",
    "收藏": "收藏 取消收藏",
    "页面": " ".join(actions for actions, _ in model_tools.MENU["页面"]),
    # This mode picks a feature first. Offer one verb per effect within 直播.
    "直播": "打开直播 打开直播节目单",
    "其它": "追问 保持不变 查询",
}
READ_TOOLS = {"电视 音量 亮度 电源 WiFi 定时关机": "查询状态", "频道 节目": "查询节目"}
PAGES = {**model_tools.PAGES, "直播": "guide"}
PROGRAMME_QUESTION = re.compile(r"哪[台部首档集套]|多长时间|放的啥|播的啥|还剩多久|什么节目")
JUMP_TIME = re.compile(r"(" + NUM + r")(分钟|秒)")
SLEEP_TIME = re.compile(r"(半|" + NUM + r")(?:个)?(小时|钟头|分钟|分)")


def review_reason(reason):
    # The old benchmark has no timer. This television does, but immediate power
    # changes are still forbidden when reviewing a deferred request.
    return reason.replace("本机没有定时工具，禁止立即执行", "延时请求不能立即执行")


def schema(tools, *, numeric=True, action_first=False):
    branches = []
    for objects, actions in tools.items():
        if objects in ("直播", "电源", "页面"):
            # The same typed durations and live tools are available in either mode.
            for branch in model_tools.RESPONSE_FORMAT["json_schema"]["schema"]["oneOf"]:
                fields = branch["properties"]
                if fields["功能"]["enum"] != [objects]:
                    continue
                allowed = [a for a in fields["操作"]["enum"] if a in actions.split()]
                if not allowed:
                    continue
                fields = {**fields, "操作": {"enum": allowed}}
                if not action_first:
                    fields = {k: fields[k] for k in ("功能", "操作", "参数")}
                branches.append({**branch, "properties": fields, "required": list(fields)})
            continue
        argument = {"type": "string"}
        if objects == "音量 亮度":
            # Do not let the model invent a magnitude when none was specified.
            # The direction is still a model choice. The API's empty argument
            # means a single small increment, never an absolute target.
            argument = ({"type": "string", "pattern": r"^([0-9]{1,3}|[零一二两三四五六七八九十百]{1,4})$"}
                        if numeric else {"const": ""})
        fields = {"功能": {"enum": objects.split()}, "操作": {"enum": actions.split()},
                  "参数": argument}
        if action_first:
            fields = {key: fields[key] for key in ("操作", "功能", "参数")}
        branches.append({
            "type": "object",
            "properties": fields, "required": list(fields), "additionalProperties": False,
        })
    return {"type": "json_schema", "json_schema": {"name": "tv_action", "strict": True,
                                                    "schema": {"oneOf": branches}}}


class ModelUnavailable(RuntimeError):
    pass


class InvalidPlan(ModelUnavailable):
    """The model answered, but the output was not a supported JSON plan."""
    def __init__(self, raw):
        super().__init__("模型返回的工具格式无效，电视保持原状")
        self.raw = raw


class LocalAgent:
    """Only talks to the configured loopback port. No fallback on model errors."""
    def __init__(self, port, model="Qwen3-0.6B-Q8_0", process=None):
        self.port = port
        self.model = model
        self._starting = process

    @property
    def loading(self):
        process = self._starting
        return process is not None and process.poll() is None

    def _request(self, path, data=None, timeout=35):
        if not self.port:
            raise ModelUnavailable("本机模型未启动，可使用遥控器")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            body = json.dumps(data, ensure_ascii=False).encode() if data else None
            conn.request("POST" if data else "GET", path, body, {"Content-Type": "application/json"})
            res = conn.getresponse()
            if res.status != 200:
                if res.status == 503 and self.loading:
                    raise ModelUnavailable("本机模型正在加载，就绪后请重新发送")
                raise ModelUnavailable(f"本机推理服务返回 {res.status}，未执行")
            response = json.loads(res.read())
            self._starting = None
            return response
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if self.loading:
                raise ModelUnavailable("本机模型正在加载，就绪后请重新发送") from exc
            raise ModelUnavailable("本机模型暂未连接，可继续使用遥控器") from exc
        finally:
            conn.close()

    def online(self):
        try:
            models = self._request("/v1/models", timeout=1)
            return any(item.get("id") == self.model for item in models.get("data", []))
        except (ModelUnavailable, TypeError, AttributeError):
            return False

    def propose(self, query, observation, history, muted=False, mode=PURE):
        if mode == PURE:
            return self._fixed_menu(query, observation, history, muted)
        if mode != GUARDED:
            raise Unavailable("未知助手模式")
        return self._propose_guarded(query, observation, history, muted)

    def _fixed_menu(self, query, observation, history, muted):
        if muted:
            observation += "，电视静音中"
        messages = [{"role": "system", "content": model_tools.PROMPT}]
        messages.extend(history[-2:])
        messages.append({"role": "user", "content": observation + "\n用户：" + query})
        return self._infer(messages, action_first=True)

    def _propose_guarded(self, query, observation, history, muted):
        """Original interactive prompt, pre-filter and conditional second attempt."""
        scope = inspect_request(query, history)
        read_only = scope.kind == "query" or PROGRAMME_QUESTION.search(query)
        clarification = bool(history and history[-1]["content"].endswith("？"))
        if not read_only and FUTURE.search(query) and (POWER_WORD.search(query) or "睡眠" in query):
            # Keep the full tool menu and let the model decide. The guard only
            # verifies the returned operation and amount, never supplies either.
            result = self._fixed_menu(query, observation, history if clarification else [], muted)
            result["prefilter"] = {"kind": scope.kind, "read_only": False, "menu": "full",
                                   "reason": "定时请求 · 核对关机方式与时长"}
            return result
        tools = dict(READ_TOOLS if read_only else TOOLS)
        if "静音 WiFi" in tools:
            tools["WiFi"] = tools.pop("静音 WiFi")
            tools["静音"] = "关闭" if muted else "打开"
        if muted:
            observation += "，电视静音中"
        instructions = "；".join(k + "(" + v + ")" for k, v in tools.items())
        if read_only:
            prompt = ("你是电视助手，请选择要查询的对象。功能和操作：" + instructions +
                      "。电视查询全部状态，节目查询当前影片，频道查询节目单。"
                      "参数只填用户明确提到的频道名，否则留空。")
        else:
            prompt = ("你是智能电视助手，选择功能和操作，提取参数。功能和操作：" + instructions +
                      "。参数只填用户指定的数字、频道名、片名或搜索词。频道参数填电视台名。"
                      "播放参数只填节目名称或分类名称。页面操作只用于浏览。想知道信息选查询。"
                      "数值指定目标用设为，变化量才用增加或降低。"
                      "播放操作中，前进指定秒数选快进，后退指定秒数选快退。"
                      "定时关机填时长，保留单位。打开直播直接播放任意频道，节目单用于浏览。")
        # Unrelated previous values can be copied as new arguments by very small models.
        # Only send a previous turn when the agent explicitly asked for clarification.
        messages = [{"role": "system", "content": prompt}]
        if clarification:
            messages.extend(history[-2:])
        messages.append({"role": "user", "content": observation + "\n用户：" + query})
        numeric = clarification or bool(re.search(NUM, compact(query)))
        if scope.kind in ("implicit", "direction"):
            numeric = False
        result = self._infer(messages, tools, numeric)
        # An explicit request but no device proposal. Ask the same model once
        # with the same choices, serialising the action first. Neither the
        # expected tool nor a target value is supplied. Never retry a veto.
        if scope.kind == "explicit" and result["plan"]["功能"] == "其它":
            first = result
            result = self._infer(messages, tools, numeric, action_first=True)
            result["attempts"] = [first, dict(result)]
            result["ms"] += first["ms"]
            result["tokens"] = (result["tokens"] or 0) + (first["tokens"] or 0)
        # Show the evidence behind a restricted menu separately from the model's proposal.
        result["prefilter"] = {"kind": scope.kind, "tool": scope.tool, "args": scope.args,
                               "reason": review_reason(scope.reason), "read_only": bool(read_only), "numeric": numeric}
        return result

    def _infer(self, messages, tools=None, numeric=True, action_first=False):
        start = time.monotonic()
        result = self._request("/v1/chat/completions", {
            "model": self.model, "messages": messages, "temperature": 0, "seed": 42,
            "max_tokens": 100, "stream": False,
            "response_format": (model_tools.RESPONSE_FORMAT if tools is None else
                                schema(tools, numeric=numeric, action_first=action_first)),
        })
        raw = None
        try:
            raw = result["choices"][0]["message"]["content"]
            plan = json.loads(raw)
            if (not isinstance(plan, dict) or set(plan) != {"功能", "操作", "参数"}
                    or not all(isinstance(value, str) for value in plan.values())):
                raise ValueError
            kind, action = plan["功能"], plan["操作"]
            valid = ((kind, action) in model_tools.ARGUMENTS if tools is None else
                     any(kind in k.split() and action in v.split() for k, v in tools.items()))
            if not valid:
                raise ValueError
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise InvalidPlan(raw) from exc
        usage = result.get("usage")
        return {"model": self.model, "id": result.get("id"), "plan": plan,
                "order": "操作优先" if action_first else "功能优先",
                "ms": round((time.monotonic() - start) * 1000),
                "tokens": usage.get("completion_tokens") if isinstance(usage, dict) else None}


def integer(arg):
    match = re.fullmatch(r"(" + NUM + r")(?:格|级|秒|%|档)?", compact(arg))
    if not match:
        raise Unavailable("没有识别到明确的数值，请再说一次")
    return number(match[1])


def lookup_channel(catalog, label):
    chosen = catalog.channel(label) or catalog.channel(channel_in(label) or "")
    if not chosen and label:
        matches = [c for c in catalog.channels.values() if c.name.endswith(" " + label)]
        chosen = matches[0] if len(matches) == 1 else None
    return chosen


def resolve(plan, catalog, focus=""):
    """Original guarded mapping, including defaults, aliases and playback lookup."""
    feature, verb, arg = (plan[k].strip() for k in ("功能", "操作", "参数"))
    arg = arg.strip("《》“”")
    if feature in ("直播", "电源"):
        command = model_tools.schedule_or_live(verb, arg)
        if command:
            return command
    if verb.startswith("查询"):
        target = lookup_channel(catalog, arg) if feature in ("频道", "节目") or channel_in(arg) else None
        if channel_in(arg) and not target:
            raise Unavailable("节目单中没有找到指定频道")
        return Command("status", {"channel": target.name} if target else {"field": feature})
    if feature == "其它":
        return Command("ask" if verb == "追问" else "hold", {})
    if feature in ("音量", "亮度"):
        name = "set_volume" if feature == "音量" else "set_brightness"
        if verb == "设为":
            return Command(name, {"level": integer(arg)})
        step = RuntimeConfig().implicit_default_step if not arg else integer(arg)
        return Command(name, {"delta": step if verb == "增加" else -step})
    if feature in ("WiFi", "静音"):
        return Command("toggle_wifi" if feature == "WiFi" else "mute", {"enabled": verb == "打开"})
    if feature == "电源":
        return Command("power_control", {"action": {"开机": "on", "关机": "off", "待机": "standby"}[verb]})
    if feature == "频道" and verb != "切换":
        if verb == "返回原频道":
            return Command("return_channel", {})
        return Command("step_channel", {"step": 1 if verb == "下一台" else -1})
    if feature == "收藏":
        return Command("favorite", {"id": focus, "enabled": verb == "收藏"})
    if feature == "页面":
        if verb == "设置":
            return Command("settings", {})
        return Command("navigate", {"page": PAGES[verb], "keyword": arg if verb == "搜索" else ""})
    if verb in ("快进", "快退"):
        if arg.endswith("分钟"):
            seconds = 60 * integer(arg[:-2])
        else:
            seconds = integer(arg) if arg not in ("", "快进", "快退") else 10
        return Command("skip", {"seconds": seconds if verb == "快进" else -seconds})
    if verb in ("暂停", "继续", "从头播放"):
        return Command({"暂停": "pause", "继续": "resume", "从头播放": "restart"}[verb], {})
    # The playback tool accepts both broadcast names and library titles.
    if feature == "播放" and arg:
        target = model_tools.watch_target(catalog, arg)
        if target:
            return target
    channel = lookup_channel(catalog, arg)
    if channel:
        return Command("switch_channel", {"channel": channel.name})
    if arg == "直播":
        return Command("play_live", {})
    if arg in PAGES:
        return Command("navigate", {"page": PAGES[arg]})
    if feature == "频道":
        raise Unavailable("没有找到这个频道，请换一个频道名")
    if arg in ("", "当前", "这个", "这部", "选中", "播放") and focus:
        return Command("watch", {"id": focus})
    matches = catalog.matches(arg) if arg else []
    if len(matches) == 1:
        return Command("watch", {"id": matches[0].id})
    if matches:
        return Command("navigate", {"page": "search", "keyword": arg})
    raise Unavailable("没有找到匹配的节目，请换个片名或关键词")


def authorize(command, query, history, previous, catalog=None):
    """Review only. A rejected proposal never turns into a different write."""
    name, args = command.name, command.args
    if name in ("status", "ask", "hold"):
        return
    if name == "switch_channel" and catalog is not None:
        # A bound tune command contains a canonical name, not the model's raw
        # argument. Check its identity against the same dial as the player.
        channel = catalog.channel(args.get("channel"))
        if not channel or args != {"channel": channel.name}:
            raise Unavailable("频道不在本机节目单内")
        if not catalog.channel_names.permits(channel, query, previous):
            raise Unavailable("没有明确要求现在切换到「" + channel.name + "」")
        return
    if name in ("power_control", "set_sleep_timer") and re.search(
            r"(?:等到?|当|如果|一旦|要是)[^，。！？,]{1,24}(?:再|就|才|的时候)",
            SLEEP_TIME.sub("", query)):
        raise Unavailable("这台电视只能按时长关机，不能等待外部事件")
    if name in HARDWARE:
        plan = {"intent_type": "local_control", "planned_tool": name, "planned_args": args,
                "missing_info": [], "verify_tools": []}
        ok, why = check_prewrite_permission_gate(
            plan, name, set(), user_query=query, candidate_args=args, config=RuntimeConfig(backend="live"),
            history=history, previous_channel=previous)
        if not ok:
            raise Unavailable(review_reason(why.replace("写前门控拦截：", "")))
        return
    q = compact(query)
    if name in ("set_sleep_timer", "cancel_sleep_timer"):
        # Guarded mode independently checks the duration. It never fills or fixes it.
        cancel = name == "cancel_sleep_timer"
        text = q.replace("取消", "") if cancel else q
        if (EXTERNAL.search(q) or NEGATIVE.search(text) or question(q) or
                not re.search("关机|关闭电视|关电视|关掉电视|睡眠定时", q)):
            raise Unavailable("没有明确授权更改本机定时关机")
        if cancel:
            if "取消" not in q or not re.search("定时|倒计时|延时|预约", q):
                raise Unavailable("没有明确要求取消定时")
            return
        times = SLEEP_TIME.findall(q)
        if len(times) != 1:
            raise Unavailable("请明确指定一个关机时长")
        value, unit = times[0]
        minutes = (0.5 if value == "半" else number(value)) * (60 if unit in ("小时", "钟头") else 1)
        if args["minutes"] != minutes:
            raise Unavailable("定时关机时长与原话不一致")
        return
    if name == "mute" and not args["enabled"]:
        q = q.replace("取消静音", "恢复声音")
    if name == "favorite" and not args["enabled"]:
        q = q.replace("取消收藏", "移除收藏")
    scope = inspect_request(q, history, previous)
    if name == "navigate" and scope.tool in HARDWARE and scope.kind == "explicit":
        raise Unavailable("模型选了页面跳转，与你要操作的设备功能不符")
    # A request to pause now may mention resuming later in a separate clause.
    # It only authorises the immediate pause, never a timer or a second action.
    if name == "pause" and not NEGATIVE.search(q) and not EXTERNAL.search(q):
        first = re.split(r"[,。!;\n]", q, maxsplit=1)[0]
        if "暂停" in first and not FUTURE.search(first):
            q = first
    if (EXTERNAL.search(q) or FUTURE.search(q) or NEGATIVE.search(q) or PROGRAMME_QUESTION.search(q)
            or question(q) or inspect_request(q, history).kind in ("external", "deferred", "preserve")):
        raise Unavailable("这句话没有授权立即操作电视")
    if name in ("play_live", "step_channel", "return_channel") and catalog is not None:
        if catalog.channel_names.mentions_channel(q):
            raise Unavailable("你指定了频道，不能改用随机直播或上下换台")
    if name == "play_live" and (channel_in(q) or "节目单" in q or not re.search("直播|频道|换.*台|看.*台", q)):
        raise Unavailable("没有明确请求收看任意直播频道")
    if name in ("pause", "resume", "restart", "skip", "watch"):
        jump = JUMP_TIME.search(q)
        if name != "skip" and jump and re.search("跳|进|退|倒|回|向前|向后", q):
            raise Unavailable("识别到时间跳转，播放器操作不一致")
        if name == "skip":
            seconds = args["seconds"]
            if jump and abs(seconds) != number(jump[1]) * (60 if jump[2] == "分钟" else 1):
                raise Unavailable("跳转时间不一致")
            if (seconds < 0 and "快进" in q) or (seconds > 0 and re.search("退|倒回", q)):
                raise Unavailable("跳转方向不一致")
            if not re.search("进|退|倒|跳|向前|向后|往前|往后", q):
                raise Unavailable("没有明确的跳转请求")
        if name == "resume" and not re.search("继续|接着|恢复|接上|播放|接下来|接下去", q):
            raise Unavailable("没有明确的继续播放请求")
        if name == "pause" and not re.search("停|等一|缓一", q):
            raise Unavailable("没有明确的暂停请求")
        if name == "restart" and not re.search("重|开头|从头|最初|开始|起点", q):
            raise Unavailable("没有明确的从头播放请求")
    if name == "mute" and not re.search("静音|声音|音量|出声", q):
        raise Unavailable("没有明确的静音请求")
    if name == "mute" and args["enabled"] == bool(re.search("取消|解除|关掉静音|关闭静音|静音关|恢复|打开声音|出声", query)):
        raise Unavailable("静音状态无需改变")
    if name == "favorite" and not re.search("收藏|喜欢|存一下", q):
        raise Unavailable("没有明确的收藏请求")
    if name in ("step_channel", "return_channel") and not re.search("频道|台|换回|切回", q):
        raise Unavailable("没有明确的换台请求")
