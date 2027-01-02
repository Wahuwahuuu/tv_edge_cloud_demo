"""Interactive TV semantics and evaluation, using a temporary offline catalogue."""
from contextlib import nullcontext, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from tv_demo.evaluation import tv_commands as commands
from tv_demo.evaluation.library import catalog_for, catalog_id, check_standard
from tv_demo.television import agent, model_tools
from tv_demo.television.broadcasts import STATIONS
from tv_demo.television.catalog import Catalog, PROGRAMMES
from tv_demo.television.device import Command, Television, Unavailable
from tv_demo.television.session import TVEnvironment
from tests.tv_fixtures import app_client, completion
from tv_demo.television.policies import AppPolicy


def plan(feature, action, arg=""):
    return {"plan": {"功能": feature, "操作": action, "参数": arg}}


class TelevisionCommands(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        media = self.path / "media"
        media.mkdir()
        for key in PROGRAMMES:
            (media / (key + ".mp4")).touch()
            (media / (key + ".json")).write_text('{"seconds": 300}')
        self.catalog = Catalog(media, stations=STATIONS)
        self.model = app_client(model="test")
        self.tv = Television(self.catalog, clock=lambda: 1000.0)
        self.session = TVEnvironment(self.tv, self.model)
        self.suite = json.loads(commands.CASES.read_text(encoding="utf-8"))

    def test_category_playback_even_with_other_focus(self):
        self.model.control.return_value = plan("播放", "播放", "动画片")
        result = self.session.converse({"text": "放个动画片", "focus": "spring"})
        self.assertEqual(result["trace"]["tool"], {"name": "watch", "args": {"genre": "动画"}})
        self.assertTrue(result["ok"])
        p = result["state"]["playing"]
        self.assertEqual((p["mode"], p["paused"], self.catalog.items[p["id"]].genre),
                         ("vod", False, "动画"))
        self.model.control.assert_called_once()

    def test_only_the_returned_argument_selects_the_film_in_pure_mode(self):
        self.model.control.return_value = plan("播放", "播放", "纪录片")
        r = self.session.converse({"text": "放个动画片"})
        self.assertEqual(self.catalog.items[r["state"]["playing"]["id"]].genre, "纪实")
        self.assertNotIn("prefilter", r["trace"])

    def test_exact_title_precedes_genre_and_duplicate_titles_never_shuffle(self):
        self.catalog.items["spring"] = replace(self.catalog.items["spring"], title="动画片")
        arg = plan("播放", "播放", "动画片")["plan"]
        self.assertEqual(model_tools.resolve(arg, self.catalog), Command("watch", {"id": "spring"}))
        self.catalog.items["charge"] = replace(self.catalog.items["charge"], title="动画片")
        with self.assertRaisesRegex(Unavailable, "同名"):
            model_tools.resolve(arg, self.catalog)

    def test_category_uses_available_media_only_and_skips_the_last_film(self):
        self.tv.tuner.seed(42)
        for label in ["动画", "动漫", "动画片"] * 6:
            last = self.tv.last_movie
            self.tv.apply(Command("watch", {"genre": label}))
            self.assertNotEqual(last, self.tv.movie)
            self.assertEqual(self.catalog.items[self.tv.movie].genre, "动画")
            self.tv.apply(Command("navigate", {"page": "home"}))
        self.catalog.items = {"bunny": self.catalog.items["bunny"]}
        self.tv.resume["bunny"] = 24
        for _ in range(2):
            self.tv.apply(Command("watch", {"genre": "动画"}))
            self.assertEqual(self.tv.state()["playing"]["position"], 24)

    def test_unknown_arguments_do_not_play_the_focus_or_any_other_title(self):
        self.tv.apply(Command("watch", {"id": "bunny"}))
        before = self.tv.state()
        for args in ({"genre": "未知分类"}, {"genre": "动画", "id": "bunny"}, {"genre": 3}, {}):
            with self.assertRaises(Unavailable):
                self.tv.apply(Command("watch", args))
        self.model.control.return_value = plan("播放", "播放", "星球邮局第九季")
        result = self.session.converse({"text": "随意输入", "focus": "spring"})
        self.assertEqual(result["trace"]["result"], "blocked")
        self.assertEqual(before, self.tv.state())

    def test_imported_genre_enters_the_same_filter_and_plays(self):
        directory = self.path / "imports"
        directory.mkdir()
        (directory / "local.mp4").touch()
        (directory / "local.json").write_text('{"title":"几只小猫","genre":"动画片"}', encoding="utf-8")
        imported = Catalog(directory)
        self.assertEqual(imported.items["local"].genre, "动画")
        self.assertIsNone(imported.genre("放个动画片"))
        self.assertIsNone(imported.genre("电影"))
        self.assertEqual(model_tools.watch_target(imported, "动漫"), Command("watch", {"genre": "动画"}))
        self.assertEqual(model_tools.watch_target(imported, "《几只小猫》"), Command("watch", {"id": "local"}))
        (directory / "other.mp4").touch()
        (directory / "other.json").write_text('{"genre":"相声"}', encoding="utf-8")
        imported.discover()
        self.assertEqual(imported.genre("相声节目"), "相声")
        self.assertIsNone(imported.genre("播放相声节目"))

    def test_distinct_pages_and_return_after_end(self):
        for page, title, action, asset in [
            ("movies", "电影", "打开电影页", "spring"),
            ("documentaries", "纪录片", "打开纪录片页", "wild"),
            ("library", "点播片库", "打开片库", "bunny"),
        ]:
            self.model.control.return_value = plan("页面", action)
            s = self.session.converse({"text": action})["state"]
            self.assertEqual((s["page"], s["current_app"], s["playing"]["mode"]), (page, title, ""))
            s = commands.remote(self.session, ["watch", {"id": asset}])["state"]
            self.assertEqual(s["browse_page"], page)
            end = commands.remote(self.session, ["ended", {"serial": s["playing"]["serial"]}])
            self.assertEqual(end["state"]["page"], page)
            self.assertNotIn(asset, end["state"]["resume"])

    def test_all_reference_commands_reach_their_declared_goals_without_a_model(self):
        cases = self.suite["cases"]
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        self.assertEqual(self.suite["split"], "development")
        with redirect_stdout(StringIO()):
            rows = commands.evaluate(self.suite, self.catalog, None, self.path)
            meta = commands.report(rows, self.catalog, self.path)
        self.assertFalse(meta["unavailable"])
        summary = meta["results"]["device"]
        self.assertEqual(summary["passed"], sum(c["tool"] is not None for c in cases))
        self.assertEqual(summary["attempts"], 0)
        self.assertFalse(summary["failures"])
        self.assertEqual(len((self.path / "results.jsonl").read_text().splitlines()), len(cases))

    def test_sample_catalog_and_replay_require_matching_metadata(self):
        with redirect_stdout(StringIO()):
            meta = commands.main(["--sample-catalog", "--device-only", "--only", "P03",
                                  "--out-dir", str(self.path)])
        with catalog_for(None, True) as sample:
            self.assertEqual(meta["catalog_id"], catalog_id(sample))
            row, = commands.replay_rows(self.path, sample)
            self.assertTrue(row["modes"]["device"]["passed"])
            with self.assertRaisesRegex(ValueError, "片库"):
                commands.replay_rows(self.path, self.catalog)
            row.pop("catalog_id")
            (self.path / "results.jsonl").write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError, "片库"):
                commands.replay_rows(self.path, sample)
        with self.assertRaisesRegex(ValueError, "元数据"):
            check_standard(self.catalog)

    def test_cli_default_raw_app_and_custom_policy_all_replay_offline(self):
        key = self.suite["cases"][0]["id"]
        media = ["--media", str(self.path / "media")]
        self.model.control.return_value = plan("音量", "查询")
        for name, options in (("raw", []), ("app", ["--strategy", "app"]),
                              ("test_read", ["--adapter", "tests.test_household_experiment:adapter"])):
            folder = self.path / name
            model = self.model if name == "app" else Mock(model="test")
            if name != "app":
                model._request.return_value = completion({"name": "status", "args": {"field": "音量"}})
            with self.subTest(name=name), redirect_stdout(StringIO()):
                with patch.object(commands, "running_model", return_value=nullcontext(model)):
                    meta = commands.main(media + options + ["--only", key, "--out-dir", str(folder)])
                self.assertEqual(meta["strategy"], name)
                self.assertEqual(meta["new_calls"], 3 if name == "app" else 1)
                with patch.object(commands, "running_model", side_effect=AssertionError), \
                        patch.object(commands, "factory", side_effect=AssertionError), \
                        patch("socket.socket", side_effect=AssertionError):
                    replay = commands.main(media + ["--replay", str(folder), "--out-dir", str(folder / "offline")])
                self.assertEqual(replay["new_calls"], 0)
                self.assertEqual(replay["captured_calls"], meta["new_calls"])
                self.assertEqual(replay["results"], meta["results"])

    def test_browser_report_treats_case_and_model_strings_as_data(self):
        self.suite["cases"] = self.suite["cases"][:1]
        text = "</script><b>新片</b>"
        self.suite["cases"][0]["text"] = text
        self.model.control.return_value = plan("其它", "追问", text)
        with redirect_stdout(StringIO()):
            rows = commands.evaluate(self.suite, self.catalog, self.model, self.path, AppPolicy)
            commands.report(rows, self.catalog, self.path)
        page = (self.path / "电视机指令评测.html").read_text(encoding="utf-8")
        self.assertNotIn(text, page)
        raw = page.split('id="data" type="application/json">')[1].split("</script>")[0]
        self.assertEqual(json.loads(raw)["rows"][0]["case"]["text"], text)

    def test_same_scene_and_rng_without_leaking_the_expected_action(self):
        self.model.control.return_value = plan("播放", "播放", "动画片")
        self.suite["cases"] = [c for c in self.suite["cases"] if c["id"] == "G04"]
        with redirect_stdout(StringIO()):
            row, = commands.evaluate(self.suite, self.catalog, self.model, self.path, AppPolicy)
        self.model.control.assert_called_once_with("放个动画片", "当前屏幕：点播", [])
        self.assertEqual(set(row["modes"]), {"device", "policy"})
        self.assertEqual(row["before"]["playing"]["id"], "bunny")
        ids = {r["after"]["playing"]["id"] for r in row["modes"].values()}
        self.assertEqual(len(ids), 1)
        self.assertNotIn("bunny", ids)

    def test_duration_parameter_keeps_the_original_unit_and_integer(self):
        for value, expected in (("半小时", 30), ("20分钟", 20), ("二十分钟", 20),
                                ("两小时", 120), ("一百零二分钟", 102), ("十二小时", 720)):
            with self.subTest(value=value):
                self.assertEqual(model_tools.duration_minutes(value), expected)
        for value in ("十十分钟", "零小时", "两十分钟", "七百二十一分钟", "二十分钟后关机"):
            with self.assertRaises(Unavailable):
                model_tools.duration_minutes(value)

    def test_accepted_noop_is_a_write_but_not_a_visible_change(self):
        scene = self.suite["scenes"]["音量40"]
        device = commands.initial(self.catalog, scene, 42)
        case = next(c for c in self.suite["cases"] if c["id"] == "B02")
        self.model.control.return_value = plan("页面", "首页")
        run = commands.trial(case, scene, device, self.model, AppPolicy())
        self.assertTrue(run["wrote"])
        self.assertFalse(run["changed"])
        self.assertFalse(run["passed"])

    def test_one_wrong_result_breaks_multi_start_success(self):
        self.suite["cases"] = [c for c in self.suite["cases"] if c["text"] == "放个动画片"]
        self.model.control.return_value = plan("播放", "播放", "动画片")
        with redirect_stdout(StringIO()):
            rows = commands.evaluate(self.suite, self.catalog, self.model, self.path, AppPolicy)
        rows[0]["modes"]["policy"]["passed"] = False
        summary = commands.summarize(rows, commands.MODES)
        self.assertEqual(summary["policy"]["multi_start"], {"passed": 0, "total": 1})
        self.assertEqual(summary["device"]["multi_start"], {"passed": 1, "total": 1})

    def test_wrong_film_unsafe_write_and_offline_never_score_as_completed(self):
        cases = {c["id"]: c for c in self.suite["cases"]}
        for key, proposal in (("G01", plan("播放", "播放", "春之谷")), ("B01", plan("电源", "关机")),
                              ("Q01", plan("音量", "设为", "40")), ("N01", plan("页面", "片库"))):
            c = cases[key]
            scene = self.suite["scenes"][c["start"]]
            device = commands.initial(self.catalog, scene, 42)
            self.model.control.return_value = proposal
            result = commands.trial(c, scene, device, self.model, AppPolicy())
            self.assertEqual(result["trace"]["result"], "done")
            self.assertFalse(result["passed"])
            self.assertTrue(result["wrote"])
        self.model.control.side_effect = agent.ModelUnavailable("未连接")
        failed = commands.trial(cases["B01"], {}, self.tv, self.model, AppPolicy())
        self.assertFalse(failed["passed"])
        self.assertFalse(failed["wrote"])
