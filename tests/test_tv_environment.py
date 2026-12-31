"""SparkLabTV environment contract. No inference, external streams or user settings."""
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tv_demo.television import agent, model_tools, server
from tv_demo.television.broadcasts import STATIONS
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television
from tv_demo.television.observation import InputProfile
from tv_demo.television.session import Session, TVEnvironment
from tv_demo.television.tools import BadArguments, Command, TOOLS, Unavailable, Unsupported


def choice(object_, action, value=""):
    return {"plan": {"功能": object_, "操作": action, "参数": value}}


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for key in ("spring", "bunny", "sintel", "coffee"):
            (root / (key + ".mp4")).touch()
            (root / (key + ".json")).write_text('{"seconds": 120}', encoding="utf-8")
        self.now = 1000.
        self.prefs = root / "prefs.json"
        self.tv = Television(Catalog(root, stations=STATIONS), self.prefs, lambda: self.now)
        self.model = Mock(model="controlled")
        self.env = TVEnvironment(self.tv, self.model)

    def send(self, name, **args):
        return self.env.remote(dict(name=name, args=args))

    def say(self, text, plan, mode="pure"):
        self.model.propose.return_value = plan
        return self.env.converse({"text": text, "mode": mode})["trace"]

    def test_adapters_and_remote_share_one_tv_and_one_history(self):
        self.assertIs(Session, TVEnvironment)
        self.send("set_volume", level=32)
        one = self.say("音量加三", choice("音量", "增加", "3"))
        two = self.say("现在音量是多少？", choice("音量", "查询状态"), "guarded")
        self.assertEqual((one["initial"]["volume"], two["reply"]), (32, "音量 35"))
        self.assertEqual(self.env.user_history, ["音量加三", "现在音量是多少？"])
        self.assertEqual(self.env.history[-1]["content"], two["reply"])
        self.send("set_brightness", level=48)
        self.assertEqual(self.env.history, [])
        self.assertEqual(self.tv.tv.volume, 35)
        self.assertEqual([e["source"] for e in self.env.events], ["remote", "model", "model", "remote"])

    def test_adapter_injection_is_local_and_uses_the_same_device_and_previews(self):
        custom = Mock()
        custom.propose.return_value = {"plan": {"value": 42}}
        custom.bind.return_value = Command("set_volume", {"level": 42})
        experiment = TVEnvironment(self.tv, self.model, adapters={"pure": custom})
        experiment.remote({"name": "set_brightness", "args": {"level": 70}})
        trace = experiment.converse({"text": "音量42"})["trace"]
        self.assertEqual(trace["initial"]["brightness"], 70)
        self.assertEqual(self.tv.tv.volume, 42)
        self.assertNotEqual(self.env.adapters["pure"], custom)
        self.assertIs(self.env.adapters["guarded"], experiment.adapters["guarded"])
        self.model.propose.return_value = choice("音量", "设为", "20")
        other = experiment.converse({"text": "把音量调到20", "mode": "guarded"})["trace"]
        self.assertEqual(other["result"], "done")
        experiment.compare({"comparison_id": other["comparison_id"], "kind": "replan"})
        self.assertEqual(custom.propose.call_count, 2)
        self.assertEqual(self.tv.tv.volume, 20)
        self.assertEqual(len(experiment.events), 3)

    def test_observations_follow_focus_content_and_time(self):
        self.send("navigate", page="movies")
        self.env.focus({"id": "sintel"})
        view = self.env.observe()
        self.assertEqual((view["page"], view["focus"]["title"]), ("movies", "辛特尔"))
        self.assertIsNone(view["playing"]["film"])
        self.assertNotIn("volume", self.env.observe("compact"))
        self.assertNotIn("focus", self.env.observe("legacy"))
        self.env.configure({"observation": "compact"})
        tr = self.say("播放这个", choice("播放", "播放"))
        self.assertIn('焦点影片="辛特尔"', tr["observation"])
        self.assertEqual(tr["tool"]["args"], {"id": "sintel"})
        self.assertFalse(self.env.focus({"id": "bunny", "rev": view["rev"]})["ok"])
        self.send("mute", enabled=True)
        self.send("set_sleep_timer", minutes=2)
        self.now += 7
        self.send("pause")
        active = self.env.observe()
        self.assertEqual(active["playing"]["film"], active["focus"])
        self.assertEqual((active["playing"]["position"], active["playing"]["duration"]), (7, 120))
        self.assertEqual((active["muted"], active["sleep_remaining_seconds"]), (True, 113))
        self.env.configure({"observation": "full"})
        for mode in ("pure", "guarded"):
            text = self.say("现在音量是多少？", choice("音量", "查询"), mode)["observation"]
            for expected in ("定时剩余秒=113", "进度秒=7", "音量=25", "亮度=65", "Wi-Fi=true", "画面模式="):
                self.assertIn(expected, text)
        self.send("navigate", page="guide")
        self.assertIsNone(self.env.observe()["focus"])
        with self.assertRaises(BadArguments):
            self.env.focus({"id": "removed"})
        self.assertIsNone(self.env.observe()["focus"])

    def test_focus_changes_cancel_old_selection_but_not_independent_volume(self):
        self.env.focus({"id": "sintel"})
        self.model.propose.side_effect = lambda *args: (
            self.env.focus({"id": "bunny"}), choice("播放", "播放"))[1]
        tr = self.env.converse({"text": "播这个"})["trace"]
        self.assertEqual((tr["result"], tr["receipt"]["code"], tr["changes"]), ("stale", "stale", {}))
        self.model.propose.side_effect = lambda *args: (
            self.env.focus({"id": "sintel"}), choice("音量", "设为", "18"))[1]
        self.env.converse({"text": "音量18"})
        self.assertEqual(self.tv.tv.volume, 18)

    def test_only_projected_messages_reach_both_model_adapters(self):
        self.env.agent = agent.LocalAgent(1)
        self.env.configure({"observation": "full", "history": "user"})
        answer = {"choices": [{"message": {"content": json.dumps(choice("音量", "设为", "27")["plan"])}}]}
        with patch.object(self.env.agent, "_request", return_value=answer) as request:
            for mode in ("pure", "guarded"):
                first = self.env.converse({"text": "多少？", "mode": mode})
                self.assertFalse(first["trace"]["input_history"])
                tr = self.env.converse({"text": "调到27", "mode": mode})["trace"]
                messages = request.call_args.args[1]["messages"]
                self.assertEqual(messages[1:-1], [{"role": "user", "content": "多少？"}])
                self.assertEqual(tr["input_history"], messages[1:-1])
                self.assertNotIn(first["reply"], [m["content"] for m in messages])
                self.assertNotIn("assistant", [m["role"] for m in messages])
        self.assertEqual(request.call_count, 4)

    def test_review_keeps_previous_target_without_feeding_old_numbers_to_model(self):
        self.env.agent = agent.LocalAgent(1)
        def reply(target):
            plan = choice(target, "降低", "5")["plan"]
            return {"choices": [{"message": {"content": json.dumps(plan)}}]}

        for target, history, allowed in (("音量", "clarify", True), ("亮度", "clarify", False),
                                        ("音量", "none", False)):
            with self.subTest(target=target, history=history):
                self.env.reset()
                self.env.configure({"history": history})
                self.send("set_volume", level=40)
                with patch.object(self.env.agent, "_request", side_effect=[reply(target), reply("音量")]) as request:
                    first = self.env.converse({"text": target + "减小五格", "mode": "guarded"})
                    follow = self.env.converse({"text": "再减五格", "mode": "guarded"})
                self.assertTrue(first["ok"])
                self.assertEqual(follow["ok"], allowed)
                self.assertEqual(self.tv.tv.volume, 30 if allowed else first["state"]["volume"])
                self.assertEqual(follow["trace"]["input_history"], [])
                self.assertEqual(request.call_args.args[1]["messages"][1:-1], [])

    def test_error_receipts_are_not_clarifications(self):
        self.env.configure({"history": "user"})
        bad = self.say("打开节目", choice("播放", "播放", "未知片名"))
        follow = self.say("弹出节目单", choice("直播", "打开直播节目单"))
        self.assertEqual(bad["receipt"]["code"], "invalid_arguments")
        self.assertEqual(follow["input_history"], [{"role": "user", "content": "打开节目"}])
        self.env.configure({"history": "clarify"})
        question = self.say("我想调一下", choice("其它", "追问", "要调整什么"))
        follow = self.say("亮度", choice("其它", "保持不变"))
        self.assertEqual(question["input_history"], [])
        self.assertEqual(follow["input_history"][-1]["content"], "要调整什么")
        self.say("我想调一下", choice("其它", "追问", "要调整什么？"))
        self.env.configure({"history": "none"})
        follow = self.say("亮度", choice("其它", "保持不变"))
        self.assertEqual(follow["input_history"], [])

    def test_picture_and_absolute_seek_are_environment_only(self):
        tools = self.env.tools()
        self.assertEqual(set(tools), set(TOOLS))
        self.assertEqual({k for k, v in tools.items() if not v["legacy"]}, {"set_picture", "seek"})
        for schema in (model_tools.RESPONSE_FORMAT, agent.schema(agent.TOOLS), agent.schema(agent.READ_TOOLS)):
            names = json.dumps(schema, ensure_ascii=False)
            for label in ("画面模式", "播放比例", "绝对跳转", "set_picture", "seek"):
                self.assertNotIn(label, names)
        self.send("watch", id="spring")
        self.send("pause")
        for branch in tools["set_picture"]["arguments"]["oneOf"]:
            key, = branch["required"]
            for candidate in branch["properties"][key]["enum"]:
                self.send("set_picture", **{key: candidate})
                self.assertEqual(self.env.observe()[key], candidate)
        self.send("seek", position=34)
        self.now += 5
        self.assertEqual(self.env.observe()["playing"]["position"], 34)
        for mode, target in (("pure", "tv_demo.television.model_tools.resolve"),
                             ("guarded", "tv_demo.television.session.resolve")):
            with patch(target, return_value=Command("seek", {"position": 2})):
                rejected = self.say("跳转", choice("播放", "快进", "5"), mode)
            self.assertEqual((rejected["receipt"]["code"], rejected["changes"]), ("unsupported", {}))

    def test_device_checks_and_results_are_distinct(self):
        initial = self.env.state()
        for name, args in (("set_volume", {"level": True}), ("seek", {"position": 1.5}),
                           ("set_picture", {"picture_mode": "标准", "picture_fit": "原比例"}),
                           ("step_channel", {"step": 0}), ("mute", {"enabled": "false"})):
            with self.assertRaises(BadArguments):
                self.send(name, **args)
            self.assertEqual(self.env.events[0]["receipt"]["code"], "invalid_arguments")
        with self.assertRaises(Unsupported):
            self.send("cast")
        self.assertEqual(self.env.events[0]["receipt"]["code"], "unsupported")
        with self.assertRaises(Unavailable):
            self.send("pause")
        self.assertEqual(self.env.events[0]["receipt"]["code"], "unavailable")
        self.model.propose.side_effect = agent.InvalidPlan("unusable")
        invalid = self.env.converse({"text": "电视"})
        self.assertEqual(invalid["receipt"]["code"], "invalid_format")
        self.model.propose.side_effect = None
        blocked = self.say("不要关机", choice("电源", "关机"), "guarded")
        self.assertEqual(blocked["receipt"]["code"], "review_blocked")
        self.assertEqual(self.env.state(), initial)
        self.assertFalse(self.prefs.exists())

    def test_player_acknowledgement_is_tied_to_the_correct_command(self):
        watch = self.send("watch", id="spring")
        self.assertEqual(watch["receipt"], {"code": "opening", "executed": True, "completed": None})
        frame = dict(id="spring", serial=self.tv.media_serial, signal="playing", width=320, height=180, frames=3)
        self.send("set_volume", level=12)
        ack = self.env.signal(frame)
        self.assertTrue(ack["receipt"]["completed"])
        for field in ("signal", "resolution", "id", "serial"):
            self.assertEqual(ack["state"]["playing"][field], self.env.observe()["playing"][field])
            self.assertEqual(ack["reception"][field], watch["trace"]["reception"][field])
        self.assertEqual(watch["trace"]["reception"]["presented_frames"], 3)
        self.assertNotIn("reception", self.env.events[0])
        self.assertEqual(self.env.observe()["playing"]["signal"], "playing")
        self.assertEqual(self.env.signal(dict(frame, signal="failed"))["receipt"]["code"], "media_failed")
        tune = self.send("switch_channel", channel="甘肃卫视")
        self.assertFalse(self.env.signal(frame)["ok"])
        self.assertEqual(tune["receipt"]["code"], "connecting")
        failed = self.env.signal(dict(serial=self.tv.media_serial, station="gstv", signal="failed"))
        self.assertEqual(failed["receipt"], {"code": "signal_failed", "executed": True, "completed": False})
        with self.assertRaises(Unsupported):
            self.send("seek", position=20)
        self.assertEqual(self.send("toggle_wifi", enabled=False)["receipt"]["code"], "success")
        self.assertEqual(self.env.observe()["playing"]["signal"], "offline")
        self.send("toggle_wifi", enabled=True)
        self.assertEqual(self.send("switch_channel", channel="CCTV-1")["receipt"]["code"], "external")

    def test_buffering_and_failure_do_not_advance_the_playhead(self):
        self.send("watch", id="spring")
        serial = self.tv.media_serial
        self.env.signal(dict(id="spring", serial=serial, signal="waiting", position=9))
        self.now += 8
        self.assertEqual(self.env.observe()["playing"]["position"], 9)
        self.env.signal(dict(id="spring", serial=serial, signal="playing", position=10, width=320, height=180))
        self.now += 4
        self.assertEqual(self.env.observe()["playing"]["position"], 14)
        self.env.signal(dict(id="spring", serial=serial, signal="failed"))
        self.now += 8
        self.assertEqual(self.env.observe()["playing"]["position"], 14)

    def test_snapshot_restores_same_device_rebases_clocks_and_rejects_old_frames(self):
        self.send("watch", id="spring")
        self.send("set_sleep_timer", minutes=2)
        self.now += 12
        self.env.configure({"history": "user"})
        self.say("把声音调到12", choice("音量", "设为", "12"))
        mark = self.env.snapshot()
        serial = self.tv.media_serial
        self.now += 50
        self.send("navigate", page="library")
        self.send("set_volume", level=44)
        self.env.configure({"history": "none"})
        disk = self.prefs.read_bytes()
        self.env.reset(mark)
        self.assertIs(self.env.tv, self.tv)
        self.assertFalse(self.env.signal({"serial": serial, "id": "spring", "signal": "failed"})["ok"])
        self.assertEqual(self.env.observe()["sleep_remaining_seconds"], 108)
        self.assertEqual(self.env.observe()["playing"]["position"], 12)
        self.assertEqual(self.tv.tv.volume, 12)
        self.assertEqual(self.env.profile.history, "user")
        self.assertEqual(self.env.user_history, ["把声音调到12"])
        self.assertFalse(self.env._previews)
        self.env.reset()
        self.assertFalse(self.env.events)
        self.assertEqual((self.env.state()["page"], self.tv.tv.volume), ("home", 25))
        self.assertIsNone(self.tv.sleep_at)
        self.assertEqual(self.prefs.read_bytes(), disk)

    def test_long_sessions_bound_previews_without_losing_previous_channel(self):
        self.tv.preferences = None
        first, second = list(self.tv.catalog.channels.values())[:2]
        self.send("switch_channel", channel=first.name)
        self.send("switch_channel", channel=second.name)
        for value in range(80):
            self.say("音量 " + str(value), choice("音量", "设为", str(value)))
        self.assertEqual(len(self.env.events), 20)
        self.assertEqual(len(self.env._previews), 20)
        copy = self.env.snapshot().tv
        self.assertEqual(len(copy.tv.mutation_log), 1)
        copy.apply(Command("return_channel", {}))
        self.assertEqual(copy.tv.channel, first.name)
        self.assertEqual(self.tv.tv.channel, second.name)
        self.send("return_channel")
        self.assertEqual(self.tv.tv.channel, first.name)
        self.send("play_live")
        for _ in range(2):
            old = self.env.state()["playing"]
            self.assertTrue(self.env.signal({"station": old["station"], "serial": old["serial"],
                                             "signal": "failed"})["ok"])
            self.assertNotEqual(old["station"], self.env.state()["playing"]["station"])
            self.assertEqual(len(self.tv.tv.mutation_log), 1)

    def test_jsonl_replays_only_accepted_commands_signals_and_clock(self):
        stream = StringIO()
        with self.env.record(stream) as snapshot:
            self.env.configure({"observation": "compact", "history": "user"})
            self.env.focus({"id": "sintel"})
            self.say("别关机", choice("电源", "关机"), "guarded")
            self.send("watch", genre="动画")
            self.env.signal(dict(id=self.tv.movie, serial=self.tv.media_serial, signal="playing", width=720, height=480))
            self.env.checkpoint(dict(id=self.tv.movie, serial=self.tv.media_serial, position=14.2))
            self.send("pause")
            self.send("set_sleep_timer", minutes=1)
            self.now += 60
            self.env.tick()
        live, disk = self.env.state(), self.prefs.read_bytes()
        with patch("socket.socket", side_effect=AssertionError), patch.object(agent.LocalAgent, "propose", side_effect=AssertionError):
            trial = TVEnvironment.replay(snapshot, stream.getvalue().splitlines())
        self.assertIsNone(trial.tv.preferences)
        self.assertEqual(trial.state(), live)
        self.assertEqual(trial.profile, self.env.profile)
        self.assertEqual(trial.user_history, ["别关机"])
        self.assertEqual([e["receipt"]["code"] for e in trial.events], [e["receipt"]["code"] for e in self.env.events])
        self.assertEqual(trial.events[0]["source"], "timer")
        self.assertEqual(trial.events[-1]["changes"], {})
        self.assertEqual(trial.events[1]["changes"]["sleep_at"], [None, 1060])
        self.assertEqual(self.prefs.read_bytes(), disk)
        self.assertEqual(self.model.propose.call_count, 1)

    def test_replay_starts_timer_after_inference_and_before_saving_preferences(self):
        stream = StringIO()
        def infer(*args):
            self.now += 2
            return choice("电源", "定时关机", "1分钟")

        def save():
            self.now += .05

        self.model.propose.side_effect = infer
        with self.env.record(stream) as snapshot:
            with patch.object(self.tv, "save", side_effect=save):
                self.env.converse({"text": "一分钟后关机"})
            self.assertEqual(self.tv.sleep_at, 1062)
            self.now = 1062
            self.env.tick()
        trial = TVEnvironment.replay(snapshot, stream.getvalue().splitlines())
        self.assertEqual(trial.events[1]["changes"]["sleep_at"], [None, 1062])
        self.assertEqual(trial.events[0]["source"], "timer")
        self.assertEqual(trial.state(), self.env.state())

    def test_interleaved_focus_is_not_overwritten_by_the_old_model_input_on_replay(self):
        stream = StringIO()
        self.env.focus({"id": "spring"})
        with self.env.record(stream) as snapshot:
            self.model.propose.side_effect = lambda *args: (
                self.env.focus({"id": "sintel"}), choice("播放", "播放"))[1]
            self.env.converse({"text": "这个"})
        trial = TVEnvironment.replay(snapshot, stream.getvalue().splitlines())
        self.assertEqual(trial.observe()["focus"]["id"], "sintel")
        self.assertEqual(trial.events[0]["result"], "stale")
        self.assertIsNone(trial.observe()["playing"]["film"])

    def test_http_contract_is_the_running_environment(self):
        with server.new_server(0, self.env) as http:
            thread = threading.Thread(target=http.serve_forever, args=(.01,), daemon=True)
            thread.start()
            def api(path, body=None):
                url = f"http://127.0.0.1:{http.server_port}/api/{path}"
                data = json.dumps(body).encode() if body is not None else None
                with urlopen(Request(url, data, {"Content-Type": "application/json"}), timeout=3) as resp:
                    return json.load(resp)
            try:
                self.assertEqual(api("tools"), self.env.tools())
                self.assertEqual(api("profile", {"observation": "full"}), {"observation": "full", "history": "clarify"})
                self.assertTrue(api("focus", {"id": "sintel"})["ok"])
                self.model.propose.return_value = choice("播放", "播放")
                result = api("agent", {"text": "从这里开始"})
                self.assertEqual(result["trace"]["focus"], "sintel")
                self.assertEqual(api("observation?view=compact")["playing"]["film"]["id"], "sintel")
                self.assertEqual(api("state")["focus"], "sintel")
                for path, bad in (("profile", {"history": "invalid"}), ("focus", {"id": "missing"}),
                                  ("remote", {"name": "set_picture", "args": {"picture_mode": "4K"}})):
                    with self.assertRaises(HTTPError) as error:
                        api(path, bad)
                    self.assertEqual(json.load(error.exception)["receipt"]["code"], "invalid_arguments")
                self.assertEqual(self.env.profile, InputProfile("full", "clarify"))
            finally:
                http.shutdown()
                thread.join(2)
