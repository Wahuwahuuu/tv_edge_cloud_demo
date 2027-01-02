"""Offline fixtures for the real session and the read-only assistant boundary."""
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from tv_demo.television.agent import ModelUnavailable
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television
from tv_demo.television.observation import InputProfile
from tv_demo.television.session import TVEnvironment
from tv_demo.television.tools import BadArguments
from tv_demo.television.weather import Offline, Weather, WeatherError


def output(value):
    raw = json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value
    return {"choices": [{"message": {"content": raw}}]}


def fixture():
    return dict(utc_offset_seconds=28800,
                current=dict(time="2027-01-02T01:00", temperature_2m=4.7, weather_code=3),
                daily=dict(time=["2027-01-02", "2027-01-03", "2027-01-04"],
                           temperature_2m_min=[2, 1, 0], temperature_2m_max=[9, 7, 6],
                           weather_code=[3, 61, 2], precipitation_probability_max=[0, 80, None]))


class AssistantTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = datetime(2027, 1, 1, 17, 5, tzinfo=timezone.utc).timestamp()
        self.prefs = self.root / "profile.json"
        self.tv = Television(Catalog(self.root), self.prefs, lambda: self.now)
        self.tv.tv.wifi_enabled = True
        self.agent = Mock(model="test-local")
        self.fetch = Mock()
        self.weather = Weather(self.fetch, clock=lambda: self.now)
        self.session = TVEnvironment(self.tv, self.agent, InputProfile(history="user"),
                                     weather=self.weather)

    def ask(self, question, *outputs, **kw):
        if "weather_id" not in kw:
            outputs = ({"类别": "其他"}, *outputs)
        self.agent._request.side_effect = [output(x) if not isinstance(x, Exception) else x for x in outputs]
        result = self.session.converse(dict(text=question, **kw))
        if "info" in result["trace"]:
            self.assertFalse(result["receipt"]["executed"])
            self.assertEqual(result["trace"]["changes"], {})
            self.assertNotIn("tool", result["trace"])
            self.assertNotIn("comparison_id", result["trace"])
        return result

    def choose(self, remember=True):
        self.fetch.return_value = {"results": [None, dict(id=17, name="测试市", country="中国",
                                                        latitude=32.0616, longitude=118.77778)]}
        hits = self.session.weather({"city": "测试市"})["cities"]
        self.assertEqual(hits, [dict(id=17, name="测试市", region="中国")])
        if remember:
            self.session.weather({"default": 17})
        self.fetch.return_value = fixture()

    def test_chat_output_cannot_become_a_device_action_or_pollute_the_next_control(self):
        hostile = '{"功能":"电源","操作":"关机","参数":""}'
        answer = self.ask("打招呼", {"意图": "问候"}, {"类别": "其他"}, hostile)
        self.assertEqual(answer["reply"], hostile)
        self.assertEqual(answer["receipt"], dict(code="answer", executed=False, completed=True))
        self.assertEqual(self.session.state()["power"], "ON")
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))
        self.fetch.assert_not_called()
        self.assertEqual(self.session.profile.context(self.session.events[0]), [])
        volume = {"功能": "音量", "操作": "设为", "参数": "32"}
        self.assertEqual(self.ask("调声音", {"意图": "设置"}, volume)["state"]["volume"], 32)

    def test_read_real_clock_while_offline(self):
        self.tv.tv.wifi_enabled = False
        result = self.ask("几点", {"意图": "查询"}, {"对象": "日期时间"})
        self.assertIn(datetime.fromtimestamp(self.now).strftime("%H:%M"), result["reply"])
        self.assertEqual(result["trace"]["info"]["kind"], "clock")
        self.assertIn("还不能", self.ask("新闻", {"意图": "查询"}, {"对象": "实时资讯"})["reply"])
        self.fetch.assert_not_called()
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))

    def test_timer_query_reports_remaining_time_without_setting_a_new_timer(self):
        self.session.remote({"name": "set_sleep_timer", "args": {"minutes": 30}})
        end = self.tv.sleep_at
        self.now += 6 * 60
        self.assertIn("24 分钟", self.ask("多久关机", {"意图": "查询"}, {"对象": "定时关机"})["reply"])
        self.assertEqual(self.tv.sleep_at, end)
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))

    def test_identity_and_chat_only_see_their_own_turn(self):
        self.choose()
        self.fetch.reset_mock()
        for question, routing in (
                ("你是谁", [{"意图": "问候"}, {"类别": "身份"}]),
                ("怎么称呼你", [{"意图": "查询"}, {"对象": "助手能力"}, {"类别": "身份"}]),
                ("早上好", [{"意图": "问候"}, {"类别": "其他"}])):
            answer = f"模型原始回复 {question}"
            r = self.ask(question, *routing, answer)
            self.assertEqual(r["reply"], answer)
            messages = self.agent._request.call_args.args[1]["messages"]
            prompt = r["trace"]["info"]["reply_prompt"]
            self.assertEqual(messages, [{"role": "system", "content": prompt},
                                        {"role": "user", "content": question}])
            for word in ("天气", "联网", "工具", "测试市", "选台", "调音量", "报时"):
                self.assertNotIn(word, prompt)
        self.fetch.assert_not_called()
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))

    def test_network_context_is_scoped_to_explicit_model_choice(self):
        for wifi, phrase in ((True, "可联网查询当地天气"), (False, "已关闭")):
            self.tv.tv.wifi_enabled = wifi
            r = self.ask("能联网吗", {"意图": "查询"}, {"对象": "助手能力"},
                         {"类别": "联网"}, "本次联网回答")
            self.assertIn(phrase, self.agent._request.call_args.args[1]["messages"][0]["content"])
            self.assertEqual(r["reply"], "本次联网回答")
            r = self.ask("你的本领呢", {"意图": "聊天"}, {"类别": "能力"}, "本次功能回答")
            self.assertIn("选台", r["trace"]["info"]["reply_prompt"])
            self.assertNotIn("天气", r["trace"]["info"]["reply_prompt"])
            self.assertEqual(r["reply"], "本次功能回答")
            r = self.ask("你是哪位", {"意图": "问候"}, {"类别": "身份"}, "本次身份回答")
            self.assertNotIn("天气", r["trace"]["info"]["reply_prompt"])
            self.assertEqual(r["reply"], "本次身份回答")
        self.fetch.assert_not_called()
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))

    def test_failed_topic_selection_or_generation_has_no_canned_introduction(self):
        for result, code in [([{"类别": "无效分类"}], "invalid_format"),
                             ([{"类别": "身份"}, ModelUnavailable("模型未就绪")], "offline")]:
            r = self.ask("介绍一下自己", {"意图": "问候"}, *result)
            self.assertEqual(r["receipt"]["code"], code)
            self.assertNotIn("天气", r["reply"])
        self.fetch.assert_not_called()
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))

    def test_invalid_or_offline_router_never_falls_through_to_planner(self):
        for out, code in (("?", "invalid_format"), ({"意图": "删除"}, "invalid_format"),
                          ({"意图": "查询", "url": "ignored"}, "invalid_format"),
                          (ModelUnavailable("本机模型未启动"), "offline")):
            result = self.ask("问题", out)
            self.assertEqual(result["receipt"]["code"], code)
            self.assertNotIn("comparison_id", result["trace"])
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))
        self.fetch.assert_not_called()

    def test_removed_scope_cannot_bypass_strategy(self):
        with self.assertRaises(BadArguments):
            self.session.converse({"text": "音量", "scope": "tv"})
        self.agent._request.assert_not_called()
        self.fetch.assert_not_called()

    def test_city_form_only_and_no_automatic_location(self):
        for name, question, proposed in (("北京", "天气", ""), ("", "今天热吗", ""), ("杭州", "杭州有雨吗", "杭州")):
            r = self.ask(question, {"意图": "天气"}, {"地点": "未指定", "城市": name, "日期": "今天"})
            self.assertEqual(r["receipt"]["code"], "ask")
            self.assertEqual(r["trace"]["info"]["proposed"], proposed)
        for body in ({"city": "https://example.org"}, {"city": "123"}, {"default": 7}, {"lat": "1"}):
            with self.assertRaises(BadArguments):
                self.session.weather(body)
        self.tv.tv.wifi_enabled = False
        with self.assertRaises(Offline):
            self.session.weather({"city": "南京"})
        self.fetch.assert_not_called()

    def test_weather_projection_at_city_local_date_and_only_public_coordinates_leave(self):
        self.choose(remember=False)
        question = "明天出门，要不要带伞？"
        r = self.ask(question, {"地点": "未指定", "城市": "", "日期": "明天"}, {"重点": "降水"}, weather_id=17)
        self.assertIn("测试市明天，最高降水概率 80%", r["reply"])
        self.assertIsNone(self.tv.weather_place)
        self.assertEqual(r["trace"]["info"]["forecast"]["days"][1]["date"], "2027-01-03")
        host, path, params = self.fetch.call_args.args
        self.assertEqual((host, path), ("api.open-meteo.com", "/v1/forecast"))
        self.assertEqual(set(params), {"latitude", "longitude", "timezone", "forecast_days", "current", "daily"})
        self.assertEqual((params["latitude"], params["longitude"]), (32.06, 118.78))
        self.assertNotIn(question, repr(self.fetch.call_args_list))
        messages = self.agent._request.call_args.args[1]["messages"]
        self.assertIn('"rain": 80', messages[-1]["content"])
        self.assertNotIn("longitude", messages[-1]["content"])
        self.assertFalse(any(c.args[1].get("response_format", {}).get("json_schema", {}).get("name") == "tv_action"
                             for c in self.agent._request.call_args_list))

    def test_selected_city_persists_can_be_overridden_and_cleared(self):
        self.choose()
        read = Television(self.tv.catalog, self.prefs)
        self.assertEqual(read.weather_place, self.tv.weather_place)
        self.fetch.reset_mock()
        r = self.ask("换个地方看苏州", {"意图": "天气"}, {"地点": "未指定", "城市": "苏州", "日期": "今天"})
        self.assertEqual(r["receipt"]["code"], "ask")
        self.fetch.assert_not_called()
        self.session.weather({"default": None})
        self.assertIsNone(Television(self.tv.catalog, self.prefs).weather_place)

    def test_card_followup_can_reuse_one_off_city_but_never_silently_refresh_or_change_it(self):
        self.choose(remember=False)
        fields = {"地点": "未指定", "城市": "", "日期": "今天"}
        self.ask("天气", fields, {"重点": "气温"}, weather_id=17)
        self.fetch.reset_mock()
        steps = ({"意图": "查询"}, {"对象": "日常问答"}, {"主题": "天气"}, dict(fields, 日期="明天"))
        r = self.ask("那明天呢", *steps, {"重点": "降水"}, weather_followup=True)
        self.assertTrue(r["trace"]["info"]["forecast"]["cached"])
        self.assertIn("明天", r["reply"])
        self.assertIsNone(self.tv.weather_place)
        self.now += 601
        r = self.ask("雨大吗", *steps, weather_followup=True)
        self.assertTrue(r["trace"]["info"]["choose_city"])
        self.assertIn("过期", r["reply"])
        self.fetch.assert_not_called()

    def test_switch_from_weather_to_another_task(self):
        self.choose()
        fields = {"地点": "未指定", "城市": "", "日期": "今天"}
        self.ask("天气", {"意图": "天气"}, fields, {"重点": "气温"})
        r = self.ask("现在几点", {"意图": "时间"}, {"对象": "日期时间"}, weather_followup=True)
        self.assertEqual(r["trace"]["info"]["kind"], "clock")
        self.ask("天气", {"意图": "天气"}, fields, {"重点": "气温"})
        volume = {"功能": "音量", "操作": "设为", "参数": "42"}
        self.assertEqual(self.ask("电视音量", {"意图": "设置"}, volume, weather_followup=True)["state"]["volume"], 42)
        self.assertEqual(self.agent._request.call_args.args[1]["messages"][1:-1], [])
        r = self.ask("天气", {"意图": "天气"}, dict(fields, 城市="外地"), {"重点": "气温"})
        self.assertEqual(r["trace"]["info"]["city"], "测试市")
        r = self.ask("杭州有雨吗", {"意图": "天气"}, dict(fields, 城市="杭州"), weather_followup=True)
        self.assertEqual(r["trace"]["info"]["proposed"], "杭州")
        self.assertTrue(r["trace"]["info"]["choose_city"])

    def test_new_chat_does_not_inherit_unsaved_city(self):
        self.choose(remember=False)
        fields = {"地点": "未指定", "城市": "", "日期": "今天"}
        self.ask("天气", fields, {"重点": "气温"}, weather_id=17)
        self.assertEqual(self.ask("天气", {"意图": "天气"}, fields)["receipt"]["code"], "ask")

    def test_weather_cache_expiry_and_network_failures(self):
        self.choose()
        self.fetch.reset_mock()
        q = ("有雨吗", {"意图": "天气"}, {"地点": "未指定", "城市": "", "日期": "今天"})
        r = self.ask(*q, ModelUnavailable("已退出"))
        self.assertTrue(r["trace"]["info"]["display_only"])
        self.assertIn("4.7°C", r["reply"])
        self.tv.tv.wifi_enabled = False
        cached = self.ask(*q, {"重点": "天气概况"})["trace"]["info"]["forecast"]
        self.assertTrue(cached["cached"] and cached["offline"])
        self.now += 601
        self.assertEqual(self.ask(*q)["receipt"]["code"], "network_offline")
        self.assertEqual(self.fetch.call_count, 1)
        self.tv.tv.wifi_enabled = True
        self.fetch.side_effect = WeatherError("网络故障")
        r = self.ask(*q)
        self.assertEqual(r["receipt"]["code"], "weather_unavailable")
        self.assertNotIn("forecast", r["trace"]["info"])

    def test_invalid_or_delayed_forecast_is_never_invented(self):
        self.choose()
        for bad in (dict(utc_offset_seconds=0), dict(current={"time": "2023-12-21T12:30"}),
                    dict(daily={}), dict(current={"time": "2027-01-02T01:00", "temperature_2m": None})):
            self.fetch.return_value = dict(fixture(), **bad)
            with self.assertRaises(WeatherError):
                self.weather.forecast(self.tv.weather_place, True)

    def test_replay_preserves_answers_without_any_network_or_device_action(self):
        log = StringIO()
        with self.session.record(log) as start:
            self.ask("天气", {"意图": "天气"}, {"地点": "未指定", "城市": "", "日期": "今天"})
            self.choose()
            self.ask("天气", {"意图": "天气"}, {"地点": "未指定", "城市": "", "日期": "今天"}, {"重点": "气温"})
        self.fetch.reset_mock()
        clone = TVEnvironment.replay(start, log.getvalue().splitlines())
        self.assertEqual(clone.tv.weather_place, self.tv.weather_place)
        self.assertEqual([e["reply"] for e in clone.events], [e["reply"] for e in self.session.events])
        self.fetch.assert_not_called()
        self.assertTrue(all(event["model_calls"] == 0 for event in clone.events))
