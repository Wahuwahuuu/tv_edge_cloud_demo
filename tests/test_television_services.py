"""Sleep timer, live tuner and guide. No network model or media downloads."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from tv_demo.television import agent, model_tools
from tv_demo.television.catalog import Catalog, LINEUP, PROGRAMMES
from tv_demo.television.device import Command, Television, Unavailable
from tv_demo.television.server import new_server
from tv_demo.television.session import Session


class TVServices(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for k in ("night", "tokyo", "spring", "charge", "bunny", "hoops", "sintel"):
            (root / (k + ".mp4")).touch()
            (root / (k + ".json")).write_text('{"seconds": 75}')
        self.now = 1000.0
        self.catalog = Catalog(root)
        self.tv = Television(self.catalog, root / "prefs.json", lambda: self.now)
        self.tv.tuner.seed(22)
        self.model = Mock(model="test")
        self.session = Session(self.tv, self.model)

    def remote(self, name, **args):
        return self.session.remote({"name": name, "args": args})

    def say(self, query, feature, action, arg="", mode="pure"):
        self.model.propose.return_value = {"plan": {"功能": feature, "操作": action, "参数": arg}}
        return self.session.converse({"text": query, "mode": mode})

    def test_sleep_timer_does_not_turn_off_early_or_repeat(self):
        self.remote("watch", id="spring")
        result = self.say("半小时后关机", "电源", "定时关机", "半小时")
        self.assertEqual(result["trace"]["changes"], {"sleep_at": [None, self.now + 1800]})
        self.assertEqual(result["state"]["playing"]["mode"], "vod")
        self.now += 1799.99
        self.assertEqual(self.session.state()["power"], "ON")
        self.now += .02
        state = self.session.state()
        self.assertEqual((state["power"], state["playing"]["mode"], state["sleep_at"]), ("OFF", "", None))
        self.assertEqual(self.session.events[0]["source"], "timer")
        self.session.tick()
        self.assertEqual(sum(e["source"] == "timer" for e in self.session.events), 1)
        self.remote("power_control", action="on")
        self.assertIsNone(self.session.state()["sleep_at"])

    def test_server_triggers_without_ui_polls_and_saves_position(self):
        self.remote("watch", id="spring")
        self.remote("set_sleep_timer", minutes=1)
        self.now += 60
        triggered = threading.Event()
        apply = self.tv.apply

        def observe(command):
            reply = apply(command)
            if command.name == "power_control":
                triggered.set()
            return reply

        with patch.object(self.tv, "apply", side_effect=observe), new_server(0, self.session) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
            thread.start()
            try:
                self.assertTrue(triggered.wait(2))
            finally:
                server.shutdown()
                thread.join(2)
        self.assertEqual(self.tv.tv.power, "OFF")
        restored = Television(self.catalog, self.tv.preferences)
        self.assertEqual(restored.resume["spring"], 60)
        self.assertIsNone(restored.sleep_at)

    def test_timer_query_replace_cancel_and_manual_power(self):
        self.remote("set_sleep_timer", minutes=1)
        self.now += 30
        self.remote("set_sleep_timer", minutes=720)
        self.now += 60
        reply = self.say("查询定时关机", "电源", "查询定时关机")
        self.assertIn("719 分钟", reply["reply"])
        self.assertFalse(reply["trace"]["changes"])
        self.assertIn("719 分钟", self.remote("status", field="电视")["reply"])
        self.say("取消定时关机", "电源", "取消定时关机")
        self.now += 43200
        self.assertEqual(self.session.state()["power"], "ON")
        self.assertIn("未设置", self.remote("cancel_sleep_timer")["reply"])
        for action in ("standby", "off"):
            self.remote("set_sleep_timer", minutes=10)
            result = self.remote("power_control", action=action)
            self.assertIsNone(result["state"]["sleep_at"])
            with self.assertRaises(Unavailable):
                self.remote("set_sleep_timer", minutes=1)
            self.remote("power_control", action="on")

    def test_invalid_arguments_never_replace_an_existing_timer(self):
        self.remote("set_sleep_timer", minutes=5)
        before = self.session.state()
        for args in ({}, {"minutes": 0}, {"minutes": True}, {"minutes": 721},
                     {"minutes": "5"}, {"minutes": 1.5}, {"minutes": 10, "other": 3}):
            with self.assertRaises(Unavailable):
                self.remote("set_sleep_timer", **args)
        for value in ("", "0分钟", "13小时", "999分钟", "-1分钟", "30", "半小时后", "1小时2分钟"):
            self.assertFalse(self.say("任意输入", "电源", "定时关机", value)["ok"])
        for name in ("cancel_sleep_timer", "play_live"):
            with self.assertRaises(Unavailable):
                self.remote(name, minutes=5)
        self.assertEqual(self.session.state(), before)

    def test_timer_firing_during_inference_invalidates_old_plan(self):
        self.remote("set_sleep_timer", minutes=1)

        def late(*args):
            self.now += 60
            return {"plan": {"功能": "直播", "操作": "打开直播", "参数": ""}}

        self.model.propose.side_effect = late
        r = self.session.converse({"text": "看看直播"})
        self.assertEqual((r["trace"]["result"], r["state"]["power"]), ("stale", "OFF"))

    def test_only_the_returned_plan_selects_the_tool_in_pure_mode(self):
        # A model mistake must be observable, even when the input mentions a different tool.
        with patch.object(agent, "inspect_request", side_effect=AssertionError), \
                patch("tv_demo.television.session.authorize", side_effect=AssertionError):
            r = self.say("打开直播", "电源", "定时关机", "1小时")
            self.assertEqual(r["state"]["sleep_at"], self.now + 3600)
            r = self.say("取消定时关机", "直播", "打开直播")
            self.assertEqual(r["state"]["playing"]["mode"], "live")
            self.assertEqual(r["state"]["sleep_at"], self.now + 3600)
        self.assertEqual(self.model.propose.call_count, 2)

    def test_guarded_rejects_wrong_time_and_wrong_channel_without_repair(self):
        for query, action, param in (
                ("半小时后关机", "定时关机", "2小时"), ("不要半小时后关机", "定时关机", "半小时"),
                ("半小时后关机", "关机", ""), ("半小时后关机", "取消定时关机", ""),
                ("等家里没人了再关机", "关机", ""),
                ("把卧室灯半小时后关机", "定时关机", "半小时")):
            with self.subTest(query=query):
                r = self.say(query, "电源", action, param, "guarded")
                self.assertFalse(r["ok"])
                self.assertEqual(r["trace"]["changes"], {})
        for q in ("切到CCTV-6", "打开直播节目单", "不要看直播"):
            self.assertFalse(self.say(q, "直播", "打开直播", mode="guarded")["ok"])
        self.assertTrue(self.say("半小时后关机", "电源", "定时关机", "半小时", "guarded")["ok"])
        self.assertTrue(self.say("等十分钟再关机", "电源", "定时关机", "10分钟", "guarded")["ok"])
        self.assertTrue(self.say("取消定时关机", "电源", "取消定时关机", mode="guarded")["ok"])

    def test_tune_works_immediately_guide_is_browse_only(self):
        result = self.say("打开直播节目单", "直播", "打开直播节目单")
        self.assertEqual((result["state"]["page"], result["state"]["playing"]["mode"]), ("guide", ""))
        first = self.say("随便打开一个直播", "直播", "打开直播")["state"]
        self.assertEqual((first["page"], first["playing"]["mode"], first["playing"]["paused"]),
                         ("player", "live", False))
        row = next(c for c in first["guide"] if c["name"] == first["channel"])
        self.assertEqual(first["playing"]["id"], row["id"])
        self.assertAlmostEqual(first["playing"]["position"], self.now - row["start"], places=3)
        self.now += 5
        self.assertNotEqual(self.remote("play_live")["state"]["channel"], first["channel"])

    def test_comparison_has_a_private_clock_and_tuner(self):
        self.remote("set_sleep_timer", minutes=10)
        first = self.say("随便打开一个直播", "直播", "打开直播")
        rng = self.tv.tuner.getstate()
        self.now += 5
        self.remote("cancel_sleep_timer")
        compare = self.session.compare({"comparison_id": first["trace"]["comparison_id"]})["comparison"]
        self.assertEqual(compare["reply"], first["reply"])
        self.assertEqual(compare["initial"]["sleep_at"], first["state"]["sleep_at"])
        self.assertEqual(compare["at"], self.now - 5)
        self.assertIsNone(self.tv.sleep_at)
        self.assertEqual(self.tv.tuner.getstate(), rng)

    def test_guide_times_are_contiguous_and_catalogue_is_complete(self):
        ids = [k for lineup in LINEUP.values() for k in lineup]
        self.assertCountEqual(ids, PROGRAMMES.keys())
        for row in self.catalog.guide(self.now):
            end = row["start"] + self.catalog.items[row["id"]].seconds
            if row["upcoming"]:
                self.assertEqual(row["upcoming"][0]["id"], row["next"])
            for item in row["upcoming"]:
                self.assertEqual(end, item["start"])
                end += self.catalog.items[item["id"]].seconds

    def test_random_live_on_empty_or_single_channel(self):
        root = self.catalog.directory / "other"
        catalog = Catalog(root)
        tv = Television(catalog)
        cmd = Command("play_live", {})
        with self.assertRaises(Unavailable):
            tv.apply(cmd)
        (root / "local.mp4").touch()
        (root / "local.json").write_text('{"seconds": 50}')
        catalog.discover()
        self.assertEqual(len(catalog.channels), 1)
        tv.apply(cmd)
        tv.apply(cmd)
        self.assertEqual(tv.state()["playing"]["id"], "local")

    def test_valid_duration_units(self):
        for raw, minutes in (("半小时", 30), ("1小时", 60), ("12小时", 720),
                             ("1分钟", 1), ("720分钟", 720)):
            self.assertEqual(model_tools.duration_minutes(raw), minutes)

    def test_guarded_schema_only_offers_the_selected_operations(self):
        subset = {"直播": "打开直播", "电源": "定时关机"}
        for first in (True, False):
            fmt = agent.schema(subset, action_first=first)
            options = fmt["json_schema"]["schema"]["oneOf"]
            self.assertEqual(len(options), 2)
            for b in options:
                fields = b["properties"]
                feature, = fields["功能"]["enum"]
                self.assertEqual(fields["操作"]["enum"], [subset[feature]])
                self.assertEqual(next(iter(fields)), "操作" if first else "功能")
        self.assertIn(("直播", "播放直播"), model_tools.ARGUMENTS)
