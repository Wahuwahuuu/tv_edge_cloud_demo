"""Deterministic station, player callback and control tests. No broadcast requests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

from tv_demo.television.agent import authorize
from tv_demo.television.broadcasts import STATIONS, with_local_stations
from tv_demo.television.catalog import LINEUP, PLAYLIST_KEYS, Catalog
from tv_demo.television.device import Command, Television, Unavailable
from tv_demo.television.server import new_server
from tv_demo.television.session import Session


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
        self.agent = Mock(model="controlled-response")
        self.session = Session(self.tv, self.agent)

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
            self.assertEqual(bool(ch.streams), not bool(ch.portal))
            self.assertNotIn(ch.id, ids)
            self.assertNotIn(ch.number, ids)
            ids.update([ch.id, ch.number])
            for label in (ch.name, ch.id, ch.number, *ch.aliases):
                self.assertEqual(self.catalog.channel(label), ch, label)
        for row in self.catalog.guide(self.time):
            self.assertNotIn(row["number"], ids)
            self.assertNotIn(row["channel_id"], ids)
            self.assertNotIn("CCTV", row["name"])
        self.assertEqual(self.catalog.channel("CCTV13").number, "13")
        self.assertEqual(self.catalog.channel("中央四套").id, "cctv4")
        self.assertEqual(self.catalog.channel("CCTV-15").name, "CCTV-15 音乐")
        for arg in ("CCTV-18", "打开甘肃卫视", "切到25号频道", "25号频道吗",
                    "https://example.invalid/test.m3u8", None, {}):
            with self.assertRaises(Unavailable):
                self.remote("switch_channel", channel=arg)

    def test_surf_skips_local_portal_and_conditional_stations(self):
        choices = {ch.id for ch in self.catalog.direct}
        self.assertTrue({"cctv4", "gstv", "vtibet"} <= choices)
        self.assertFalse(choices.intersection({"jiangning", "tdmsport", "tdmshow", "tdm", "ysp_1"}))
        previous = ""
        for _ in range(18):
            p = self.remote("play_live")
            self.assertEqual((p["mode"], p["signal"]), ("broadcast", "tuning"))
            self.assertIn(p["station"], choices)
            self.assertNotEqual(p["station"], previous)
            previous = p["station"]
        self.assertEqual(self.tv.recent_stations, [])
        no_sources = Catalog(self.root, stations=[s for s in STATIONS if s.portal])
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
            command = Command("switch_channel", {"channel": channel.name})
            displayed = channel.number.zfill(2)
            self.assertEqual(self.catalog.channel(displayed), channel)
            for label in self.catalog.channel_names.aliases[channel.id]:
                authorize(command, "请切换到" + label, [], None, self.catalog)
            for suffix in ("台", "号台", "频道", "号频道"):
                self.assertEqual(self.catalog.channel(displayed + suffix), channel)
                authorize(command, "请切换到" + displayed + suffix, [], None, self.catalog)
            for requested in channels:
                text = "请切换到" + requested.name
                if channel == requested:
                    authorize(command, text, [], None, self.catalog)
                else:
                    with self.assertRaises(Unavailable, msg=(requested.name, channel.name)):
                        authorize(command, text, [], None, self.catalog)
            for sentence in ("不要切换到{}", "半个小时后切换到{}", "现在是{}吗"):
                with self.assertRaises(Unavailable, msg=(sentence, channel.name)):
                    authorize(command, sentence.format(channel.name), [], None, self.catalog)

    def test_channel_guard_understands_scope_and_distinct_editions(self):
        def check(name, text):
            channel = self.catalog.channel(name)
            authorize(Command("switch_channel", {"channel": channel.name}), text, [], None, self.catalog)

        for name, text in [
            ("gstv", "现在换到甘肃台"), ("gstv", "换到25号台"),
            ("CCTV-5+", "别切到CCTV-5，换到 CCTV5+"),
            ("CCTV-10", "半小时后出门，现在切到中央十套"),
            ("CCTV-11", "请切到第十一套"),
            ("湖南卫视", "想看芒果台"), ("cgdoc", "帮我换到CGTN 纪录片"),
            ("ysp_20", "打开 CCTV-4 央视频"), ("gstv", "能帮我切到甘肃卫视吗？"),
        ]:
            check(name, text)
        for name, text in [
            ("gstv", "打开甘肃卫视节目单"), ("gstv", "在手机上打开甘肃卫视"),
            ("gstv", "切到甘肃台，先别动"), ("gstv", "切到甘肃卫视或湖南卫视"),
            ("gstv", "不要切到甘肃卫视，再切到甘肃台"), ("gstv", "如果比赛开始就切到甘肃卫视"),
            ("gstv", "半小时后，切到甘肃台"), ("gstv", "把甘肃卫视音量调到20"),
            ("gstv", "把音量调到25台"), ("CCTV-5+", "把五加的音量加两格"),
            ("CCTV-5", "切换到05+号频道"), ("CCTV-4", "切换到104号频道"),
            ("gstv", "切到甘肃卫视了吗？"), ("CCTV-5", "切到CCTV-5+"),
            ("CCTV-1", "请切到CCTV-18"), ("CCTV-1", "切换到CCTV-10"),
            ("CCTV-1", "切换到第十一套"),
            ("CCTV-4", "打开CCTV4 央视频"), ("cgtn", "换到 CGTN 纪录"),
        ]:
            with self.assertRaises(Unavailable, msg=(name, text)):
                check(name, text)
        for command in (Command("play_live", {}), Command("step_channel", {"step": 1}),
                        Command("return_channel", {})):
            with self.assertRaises(Unavailable):
                authorize(command, "切到甘肃卫视直播频道", [], None, self.catalog)

    def test_pure_and_guarded_replay_the_same_named_tune_without_connecting(self):
        self.agent.propose.return_value = {"plan": {"功能": "频道", "操作": "切换", "参数": "CCTV-5"}}
        for mode in ("pure", "guarded"):
            with self.subTest(mode=mode):
                entry = self.session.converse({"text": "请切到CCTV-5+", "mode": mode})["trace"]
                before = self.tv.state()
                other = self.session.compare(entry)["comparison"]
                self.assertEqual(entry["tool"], other["tool"])
                self.assertEqual(self.tv.state(), before)
                passed, vetoed = (entry, other) if mode == "pure" else (other, entry)
                self.assertEqual(passed["result"], "done")
                self.assertEqual((vetoed["result"], vetoed["stage"], vetoed["changes"]), ("blocked", "rules", {}))
                self.assertNotIn("reception", other)
        self.assertEqual(self.agent.propose.call_count, 2)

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
        portal = self.remote("switch_channel", channel="CCTV-1")
        self.assertEqual(portal["signal"], "portal")
        self.assertFalse(self.report(portal)["ok"])
        self.assertEqual(self.tv.recent_stations, [])
        self.assertNotIn("直播中", self.tv.describe(channel="1"))
        self.assertEqual(self.remote("step_channel", step=1)["station"], self.catalog.direct[0].id)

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
        self.remote("switch_channel", channel="CCTV-1")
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

    def test_pure_model_menu_and_preview_cannot_fabricate_reception(self):
        self.agent.propose.return_value = {"plan": {"功能": "直播", "操作": "打开直播", "参数": ""}}
        with patch("tv_demo.television.session.authorize", side_effect=AssertionError):
            r = self.session.converse({"text": "随便打开一个直播"})
        self.assertEqual(r["trace"]["tool"]["name"], "play_live")
        self.assertNotIn("直播中", r["reply"])
        self.assertNotIn("reception", r["trace"])
        self.report(r["state"]["playing"])
        before = self.tv.state()
        prefs = self.prefs.read_bytes()
        trial = self.session.compare({"comparison_id": r["trace"]["comparison_id"]})["comparison"]
        self.assertTrue(trial["preview"])
        self.assertNotIn("reception", trial)
        self.assertEqual(self.tv.state(), before)
        self.assertEqual(self.prefs.read_bytes(), prefs)
        for action in ("打开", "播放", "切换"):
            self.agent.propose.return_value = {"plan": {"功能": "频道", "操作": action, "参数": "甘肃卫视"}}
            result = self.session.converse({"text": "换到央视四套"})
            self.assertEqual(result["state"]["playing"]["station"], "gstv")
            self.assertEqual(result["trace"]["plan"]["操作"], action)

    def test_local_authorized_source_keeps_ids_and_never_takes_a_model_url(self):
        file = self.root / "stations.json"
        url = "https://example.invalid/live.m3u8"
        custom = dict(name="校园频道", number=80, provider="校园电视台", url=url)
        file.write_text(json.dumps([custom, dict(custom, name="浙江卫视")]))
        stations = with_local_stations(file)
        cat = Catalog(self.root, stations=stations)
        self.assertEqual(cat.channel("80").name, "校园频道")
        command = Command("switch_channel", {"channel": "校园频道"})
        authorize(command, "切换到校园频道", [], None, cat)
        with self.assertRaises(Unavailable):
            authorize(command, "切换到校园频道", [], None, self.catalog)
        self.assertEqual(cat.channel("浙江卫视").id, self.catalog.channel("浙江卫视").id)
        self.assertEqual(cat.channel("浙江卫视").portal, "")
        self.assertIn(cat.channel("浙江卫视"), cat.direct)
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
