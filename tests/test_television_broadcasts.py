"""Deterministic station, player callback and control tests. No broadcast requests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock
from urllib.request import Request, urlopen

from tv_demo.television.model_tools import resolve
from tv_demo.television.broadcasts import STATIONS, with_local_stations
from tv_demo.television.catalog import LINEUP, PLAYLIST_KEYS, Catalog
from tv_demo.television.device import Command, Television, Unavailable
from tv_demo.television.server import new_server
from tv_demo.television.session import TVEnvironment
from tests.tv_fixtures import app_client


class BroadcastTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("spring", "charge", "bunny"):
            (self.root / f"{name}.mp4").touch()
            (self.root / f"{name}.json").write_text('{"seconds": 60}')
        self.catalog = Catalog(self.root, stations=STATIONS)
        self.prefs = self.root / "prefs.json"
        self.time = 100.0
        self.tv = Television(self.catalog, self.prefs, lambda: self.time)
        self.tv.tuner.seed(35)
        self.agent = app_client(model="controlled-response")
        self.session = TVEnvironment(self.tv, self.agent)

    def remote(self, name, **args):
        return self.session.remote(dict(name=name, args=args))["state"]["playing"]

    def report(self, playing, signal="playing", **fields):
        body = dict(serial=playing["serial"], station=playing["station"], signal=signal)
        if signal == "playing":
            body.update(width=1280, height=720, frames=125)
        return self.session.signal({**body, **fields})

    def test_dials_and_providers_do_not_alias_local_movies(self):
        ids = set()
        for ch in STATIONS:
            self.assertTrue(ch.streams)
            self.assertNotIn("portal", ch.public())
            self.assertNotIn(ch.id, ids)
            self.assertNotIn(ch.number, ids)
            ids.update([ch.id, ch.number])
            for label in (ch.name, ch.id, ch.number, *ch.aliases):
                self.assertEqual(self.catalog.channel(label), ch, label)
        for row in self.catalog.guide(self.time):
            self.assertNotIn(row["number"], ids)
            self.assertNotIn(row["channel_id"], ids)
            self.assertNotIn("CCTV", row["name"])
        self.assertEqual({ch.number for ch in STATIONS}, {"4", "18", "19", "25", "27"})
        self.assertEqual(self.catalog.channel("中央四套").id, "cctv4")
        for arg in ("CCTV-1", "CCTV13", "湖南卫视", "26", "42号频道", "西藏藏语卫视", "澳门资讯",
                    "41", "43号台", "44号频道", "澳视澳门", "澳门体育", "澳门综艺", "澳视", "澳門台",
                    "tdm", "tdmsport", "tdmshow", "vtibet", "tdmnews", "ysp_1", "CCTV-18",
                    "打开甘肃卫视", "切到25号频道", "25号频道吗",
                    "https://example.invalid/test.m3u8", None, {}):
            with self.assertRaises(Unavailable):
                self.remote("switch_channel", channel=arg)

    def test_saved_and_recent_skip_delisted_stations(self):
        old = ["vtibet", "ysp_1", "cctv4", "tdm", "tdmnews", "tdmsport", "tdmshow", "gstv"]
        self.prefs.write_text(json.dumps(dict(saved_stations=old, recent_stations=old)))
        state = Television(self.catalog, self.prefs).state()
        for key in ("saved_stations", "recent_stations"):
            self.assertEqual(state[key], ["cctv4", "gstv"])

    def test_surf_skips_local_and_conditional_stations(self):
        choices = {ch.id for ch in self.catalog.direct}
        self.assertEqual(choices, {"cctv4", "gstv", "cgtn", "cgdoc"})
        previous = ""
        for _ in range(18):
            p = self.remote("play_live")
            self.assertEqual((p["mode"], p["signal"]), ("broadcast", "tuning"))
            self.assertIn(p["station"], choices)
            self.assertNotEqual(p["station"], previous)
            previous = p["station"]
        self.assertEqual(self.tv.recent_stations, [])
        no_sources = Catalog(self.root, stations=[s for s in STATIONS if not s.surfable])
        with self.assertRaises(Unavailable):
            Television(no_sources).apply(Command("play_live", {}))

    def test_every_channel_accepts_its_own_name_only(self):
        # Derive names from the device, never from any evaluation utterances.
        for lineup in LINEUP.values():
            key = lineup[0]
            (self.root / f"{key}.mp4").touch()
            (self.root / f"{key}.json").write_text('{"seconds": 60}')
        self.catalog.discover()
        channels = (*self.catalog.stations, *self.catalog.channels.values())
        self.assertEqual(len(channels), len(STATIONS) + len(LINEUP))
        for channel in channels:
            displayed = channel.number.zfill(2)
            labels = [channel.name, *self.catalog.channel_aliases[channel.id]]
            labels.extend(displayed + suffix for suffix in ("", "台", "号台", "频道", "号频道"))
            for label in labels:
                self.assertEqual(self.catalog.channel(label), channel, label)
                plan = {"功能": "频道", "操作": "切换", "参数": label}
                self.assertEqual(resolve(plan, self.catalog).args, {"channel": channel.name})
            self.assertIsNone(self.catalog.channel("请切换到" + channel.name))

    def test_named_tune_replays_bound_station_without_inference(self):
        self.agent.control.return_value = {"plan": {"功能": "频道", "操作": "切换", "参数": "25号频道"}}
        initial = self.session.snapshot()
        entry = self.session.converse({"text": "换到25台"})["trace"]
        trial = TVEnvironment.replay(initial, [entry])
        self.assertEqual(trial.state()["playing"]["station"], "gstv")
        self.assertEqual(self.session.state(), trial.state())
        self.assertEqual(trial.events[0]["model_calls"], 0)
        self.assertNotIn("reception", trial.events[0])
        self.agent.control.assert_called_once()

    def test_only_new_random_connections_can_try_two_other_channels(self):
        p = self.remote("play_live")
        seen = set()
        for _ in range(3):
            self.assertNotIn(p["station"], seen)
            seen.add(p["station"])
            result = self.report(p, "failed")
            self.assertTrue(result["ok"])
            p = result["state"]["playing"]
        self.assertEqual(p["signal"], "failed")
        self.assertEqual(self.tv.recent_stations, [])
        first = self.remote("play_live")
        second = self.report(first, "failed")["state"]["playing"]
        self.assertFalse(self.report(first)["ok"])
        self.report(second)
        event = self.session.events[0]
        self.assertEqual(event["reception"]["station"], second["station"])
        self.assertEqual(event["reception"]["presented_frames"], 125)
        self.assertEqual(self.tv.recent_stations, [second["station"]])
        self.report(second, "waiting")
        failed = self.report(second, "failed")["state"]["playing"]
        self.assertEqual((failed["station"], failed["signal"]), (second["station"], "failed"))

    def test_named_channel_never_substitutes_or_invents_a_programme(self):
        p = self.remote("switch_channel", channel="4")
        self.assertNotIn("id", p)
        self.assertNotIn("正在播放《", self.tv.describe(channel="4"))
        self.assertNotIn("下一档", self.tv.describe(field="节目"))
        with self.assertRaises(Unavailable):
            self.report(p, width=0)
        self.assertEqual(self.tv.recent_stations, [])
        for signal in ("unlock", "unsupported", "failed"):
            self.assertTrue(self.report(p, signal)["ok"])
            self.assertEqual(self.tv.channel().id, "cctv4")
            self.assertEqual(self.tv.signal, signal)
        with self.assertRaises(Unavailable):
            self.remote("switch_channel", channel="CCTV-1")
        with self.assertRaises(Unavailable):
            self.tv.describe(channel="1")
        self.assertEqual(self.tv.recent_stations, [])
        self.assertEqual(self.remote("step_channel", step=1)["station"], self.catalog.direct[1].id)

    def test_network_pause_resume_and_sleep_reject_late_frames(self):
        first = self.remote("play_live")
        off = self.remote("toggle_wifi", enabled=False)
        self.assertEqual(off["signal"], "offline")
        self.assertFalse(self.report(first)["ok"])
        self.assertFalse(self.report(off)["ok"])
        restored = self.remote("toggle_wifi", enabled=True)
        self.assertEqual((restored["signal"], restored["station"]), ("tuning", first["station"]))
        self.assertFalse(self.report(first)["ok"])
        self.report(restored)
        for key in ("seek", "skip", "restart"):
            with self.assertRaises(Unavailable):
                self.remote(key)
        paused = self.remote("pause")
        self.assertTrue(paused["paused"])
        self.assertFalse(self.report(restored)["ok"])
        resumed = self.remote("resume")
        self.assertEqual((resumed["signal"], resumed["station"]), ("tuning", first["station"]))
        self.remote("set_sleep_timer", minutes=1)
        self.time += 60
        self.assertFalse(self.report(resumed)["ok"])
        self.assertEqual(self.tv.state()["power"], "OFF")

    def test_last_watched_saved_stations_and_pictures_persist_independently(self):
        self.remote("favorite", id="spring", enabled=True)
        self.report(self.remote("switch_channel", channel="甘肃台"))
        self.remote("favorite", enabled=True)
        self.remote("switch_channel", channel="CGTN 新闻")
        self.report(self.remote("switch_channel", channel="4"))
        old = self.remote("return_channel")
        self.assertEqual(old["station"], "gstv")
        self.report(old)
        self.remote("set_picture", picture_mode="电影")
        self.remote("set_picture", picture_fit="放大裁切")
        with self.assertRaises(Unavailable):
            self.remote("set_picture", picture_fit="arbitrary")
        saved = Television(self.catalog, self.prefs).state()
        self.assertEqual((saved["picture_mode"], saved["picture_fit"]), ("电影", "放大裁切"))
        self.assertEqual(saved["favorites"], ["spring"])
        self.assertEqual(saved["saved_stations"], ["gstv"])
        self.assertEqual(saved["recent_stations"], ["gstv", "cctv4"])
        self.remote("watch", id="spring")
        self.assertFalse(self.report(old)["ok"])
        self.assertEqual(self.tv.mode, "vod")

    def test_pure_model_cannot_fabricate_reception(self):
        self.agent.control.return_value = {"plan": {"功能": "直播", "操作": "打开直播", "参数": ""}}
        r = self.session.converse({"text": "随便打开一个直播"})
        self.assertEqual(r["trace"]["tool"]["name"], "play_live")
        self.assertNotIn("直播中", r["reply"])
        self.assertNotIn("reception", r["trace"])
        self.report(r["state"]["playing"])
        self.assertEqual(self.session.events[0]["receipt"]["code"], "playing")
        for action in ("打开", "播放", "切换"):
            self.agent.control.return_value = {"plan": {"功能": "频道", "操作": action, "参数": "甘肃卫视"}}
            result = self.session.converse({"text": "换到央视四套"})
            self.assertEqual(result["state"]["playing"]["station"], "gstv")
            self.assertEqual(result["trace"]["plan"]["操作"], action)

    def test_local_authorized_source_keeps_ids_and_never_takes_a_model_url(self):
        file = self.root / "stations.json"
        url = "https://example.invalid/live.m3u8"
        custom = dict(name="校园频道", number=80, provider="校园电视台", url=url)
        file.write_text(json.dumps([custom, dict(custom, name="甘肃卫视")]))
        stations = with_local_stations(file)
        cat = Catalog(self.root, stations=stations)
        self.assertEqual(cat.channel("80").name, "校园频道")
        plan = {"功能": "频道", "操作": "切换", "参数": "校园频道"}
        self.assertEqual(resolve(plan, cat).args["channel"], "校园频道")
        with self.assertRaises(Unavailable):
            resolve(plan, self.catalog)
        self.assertEqual(cat.channel("甘肃卫视").id, self.catalog.channel("甘肃卫视").id)
        self.assertEqual(cat.channel("甘肃卫视").streams, (url,))
        self.assertIn(cat.channel("甘肃卫视"), cat.direct)
        self.assertNotIn(url, str(Television(cat).state()))
        self.assertIsNone(cat.channel(url))
        for change in ({"url": "file:///foo"}, {"url": "https://example.invalid/show.html"},
                       {"url": url+"?x=1"}, {"number": 25}, {"number": 79},
                       {"name": "31"}, {"name": "动物世界"}, {"name": "城市漫游"}):
            file.write_text(json.dumps([{**custom, **change}]))
            with self.assertRaises(ValueError):
                with_local_stations(file, reserved=PLAYLIST_KEYS)

    def test_api_signal_and_web_assets(self):
        with new_server(0, self.session) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                for resource in ("/broadcast.js", "/channel_picker.js", "/television.css", "/api/library"):
                    with urlopen(base + resource, timeout=2) as res:
                        self.assertEqual(res.status, 200)
                p = self.remote("play_live")
                data = dict(serial=p["serial"], station=p["station"], signal="playing", width=720, height=480)
                req = Request(base + "/api/signal", json.dumps(data).encode(), {"Content-Type": "application/json"})
                with urlopen(req, timeout=2) as res:
                    self.assertEqual(json.load(res)["state"]["playing"]["resolution"], "720×480")
            finally:
                server.shutdown()
                thread.join(2)


if __name__ == "__main__":
    unittest.main()
