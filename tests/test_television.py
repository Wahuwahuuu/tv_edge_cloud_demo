"""Interactive device, model boundary and HTTP transport. No weights or real video required."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from tv_demo.television.agent import LocalAgent, ModelUnavailable
from tv_demo.television.model_tools import resolve
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television, Unavailable
from tv_demo.television.server import new_server
from tv_demo.television.session import TVEnvironment
from tests.tv_fixtures import app_client
from tv_demo.television.agent import ModelClient
from tv_demo.television.model_tools import propose
from tv_demo.television.policies import RawPolicy


class LivingRoom(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.directory = Path(d.name)
        for key in ("night", "tokyo", "spring", "charge", "hoops", "bunny", "reef"):
            (self.directory / (key + ".mp4")).write_bytes(b"0123456789")
            (self.directory / (key + ".json")).write_text('{"seconds": 60}')
        self.preferences = self.directory / "prefs.json"
        self.t = 10000.0
        self.catalog = Catalog(self.directory)
        self.device = Television(self.catalog, self.preferences, lambda: self.t)
        self.agent = app_client(model="local-test")
        self.session = TVEnvironment(self.device, self.agent)

    def key(self, name, **args):
        return self.session.remote({"name": name, "args": args})["state"]

    def model(self, query, group, action, value=""):
        self.agent.control.return_value = {"plan": {"功能": group, "操作": action, "参数": value}}
        return self.session.converse({"text": query})

    def playing(self):
        return self.session.state()["playing"]

    def test_airtime_follows_clock_and_buffer_is_independent(self):
        ch = self.catalog.channel("CCTV-1")
        self.key("switch_channel", channel=ch.name)
        first = self.playing()
        self.key("pause")
        self.t += 60
        self.assertEqual(self.playing()["position"], first["position"])
        self.assertEqual(self.playing()["behind"], 60)
        self.assertEqual(self.session.state(True)["guide"][0]["id"], first["next"])
        self.key("resume")
        self.t += 1
        self.assertEqual(self.playing()["behind"], 60)
        self.key("step_channel", step=1)
        self.t += 5
        self.key("return_channel")
        self.assertEqual(self.playing()["id"], ch.airing(self.t, self.catalog.items)["id"])
        self.assertEqual(self.playing()["position"], ch.airing(self.t, self.catalog.items)["position"])
        self.assertEqual(self.playing()["behind"], 0)

    def test_timeshift_cannot_jump_into_a_future_broadcast(self):
        self.key("switch_channel", channel="CCTV-6")
        first = self.playing()
        self.key("skip", seconds=180)
        self.assertEqual(self.playing()["position"], first["position"])
        self.key("restart")
        self.assertEqual(self.playing()["position"], 0)

    def test_vod_tracks_browser_and_ignores_obsolete_events(self):
        first = self.key("watch", id="spring")["playing"]
        self.t += 12
        checkpoint = {"serial": first["serial"], "id": "spring", "position": 3.25}
        self.assertTrue(self.session.checkpoint(checkpoint))
        self.key("pause")
        self.t += 22
        self.assertEqual(self.playing()["position"], 3.25)
        self.key("skip", seconds=16)
        self.assertFalse(self.session.checkpoint(checkpoint))
        self.assertTrue(self.playing()["paused"])
        self.assertEqual(self.playing()["position"], 19.25)
        self.key("watch", id="tokyo")
        self.key("ended", serial=first["serial"])
        self.assertEqual(self.playing()["id"], "tokyo")
        self.assertEqual(self.session.state()["resume"]["spring"], 19.25)
        self.key("watch", id="spring")
        self.assertEqual(self.playing()["position"], 19.25)
        state = self.key("ended", serial=self.playing()["serial"])
        self.assertEqual(state["page"], "home")
        self.assertNotIn("spring", state["resume"])

    def test_saved_settings_and_favourites_across_restarts(self):
        self.key("watch", id="spring")
        self.t += 17
        self.key("favorite", enabled=True)
        self.key("set_volume", level=36)
        self.key("set_brightness", delta=-2)
        self.key("toggle_wifi", enabled=False)
        state = self.key("power_control", action="standby")
        self.assertEqual(state["playing"]["mode"], "")
        with self.assertRaises(Unavailable):
            self.key("toggle_wifi", enabled=True)
        self.assertEqual(self.key("power_control", action="on")["power"], "ON")
        restored = Television(self.catalog, self.preferences).state()
        self.assertEqual(restored["favorites"], ["spring"])
        self.assertEqual(restored["resume"], {"spring": 17.0})
        self.assertEqual((restored["volume"], restored["brightness"], restored["wifi_enabled"]),
                         (36, 63, False))

    def test_device_supports_user_media_outside_the_built_in_catalogue(self):
        path = self.directory / "自制短片.mp4"
        path.write_bytes(b"video")
        self.assertEqual(self.session.library(discover=True)["added"], 1)
        self.assertEqual(self.session.library(discover=True)["added"], 0)
        cat = self.catalog
        op = resolve({"功能": "播放", "操作": "播放", "参数": "自制短片"}, cat)
        tv = Television(cat)
        tv.apply(op)
        self.assertEqual(tv.state()["playing"]["id"], "自制短片")
        self.assertIn(path, cat.files.values())

    def test_channel_query_reads_live_guide_without_retuning(self):
        self.key("watch", id="spring")
        old = self.playing()
        result = self.model("现在CCTV5播什么", "频道", "查询", "CCTV5")
        self.assertIn("CCTV-5 体育", result["reply"])
        self.assertIn("篮下时刻", result["reply"])
        self.assertEqual(self.playing(), old)
        self.assertEqual(result["trace"]["changes"], {})

    def test_manual_and_model_use_the_same_device(self):
        self.key("set_volume", level=42)
        self.agent.control.assert_not_called()
        result = self.model("把音量调低六格", "音量", "降低", "6")
        self.assertEqual(result["trace"]["changes"]["volume"], [42, 36])
        self.assertEqual(self.session.state()["volume"], 36)
        self.agent.control.assert_called_once()
        prev = self.device.revision
        query = self.model("音量是多少", "音量", "查询")
        self.assertEqual(query["reply"], "音量 36")
        self.assertEqual(self.device.revision, prev)
        self.assertEqual(len(self.session.events), 3)

    def test_model_error_never_falls_back_to_rules(self):
        self.agent.control.side_effect = ModelUnavailable("offline")
        result = self.session.converse({"text": "把音量调到70"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["trace"]["result"], "offline")
        self.assertEqual(result["state"]["volume"], 25)
        self.assertNotIn("tool", result["trace"])
        self.assertEqual(self.key("set_volume", level=70)["volume"], 70)

    def test_model_mistakes_are_visible_but_not_silently_corrected(self):
        before = self.session.state()
        result = self.model("把音量调到31", "亮度", "设为", "45")
        self.assertEqual(result["trace"]["changes"], {"brightness": [before["brightness"], 45]})
        self.assertEqual(result["state"]["volume"], before["volume"])
        self.assertEqual(result["trace"]["tool"], {"name": "set_brightness", "args": {"level": 45}})
        self.agent.control.assert_called_once()

    def test_media_controls_and_consistency(self):
        self.key("watch", id="spring")
        self.t += 13
        self.assertTrue(self.model("先暂停一下，等会儿再看", "播放", "暂停")["ok"])
        self.assertFalse(self.model("往回退十一秒", "播放", "继续", "快退")["ok"])
        self.assertFalse(self.model("快进十二秒", "播放", "快进", "十二秒")["ok"])
        self.assertTrue(self.playing()["paused"])
        self.assertTrue(self.model("往回退十一秒", "播放", "快退", "11")["ok"])
        self.assertEqual(self.playing()["position"], 2)
        self.assertTrue(self.model("静音", "静音", "打开")["state"]["muted"])
        self.assertFalse(self.model("取消静音", "静音", "关闭")["state"]["muted"])

    def test_new_manual_input_supersedes_in_flight_inference(self):
        started, finish = threading.Event(), threading.Event()

        def slow(*_):
            started.set()
            finish.wait(timeout=3)
            return {"plan": {"功能": "电源", "操作": "关机", "参数": ""}}

        self.agent.control.side_effect = slow
        output = []
        worker = threading.Thread(target=lambda: output.append(self.session.converse({"text": "关机"})))
        worker.start()
        try:
            self.assertTrue(started.wait(timeout=2))
            self.key("watch", id="charge")
            with self.assertRaises(Unavailable):
                self.session.converse({"text": "开机"})
        finally:
            finish.set()
            worker.join(timeout=3)
        self.assertEqual(output[0]["trace"]["result"], "stale")
        self.assertEqual(self.playing()["id"], "charge")
        self.assertEqual(self.device.tv.power, "ON")

    def test_local_llm_request_carries_free_text_and_validates_response(self):
        agent = LocalAgent(10101)
        plan = {"功能": "音量", "操作": "设为", "参数": "53"}
        result = {"id": "test", "choices": [{"message": {"content": json.dumps(plan)}}]}
        with patch.object(agent, "_request", return_value=result) as request:
            output = propose(ModelClient(agent), "音量请设为五十三", "当前屏幕：直播", [])
            path, payload = request.call_args.args
            self.assertEqual(path, "/v1/chat/completions")
            self.assertIn("音量请设为五十三", payload["messages"][-1]["content"])
            self.assertEqual(output["plan"], plan)
            plan["功能"] = "unsupported"
            result["choices"][0]["message"]["content"] = json.dumps(plan)
            with self.assertRaises(ModelUnavailable):
                propose(ModelClient(agent), "请开始", "当前屏幕：首页", [])

    def test_hold_has_no_implicit_retry(self):
        model = LocalAgent(10101)
        session = TVEnvironment(self.device, model, policy=RawPolicy())
        content = json.dumps({"name": "hold", "args": {}})
        with patch.object(model, "_request", return_value={"choices": [{"message": {"content": content}}]}) as calls:
            result = session.converse({"text": "关闭无线网络"})
        calls.assert_called_once()
        self.assertEqual(result["trace"]["result"], "hold")
        self.assertTrue(result["state"]["wifi_enabled"])

    def test_all_default_channels_offer_distinct_programmes(self):
        from tv_demo.television.catalog import PROGRAMMES
        for key in PROGRAMMES:
            (self.directory / (key + ".mp4")).touch()
            (self.directory / (key + ".json")).write_text('{"seconds": 42}')
        catalog = Catalog(self.directory)
        for moment in (self.t, self.t+42, self.t+89):
            guide = catalog.guide(moment)
            self.assertEqual(len(guide), 14)
            self.assertEqual(len({ch["id"] for ch in guide}), len(guide))
            self.assertEqual({key for ch in catalog.channels.values() for key in ch.lineup}, set(PROGRAMMES))
            self.assertTrue(all(ch["next"] != ch["id"] for ch in guide))
            self.assertTrue(all(ch["upcoming"][0]["id"] == ch["next"] for ch in guide))

    def test_local_service_seeking_and_tool_endpoints(self):
        server = new_server(0, self.session)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def request(url, data=None, **headers):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                body = None if data is None else json.dumps(data).encode()
                conn.request("GET" if data is None else "POST", url, body,
                             {"Content-Type": "application/json", **headers})
                res = conn.getresponse()
                return res.status, res.read(), res.getheader("Content-Range")
            finally:
                conn.close()

        media = self.catalog.items["tokyo"].video
        self.assertEqual(request(media, Range="bytes=2-5"), (206, b"2345", "bytes 2-5/10"))
        self.assertEqual(request(media, Range="bytes=-2")[1], b"89")
        self.assertEqual(request(media, Range="bytes=7-")[1], b"789")
        self.assertEqual(request(media, Range="bytes=20-")[0], 416)
        self.assertEqual(request("/media/prefs.json")[0], 404)
        self.assertEqual(request("/")[0], 200)
        self.assertEqual(request("/api/remote", {"name": "pause"}, Origin="https://example.org")[0], 403)
        self.agent.control.return_value = {"plan": {"功能": "播放", "操作": "播放", "参数": "春之谷"}}
        first = json.loads(request("/api/agent", {"text": "播放春之谷"})[1])
        self.assertTrue(first["ok"])
        self.assertEqual(first["trace"]["strategy"], "app")
        self.assertEqual(request("/api/agent", {"text": "播放春之谷", "mode": "unknown"})[0], 400)
        self.assertNotIn("comparison_id", first["trace"])
        self.assertEqual(request("/api/agent", {"text": "播放春之谷", "mode": "guarded"})[0], 400)
        for kind in ("audit", "replan"):
            self.assertEqual(request("/api/compare", {"kind": kind})[0], 404)
        self.agent.control.assert_called_once()
        self.assertEqual(json.loads(request("/api/state")[1])["rev"], first["state"]["rev"])
        self.assertTrue(json.loads(request("/api/remote", {"name": "pause"})[1])["state"]["playing"]["paused"])
        self.assertEqual(json.loads(request("/api/state")[1])["playing"]["id"], "spring")
        self.assertEqual([e["source"] for e in json.loads(request("/api/events")[1])], ["remote", "model"])


if __name__ == "__main__":
    unittest.main()
