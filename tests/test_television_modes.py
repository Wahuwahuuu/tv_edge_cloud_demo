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


class ModelModes(unittest.TestCase):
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
        fail = AssertionError("pure mode reached the semantic rules")
        with patch.object(agent, "inspect_request", side_effect=fail), \
                patch.object(agent, "channel_in", side_effect=fail), \
                patch("tv_demo.television.session.authorize", side_effect=fail), \
                patch("tv_demo.television.session.resolve", side_effect=fail):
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

    def test_clarification_only_passes_an_actual_ask_in_the_same_mode(self):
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
        self.run_turn("亮度调到55", mode="guarded")
        self.assertEqual(len(self.request.call_args.args[1]["messages"]), 2)
        self.assertEqual(self.run_turn("亮度调到55")["mode"], "pure")

    def test_guarded_keeps_prefilter_and_veto_while_pure_does_not(self):
        self.request.side_effect = [
            response("音量", "查询状态"), response("电源", "关机"), response("电源", "关机"),
        ]
        query = self.run_turn("音量是多少？", mode="guarded")
        self.assertTrue(query["prefilter"]["read_only"])
        self.assertIn("选择要查询的对象", self.request.call_args.args[1]["messages"][0]["content"])
        guarded = self.run_turn("半小时后关机", mode="guarded")
        pure = self.run_turn("半小时后关机")
        self.assertEqual(guarded["plan"], pure["plan"])
        self.assertNotIn("prefilter", pure)
        self.assertEqual(guarded["prefilter"]["kind"], "deferred")
        self.assertEqual((guarded["stage"], guarded["result"]), ("rules", "blocked"))
        self.assertEqual(pure["changes"]["power"], ["ON", "OFF"])

    def test_guarded_records_rule_evidence_independent_of_model_output(self):
        self.request.return_value = response("音量", "设为", "40")
        tr = self.run_turn("把音量设为32", mode="guarded")
        self.assertEqual(tr["prefilter"]["args"], {"level": 32})
        self.assertEqual(tr["tool"]["args"], {"level": 40})
        self.assertEqual((tr["stage"], tr["changes"]), ("rules", {}))

    def test_replan_uses_original_state_once_without_rewriting_live_tv_or_preferences(self):
        self.request.return_value = response("音量", "降低", "3")
        actual = self.run_turn("把音量调低三格")
        self.session.remote({"name": "set_volume", "args": {"level": 42}})
        baseline, contents = self.session.state(), self.file.read_bytes()
        key = {"comparison_id": actual["comparison_id"], "kind": "replan"}
        trial = self.session.compare(key)["comparison"]
        self.assertEqual(trial["mode"], "guarded")
        self.assertTrue(trial["preview"])
        self.assertEqual(trial["initial"], actual["initial"])
        self.assertEqual(trial["changes"]["volume"], [25, 22])
        self.assertEqual(self.session.compare(key)["comparison"], trial)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.session.state(), baseline)
        self.assertEqual(self.file.read_bytes(), contents)
        self.assertEqual(self.session.history, [])
        self.assertEqual(len(self.session.events), 2)

    def test_reverse_replan_freezes_playhead_focus_and_favourites(self):
        self.session.remote({"name": "watch", "args": {"id": "spring"}})
        self.now += 7
        self.request.return_value = response("收藏", "收藏")
        actual = self.run_turn("收藏这部影片", mode="guarded")
        self.session.remote({"name": "watch", "args": {"id": "bunny"}})
        self.now += 17
        baseline = self.session.state()
        self.request.return_value = response("播放", "快进", "10")
        trial = self.session.compare(dict(actual, kind="replan"))["comparison"]
        self.assertEqual((trial["mode"], trial["focus"]), ("pure", "spring"))
        self.assertEqual(trial["initial"], actual["initial"])
        self.assertEqual(trial["changes"]["playing"][1]["position"], 17)
        self.assertEqual(self.session.state(), baseline)
        self.assertEqual(self.tv.favorites, ["spring"])

    def test_default_comparison_reuses_bound_command_without_model_or_binding(self):
        self.request.return_value = response("音量", "设为", "60")
        actual = self.run_turn("不要改电视音量")
        self.session.remote({"name": "set_volume", "args": {"level": 19}})
        live, prefs = self.session.state(), self.file.read_bytes()
        key = {"comparison_id": actual["comparison_id"]}
        with patch.object(model_tools, "resolve", side_effect=AssertionError), \
                patch("tv_demo.television.session.resolve", side_effect=AssertionError):
            trial = self.session.compare(key)["comparison"]
            self.assertEqual(self.session.compare(key)["comparison"], trial)
        self.assertEqual((trial["kind"], trial["source_mode"], trial["model_calls"]), ("audit", "pure", 0))
        self.assertTrue(trial["review_enabled"])
        for field in ("plan", "tool", "initial", "focus", "query"):
            self.assertEqual(trial[field], actual[field])
        self.assertEqual((trial["stage"], trial["result"], trial["changes"]), ("rules", "blocked", {}))
        self.assertEqual(self.request.call_count, 1)
        # Replanning is a separate opt-in comparison, with a separate cache.
        self.request.return_value = response("其它", "保持不变")
        other = self.session.compare(dict(key, kind="replan"))["comparison"]
        self.assertEqual((other["kind"], other["result"]), ("replan", "hold"))
        self.assertEqual(self.session.compare(key)["comparison"], trial)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.session.state(), live)
        self.assertEqual(self.file.read_bytes(), prefs)
        self.assertEqual(len(self.session.events), 2)

    def test_replaying_a_guarded_veto_never_writes_to_the_live_tv(self):
        self.request.return_value = response("电源", "关机")
        actual = self.run_turn("半小时后关机", mode="guarded")
        self.assertEqual(actual["result"], "blocked")
        trial = self.session.compare(actual)["comparison"]
        self.assertFalse(trial["review_enabled"])
        self.assertEqual(trial["tool"], actual["tool"])
        self.assertEqual(trial["changes"]["power"], ["ON", "OFF"])
        self.assertEqual(self.session.state()["power"], "ON")
        self.assertEqual(self.session.history[-1]["content"], actual["reply"])
        self.assertFalse(self.file.exists())
        self.assertEqual(self.request.call_count, 1)

    def test_audit_cannot_repair_an_invalid_plan_or_argument(self):
        self.request.side_effect = [response("音量", "增加", ""), response("电源", "关机", 1)]
        for stage in ("arguments", "format"):
            actual = self.run_turn("音量调高")
            trial = self.session.compare(actual)["comparison"]
            self.assertEqual((trial["stage"], trial["changes"]), (stage, {}))
            self.assertNotIn("tool", trial)
            self.assertEqual(trial["reply"], actual["reply"])
        with self.assertRaises(Unavailable):
            self.session.compare(dict(actual, kind="unknown"))
        self.assertEqual(self.request.call_count, 2)

    def test_unknown_mode_and_expired_record_do_not_infer(self):
        with self.assertRaises(Unavailable):
            self.run_turn("你好", mode="typo")
        self.request.assert_not_called()
        self.request.return_value = response("其它", "保持不变")
        oldest = self.run_turn("试试")
        for _ in range(20):
            self.session.remote({"name": "status", "args": {}})
        with self.assertRaises(Unavailable):
            self.session.compare(oldest)
        self.assertEqual(self.request.call_count, 1)
        self.assertFalse(self.session._previews)
