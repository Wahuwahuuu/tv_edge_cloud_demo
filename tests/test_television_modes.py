"""Only the controlled responses are synthetic. Exercise the production dispatcher."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tv_demo.television import agent, model_tools
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television, Unavailable
from tv_demo.television.session import Session


def response(feature, action, arg=""):
    raw = json.dumps({"操作": action, "功能": feature, "参数": arg}, ensure_ascii=False)
    return {"choices": [{"message": {"content": raw}}]}


class PureModel(unittest.TestCase):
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
        self.session = Session(self.tv, self.model)
        stub = patch.object(self.model, "_request")
        self.request = stub.start()
        self.addCleanup(stub.stop)

    def run_turn(self, text, **kwargs):
        return self.session.converse({"text": text, **kwargs})["trace"]

    def test_default_fixed_menu_one_inference_and_no_semantic_hooks(self):
        self.request.return_value = response("音量", "设为", "31")
        for text in ("目前几格？", "不要改变声音", "三小时后关机", "卧室灯太亮了", "小声些", "任意文字"):
            trace = self.run_turn(text)
            self.assertEqual((trace["mode"], trace["result"]), ("pure", "done"))
            self.assertEqual(trace["tool"], {"name": "set_volume", "args": {"level": 31}})
            payload = self.request.call_args.args[1]
            self.assertEqual(payload["messages"], [
                {"role": "system", "content": model_tools.PROMPT},
                {"role": "user", "content": "当前屏幕：首页\n用户：" + text},
            ])
            self.assertIs(payload["response_format"], model_tools.RESPONSE_FORMAT)
        self.request.return_value = response("其它", "保持不变")
        self.assertEqual(self.run_turn("关闭WiFi")["result"], "hold")
        self.assertEqual(self.request.call_count, 7)

    def test_pure_binding_covers_every_declared_action(self):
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
            response("音量", "设为", 40), response("电源", "增加", "4"), response("空调", "关闭"),
            response("音量", "设为", "40"),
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
                self.request.return_value = response(feature, action, arg)
                tr = self.run_turn("随意输入")
                self.assertEqual((tr["result"], tr["stage"], tr["changes"]), ("blocked", "arguments", {}))
        self.assertEqual(self.tv.revision, 0)
        self.assertFalse(self.file.exists())

    def test_clarification_only_passes_an_actual_ask(self):
        self.request.return_value = response("其它", "追问", "需要哪一项设置")
        self.assertEqual(self.run_turn("调一下")["reply"], "需要哪一项设置")
        self.request.return_value = response("音量", "设为", "35")
        self.run_turn("音量35")
        self.assertEqual(len(self.request.call_args.args[1]["messages"]), 4)
        self.run_turn("音量35")
        self.assertEqual(len(self.request.call_args.args[1]["messages"]), 2)
        self.request.return_value = response("其它", "追问", "要多少？")
        self.run_turn("大声点")
        self.request.return_value = response("亮度", "设为", "55")
        self.session.remote({"name": "set_volume", "args": {"level": 16}})
        self.run_turn("亮度调到55")
        self.assertEqual(len(self.request.call_args.args[1]["messages"]), 2)
        self.assertEqual(self.run_turn("亮度调到55")["mode"], "pure")

    def test_legacy_or_invalid_mode_never_triggers_inference(self):
        before = self.session.state()
        for mode in ("guarded", "typo", None, []):
            with self.assertRaises(Unavailable):
                self.run_turn("你好", mode=mode, focus="spring")
        self.request.assert_not_called()
        self.assertFalse(self.session.events)
        self.assertEqual(self.session.state(), before)

    def test_one_turn_has_one_plan_no_secondary_decision(self):
        self.request.return_value = response("电源", "关机")
        tr = self.run_turn("半小时后关机")
        self.assertEqual(tr["changes"]["power"], ["ON", "OFF"])
        self.assertTrue({"prefilter", "attempts", "comparison_id", "replan"}.isdisjoint(tr))
        self.request.assert_called_once()
        self.assertEqual(len(self.session.events), 1)
