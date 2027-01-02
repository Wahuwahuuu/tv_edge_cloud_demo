"""One shared device and interchangeable strategies, exercised without inference."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tv_demo.television import agent, model_tools
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television, Unavailable
from tv_demo.television.session import TVEnvironment
from tv_demo.television.policies import BUILTINS, RAW_PROMPT, RAW_SCHEMA, Decision, RawPolicy
from tv_demo.television.tools import TOOLS
from tests.tv_fixtures import completion


def response(name, **args):
    return completion(dict(name=name, args=args))


class PolicyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        for key in ("spring", "hoops", "bunny"):
            (directory / (key + ".mp4")).touch()
            (directory / (key + ".json")).write_text('{"seconds": 60}')
        self.file = directory / "prefs.json"
        self.now = 100.0
        self.tv = Television(Catalog(directory), self.file, lambda: self.now)
        self.model = agent.LocalAgent(1)
        self.session = TVEnvironment(self.tv, self.model, policy=RawPolicy())
        stub = patch.object(self.model, "_request")
        self.request = stub.start()
        self.addCleanup(stub.stop)

    def run_turn(self, text, **kwargs):
        return self.session.converse({"text": text, **kwargs})["trace"]

    def test_raw_fixed_menu_one_inference_and_no_semantic_hooks(self):
        self.request.return_value = response("set_volume", level=31)
        for text in ("目前几格？", "不要改变声音", "三小时后关机", "卧室灯太亮了", "小声些", "任意文字"):
            trace = self.run_turn(text)
            self.assertEqual((trace["strategy"], trace["result"]), ("raw", "done"))
            self.assertEqual(trace["tool"], {"name": "set_volume", "args": {"level": 31}})
            payload = self.request.call_args.args[1]
            self.assertEqual(payload["messages"], [
                {"role": "system", "content": RAW_PROMPT},
                {"role": "user", "content": "当前屏幕：首页\n用户：" + text},
            ])
            self.assertIs(payload["response_format"]["json_schema"]["schema"], RAW_SCHEMA)
            self.assertEqual(trace["model_calls"], 1)
            self.assertEqual(trace["inference"][0]["messages"], payload["messages"])
            self.assertNotIn("route", trace)
        self.request.return_value = response("hold")
        self.assertEqual(self.run_turn("关闭WiFi")["result"], "hold")
        self.assertEqual(self.request.call_count, 7)

    def test_app_binding_covers_every_declared_action(self):
        samples = {"amount": "25", "seconds": "14", "duration": "半小时",
                   "optional": "", "text": "测试", "empty": ""}
        for (feature, action), kind in model_tools.ARGUMENTS.items():
            with self.subTest(feature=feature, action=action):
                arg = "CCTV-1" if feature == "频道" and kind == "text" else samples[kind]
                cmd = model_tools.resolve({"功能": feature, "操作": action, "参数": arg},
                                          self.tv.catalog, "spring")
                self.assertTrue(cmd.name)

    def test_invalid_response_is_not_an_outage_or_a_fallback(self):
        self.request.side_effect = [
            {"choices": [{"message": {"content": '{"功能":'}}]},
            {"choices": [{"message": {"content": '{"功能":"音量","操作":"设为"}'}}]},
            completion([]), completion({"name": "status"}), completion({"name": "status", "args": []}),
            response("set_volume", level=40),
        ]
        for _ in range(5):
            tr = self.run_turn("音量调到40")
            self.assertEqual((tr["result"], tr["stage"], tr["changes"]), ("invalid", "format", {}))
            self.assertNotIn("tool", tr)
            self.assertIn("raw", tr)
        self.assertEqual(self.tv.revision, 0)
        self.assertEqual(self.run_turn("音量调到40")["changes"]["volume"], [25, 40])
        self.assertEqual(self.request.call_count, 6)

    def test_no_defaults_no_out_of_range_values_or_cross_tool_rewrites(self):
        for feature, action, arg in [
            ("音量", "增加", ""), ("亮度", "设为", "101"), ("亮度", "降低", "0"),
            ("音量", "设为", "8格"), ("电源", "关机", "关机"), ("播放", "快退", "3601"),
            ("播放", "快进", ""), ("频道", "切换", "切到CCTV-1"), ("频道", "切换", "CCTV-15"),
            ("播放", "播放", "CCTV-1"), ("播放", "播放", "直播"), ("页面", "搜索", " "),
        ]:
            with self.subTest(feature=feature, action=action, arg=arg):
                with self.assertRaises(Unavailable):
                    model_tools.resolve({"功能": feature, "操作": action, "参数": arg}, self.tv.catalog, "spring")
        self.assertEqual(self.tv.revision, 0)
        self.assertFalse(self.file.exists())

    def test_clarification_only_passes_an_actual_ask(self):
        self.request.return_value = response("ask", question="需要哪一项设置")
        self.assertEqual(self.run_turn("调一下")["reply"], "需要哪一项设置")
        self.request.return_value = response("set_volume", level=35)
        self.run_turn("音量35")
        self.assertEqual(len(self.request.call_args.args[1]["messages"]), 4)
        self.run_turn("音量35")
        self.assertEqual(len(self.request.call_args.args[1]["messages"]), 2)
        self.request.return_value = response("ask", question="要多少？")
        self.run_turn("大声点")
        self.request.return_value = response("set_brightness", level=55)
        self.session.remote({"name": "set_volume", "args": {"level": 16}})
        self.run_turn("亮度调到55")
        self.assertEqual(len(self.request.call_args.args[1]["messages"]), 2)
        self.assertEqual(self.run_turn("亮度调到55")["strategy"], "raw")

    def test_unavailable_engine_is_not_counted_as_a_generation(self):
        self.request.side_effect = agent.ModelUnavailable("未连接")
        trace = self.run_turn("早上好")
        self.assertEqual((trace["result"], trace["model_calls"], trace["inference"]), ("offline", 0, []))

    def test_legacy_or_invalid_mode_never_triggers_inference(self):
        before = self.session.state()
        for mode in ("guarded", "typo", None, []):
            with self.assertRaises(Unavailable):
                self.run_turn("你好", mode=mode, focus="spring")
        self.request.assert_not_called()
        self.assertFalse(self.session.events)
        self.assertEqual(self.session.state(), before)

    def test_a_stale_app_weather_card_does_not_run_the_raw_policy(self):
        for action in ({"weather_id": 17}, {"weather_followup": True}):
            with self.assertRaises(Unavailable):
                self.run_turn("天气", **action)
        self.request.assert_not_called()
        self.assertFalse(self.session.events)

    def test_one_turn_has_one_plan_no_secondary_decision(self):
        self.request.return_value = response("power_control", action="off")
        tr = self.run_turn("半小时后关机")
        self.assertEqual(tr["changes"]["power"], ["ON", "OFF"])
        self.assertTrue({"prefilter", "attempts", "comparison_id", "replan"}.isdisjoint(tr))
        self.request.assert_called_once()
        self.assertEqual(len(self.session.events), 1)

    def test_raw_menu_matches_all_device_schemas_and_read_only_dialogue(self):
        menu = {b["properties"]["name"]["const"]: b["properties"]["args"] for b in RAW_SCHEMA["oneOf"]}
        self.assertEqual(set(BUILTINS), {"app", "raw"})
        self.assertEqual(len(TOOLS), 25)
        self.assertEqual(set(menu), set(TOOLS) | {"answer"})
        for name, spec in self.session.tools().items():
            self.assertEqual(menu[name], spec["arguments"])
            self.assertIn(name, RAW_PROMPT)
        self.assertNotIn("大雄兔", RAW_PROMPT)
        self.request.side_effect = [response("search_library", genre="动画"), response("answer", text="早上好！"),
                                    response("set_volume", level=103), response("unknown")]
        result = self.run_turn("看看动画")
        self.assertIn("大雄兔", [m["title"] for m in result["matches"]])
        self.assertEqual(result["changes"], {})
        self.assertEqual(self.run_turn("早")["reply"], "早上好！")
        for code in ("invalid_arguments", "unsupported"):
            tr = self.run_turn("调到 30")
            self.assertEqual((tr["receipt"]["code"], tr["changes"]), (code, {}))
        self.assertEqual(self.request.call_count, 4)

    def test_custom_policy_gets_unabridged_detached_history_and_records_real_input(self):
        class Example:
            name, protocol = "example", "read-v1"
            def decide(self, request):
                self.seen = request
                messages = [{"role": "user", "content": str(len(request.events))}]
                answer = request.agent.complete(messages, step="summary")
                messages.clear()
                return Decision(answer=answer, details={"decisions": ["summary"]})

        example = Example()
        self.session = TVEnvironment(self.tv, self.model, policy=example)
        self.session.configure({"history": "none"})
        self.request.return_value = {"choices": [{"message": {"content": "ok"}}]}
        with patch("tv_demo.television.policies.plan_series", side_effect=AssertionError), \
                patch("tv_demo.television.policies.Assistant.respond", side_effect=AssertionError), \
                patch("tv_demo.television.observation.InputProfile.context", side_effect=AssertionError):
            self.run_turn("最初")
            for level in range(23):
                self.session.remote({"name": "set_volume", "args": {"level": level}})
            trace = self.run_turn("最后", focus="bunny")
        req = example.seen
        self.assertEqual(set(vars(req)), {"query", "state", "events", "tools", "catalog",
                                         "services", "agent", "profile"})
        self.assertEqual((len(req.events), req.events[0]["query"], req.events[-1]["source"]), (24, "最初", "remote"))
        self.assertEqual((req.state["focus"], req.state["volume"]), ("bunny", 22))
        self.assertEqual(set(req.tools), set(TOOLS))
        with self.assertRaises(TypeError):
            req.catalog.items["unknown"] = None
        req.state["volume"] = 60
        req.events[0]["query"] = "改写"
        self.assertEqual(self.session.state()["volume"], 22)
        self.assertEqual(self.session.events[-1]["query"], "最初")
        self.assertEqual((trace["strategy"], trace["protocol"], trace["model_calls"]), ("example", "read-v1", 1))
        self.assertEqual(trace["inference"][0]["messages"], [{"role": "user", "content": "24"}])
        self.assertEqual(trace["decisions"], ["summary"])
        self.assertEqual(self.session.configure({"strategy": "app"})["protocol"], "app-v1")
        self.assertEqual(self.session.configure({"strategy": "raw"})["protocol"], "tv-tools-v1")
        self.session.configure({"strategy": "example"})
        self.assertIs(self.session.policy, example)
