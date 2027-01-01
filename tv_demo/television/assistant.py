"""A local model chooses TV or read-only assistance. Only TV can enter the device planner."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import time

from .agent import InvalidPlan, ModelUnavailable
from .weather import DAYS, Weather, WeatherError, city_text

INTENTS = "播放/控制/设置/查询/时间/天气/问候/聊天/知识"
INTENT = (f"你是智能电视的意图识别助手，根据用户输入选意图（{INTENTS}）。"
          "播放、换台、暂停和继续选播放；电视操作、收藏、定时、电源、导航选控制；音量亮度等选设置；查询电视状态选查询。"
          "询问当前日期和时刻选时间；询问气象、降雨、气温选天气；打招呼、问候、闲聊和知识问答选相应类别。")
SUBJECTS = "电视节目/电视状态/定时关机/天气/日期时间/实时资讯/助手能力/日常问答"
SUBJECT = (f"你是电视里的查询助手，选择用户真正想查的对象（{SUBJECTS}）。想观看节目或寻找视频、影片、频道选电视节目。"
           "声音、画面和设备状态选电视状态。关机时刻或剩余时长选定时关机。气象、降雨、冷热、气温度数或出行带伞选天气。"
           "查询当前的时刻、日期或星期选日期时间。新闻、股票、比赛结果选实时资讯。询问助手的身份、联网范围和功能选助手能力。"
           "普通闲聊和知识问题选日常问答。")
CHAT = ("你是 SparkLabTV 的本机电视助手。用自然亲切的中文简短回答用户，一两句话即可。"
        "你可以帮助选台、看电影、调节音量、查询本机时间。只有电视的天气工具能联网查天气，你不能自由浏览网页。"
        "当前只是聊天，不能声称已执行操作，不能编造实时信息。")
LOCATION = ("请阅读天气问题。先判断是否指定了城市（指定城市/未指定）。仅当存在明确地名时从原文提取城市，"
            "未指定时填空字符串。预报日期可选今天、明天、后天、其他，未提及默认为今天。")
HIGHLIGHT = ("你将收到用户问题与天气工具返回的真实数据。请选择最适合回答问题的重点（天气概况/气温/降水）。"
             "关心冷热选气温，关心下雨、带伞选降水，其余选天气概况。由电视显示工具给出的实际数值。")
FOLLOW_UP = ("用户上一轮看了当地天气。辨别现在的问题：询问天气、雨雪、出行、穿衣或其他日期预报选天气。"
             "询问当前钟点、日期、星期选时间。换话题、聊天和电视操作选其他。")


def _infer(agent, prompt, query, **options):
    """The control planner and free text never parse each other's output."""
    body = dict(model=agent.model, temperature=0, seed=42, stream=False,
                max_tokens=64 if options else 96,
                messages=[{"role": "system", "content": prompt}, {"role": "user", "content": query}])
    if options:
        properties = {k: ({"type": "string", "enum": v.split("/")} if v else {"type": "string"})
                      for k, v in options.items()}
        schema = dict(type="object", properties=properties, required=list(options), additionalProperties=False)
        body["response_format"] = dict(type="json_schema", json_schema=dict(name="choice", strict=True, schema=schema))
    response = agent._request("/v1/chat/completions", body)
    raw = None
    try:
        raw = response["choices"][0]["message"]["content"]
        if not isinstance(raw, str) or not raw.strip() or "<think>" in raw:
            raise ValueError
        if not options:
            return raw.strip()
        choice = json.loads(raw)
        if not isinstance(choice, dict) or set(choice) != set(options):
            raise ValueError
        for key, values in options.items():
            if not isinstance(choice[key], str) or (values and choice[key] not in values.split("/")):
                raise ValueError
        return choice
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise InvalidPlan(raw) from exc


def _clock(now):
    local = datetime.fromtimestamp(now).astimezone()
    weekday = "一二三四五六日"[local.weekday()]
    text = f"本机时间 {local:%H:%M}，{local.month} 月 {local.day} 日，星期{weekday}"
    if local.utcoffset() != timedelta(hours=8):
        beijing = local.astimezone(timezone(timedelta(hours=8)))
        text += f"。北京时间 {beijing:%m/%d %H:%M}"
    return text


def _report(name, forecast, day, focus):
    item = forecast["days"][day]
    temperatures = f'{item["low"]} 到 {item["high"]}°C'
    parts = {"天气概况": item["condition"], "气温": f"气温 {temperatures}"}
    if item["rain"] is not None:
        parts["降水"] = f'最高降水概率 {item["rain"]}%'
    if not day:
        parts["天气概况"] = f'目前{forecast["condition"]}，气温 {forecast["temperature"]:g}°C'
        parts["气温"] = f'全天 {temperatures}'
    first = parts.pop(focus, "")
    summary = "，".join(part for part in [first, *parts.values()] if part)
    return f"{name}{item['day']}，{summary}。"


class Assistant:
    def __init__(self, weather=None):
        self.weather = weather or Weather()

    def respond(self, agent, trace, state, clock, timer_status, preferred, city_id=None, previous=None):
        """Return None only for a positive TV route. No utterance matching or device calls."""
        query = trace["query"]
        start = time.monotonic()
        if city_id is None:
            prompt = "用户：" + query
            intent = _infer(agent, INTENT, prompt, 意图=INTENTS)["意图"]
            route = {"intent": intent}
            if intent in ("查询", "知识", "时间"):
                intent = _infer(agent, SUBJECT, prompt, 对象=SUBJECTS)["对象"]
                route["subject"] = intent
                if previous and route["intent"] == "查询" and intent in ("日常问答", "日期时间"):
                    topic = _infer(agent, FOLLOW_UP, prompt, 主题="天气/时间/其他")["主题"]
                    route["follow_up"] = topic
                    if topic == "天气":
                        intent = topic
        else:
            # The viewer selected a result on the city screen. It cannot turn into a TV operation.
            intent = "天气"
            route = {"selected": "天气"}
        trace["route"] = route
        route["ms"] = round((time.monotonic() - start) * 1000)
        if intent in ("播放", "控制", "设置", "电视节目", "电视状态"):
            return None
        info = {}
        trace.update(info=info, stage="information", observation="", input_history=[])
        if intent == "日期时间":
            info["kind"] = "clock"
            return "answer", _clock(clock())
        if intent == "定时关机":
            info["kind"] = "timer"
            return "answer", timer_status()
        if intent == "助手能力":
            info["kind"] = "capabilities"
            weather = "能通过电视联网查天气" if state()["wifi_enabled"] else "电视 Wi-Fi 已关闭，天气暂不更新"
            return "answer", f"我是 SparkLabTV 本机助手，可以控屏、聊天和报时。{weather}，不能自由浏览网页。"
        if intent == "实时资讯":
            info["kind"] = "unavailable"
            trace["failure"] = "unsupported"
            return "blocked", "暂时只能查时间和天气，还不能查询其他实时资讯。"
        if intent != "天气":
            info["kind"] = "chat"
            return "answer", _infer(agent, CHAT, query)
        info["kind"] = "weather"
        fields = _infer(agent, LOCATION, query, 地点="指定城市/未指定", 城市="", 日期="今天/明天/后天/其他")
        # Never geocode a generated word. Only pre-fill a visible city search form
        # with a literal argument. An explicit UI action authorizes any new city.
        name = city_text(fields["城市"])
        if name not in query or name == query:
            name = ""
        info.update(day=fields["日期"], proposed=name)
        place = self.weather.select(city_id) if city_id is not None else preferred
        reading = None
        if previous and city_id is None and (not name or name in (previous["city"], previous["city"] + "市")):
            reading = self.weather.recent(previous["city_id"], state()["wifi_enabled"])
            if reading:
                place = {"id": previous["city_id"], "name": previous["city"], "region": previous["region"]}
            elif not place or place["id"] != previous["city_id"]:
                info.update(choose_city=True, proposed=previous["city"])
                return "ask", "上次天气已过期，请确认要查询的城市"
        if fields["日期"] == "其他":
            trace["failure"] = "unsupported"
            return "blocked", "目前可以查今天、明天和后天的天气。"
        if city_id is None and (not place or (name and name not in (place["name"], place["name"] + "市"))):
            info["choose_city"] = True
            return "ask", "请确认天气城市" if name else "想查哪个城市的天气？"
        info["city"] = place["name"]
        info["city_id"] = place["id"]
        info["region"] = place["region"]
        try:
            reading = reading or self.weather.forecast(place, state()["wifi_enabled"])
        except WeatherError as exc:
            trace["failure"] = exc.code
            return "blocked", str(exc)
        day = DAYS.index(info["day"])
        info["forecast"] = reading
        # Send trusted numeric observations to the local model only. Render values
        # straight from the tool, even when the model is unavailable on this pass.
        facts = {"城市": place["name"], "预报": reading["days"][day]}
        if not day:
            facts.update(当前天气=reading["condition"], 当前气温=reading["temperature"])
        try:
            response = _infer(agent, HIGHLIGHT, "用户：" + query + "\n天气工具：" +
                              json.dumps(facts, ensure_ascii=False), 重点="天气概况/气温/降水")
            info["focus"] = response["重点"]
        except ModelUnavailable:
            info["focus"] = "天气概况"
            info["display_only"] = True
        return "answer", _report(place["name"], reading, day, info["focus"])
