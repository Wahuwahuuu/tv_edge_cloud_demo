"""Local model → typed TV tool. No test cases, mock planner or scripted replies."""
from __future__ import annotations

import http.client
import json
import re
import time

from tv_demo.runtime.agent_runtime import check_prewrite_permission_gate, RuntimeConfig
from tv_demo.runtime.tv_policy import (EXTERNAL, FUTURE, NEGATIVE, NUM, channel_in,
                                      compact, inspect_request, number, question)
from . import model_tools
from .device import Command, HARDWARE, Unavailable

PURE = "pure"
GUARDED = "guarded"

TOOLS = {
    "音量 亮度": "设为 增加 降低 查询",
    "静音 WiFi": "打开 关闭 查询",
    "电源": "关机 开机 待机 查询",
    "频道": "切换 下一台 上一台 返回原频道 查询",
    "播放": "播放 暂停 继续 快进 快退 从头播放 查询",
    "收藏": "收藏 取消收藏",
    "页面": "首页 直播 片库 收藏 设置 搜索",
    "其它": "追问 保持不变 查询",
}
READ_TOOLS = {"电视 音量 亮度 电源 WiFi": "查询状态", "频道 节目": "查询节目"}
PAGES = {"首页": "home", "直播": "guide", "片库": "library", "收藏": "saved", "搜索": "search"}
PROGRAMME_QUESTION = re.compile(r"哪[台部首档集套]|多长时间|放的啥|播的啥|还剩多久|什么节目")
JUMP_TIME = re.compile(r"(" + NUM + r")(分钟|秒)")


def schema(tools, *, numeric=True, action_first=False):
    branches = []
    for objects, actions in tools.items():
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
    def __init__(self, port, model="Qwen3-0.6B-Q8_0"):
        self.port = port
        self.model = model

    def _request(self, path, data=None, timeout=35):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            body = json.dumps(data, ensure_ascii=False).encode() if data else None
            conn.request("POST" if data else "GET", path, body, {"Content-Type": "application/json"})
            res = conn.getresponse()
            if res.status != 200:
                raise ModelUnavailable(f"本机推理服务返回 {res.status}，未执行")
            return json.loads(res.read())
        except (OSError, http.client.HTTPException, ValueError) as exc:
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
            if muted:
                observation += "，电视静音中"
            messages = [{"role": "system", "content": model_tools.PROMPT}]
            messages.extend(history[-2:])
            messages.append({"role": "user", "content": observation + "\n用户：" + query})
            return self._infer(messages, action_first=True)
        if mode != GUARDED:
            raise Unavailable("未知助手模式")
        return self._propose_guarded(query, observation, history, muted)

    def _propose_guarded(self, query, observation, history, muted):
        """Original interactive prompt, pre-filter and conditional second attempt."""
        scope = inspect_request(query, history)
        read_only = scope.kind == "query" or PROGRAMME_QUESTION.search(query)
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
                      "。参数只填用户指定的数字、频道名、片名或搜索词。想知道信息选查询。"
                      "数值指定目标用设为，变化量才用增加或降低。"
                      "播放操作中，前进指定秒数选快进，后退指定秒数选快退。")
        # Unrelated previous values can be copied as new arguments by very small models.
        # Only send a previous turn when the agent explicitly asked for clarification.
        messages = [{"role": "system", "content": prompt}]
        clarification = bool(history and history[-1]["content"].endswith("？"))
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
                               "reason": scope.reason, "read_only": bool(read_only), "numeric": numeric}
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
    channel = lookup_channel(catalog, arg) if feature == "频道" else catalog.channel(channel_in(arg) or "")
    if channel:
        return Command("switch_channel", {"channel": channel.name})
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


def authorize(command, query, history, previous):
    """Review only. A rejected proposal never turns into a different write."""
    name, args = command.name, command.args
    if name in ("status", "ask", "hold"):
        return
    if name in HARDWARE:
        plan = {"intent_type": "local_control", "planned_tool": name, "planned_args": args,
                "missing_info": [], "verify_tools": []}
        ok, why = check_prewrite_permission_gate(
            plan, name, set(), user_query=query, candidate_args=args, config=RuntimeConfig(backend="live"),
            history=history, previous_channel=previous)
        if not ok:
            raise Unavailable(why.replace("写前门控拦截：", ""))
        return
    q = compact(query)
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
