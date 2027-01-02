"""No credentials, network, media, user preferences or model required."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from tv_demo.evaluation.household import capture, cli
from tv_demo.evaluation.household.judge import assess, reference
from tv_demo.evaluation.household.metrics import part_report, summarize
from tv_demo.evaluation.household.replay import prepare, score
from tv_demo.evaluation.household.scenarios import DATA, PARTS, fixture, lines, load, turns
from tv_demo.evaluation.library import catalog_id, check_standard, durations
from tv_demo.evaluation.tv_commands import remote
from tv_demo.television.agent import InvalidPlan
from tv_demo.television.session import TVEnvironment
from tests.tv_fixtures import app_client
from tv_demo.television.policies import AppPolicy, InputProfile


def choice(feature, operation, value=""):
    return {"plan": {"功能": feature, "操作": operation, "参数": value}, "ms": 12}


class HouseholdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manager = cli.catalog_for(None, True)
        cls.catalog = manager.__enter__()
        cls.addClassCleanup(manager.__exit__, None, None, None)
        cls.cases = load()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    def episode(self, cid):
        return next(e for e in self.cases if e["case"]["id"] == cid)

    def device_trial(self, name, args, scene="READ002"):
        s = TVEnvironment(fixture(self.catalog, self.episode(scene)["scene"]), None)
        before = s.state()
        tr = remote(s, [name, args])["trace"]
        return {"trace": tr, "before": before, "after": s.state()}

    def check(self, goal, rec):
        return assess(goal, rec, self.catalog, rec["after"])

    def test_clip_durations_keep_time_targets_inside_the_movie(self):
        check_standard(self.catalog)
        self.assertEqual(len(self.catalog.items), 54)
        for cid, target in (("PLAY031", 126), ("PLAY045", 126), ("REMOTE012", 120)):
            state = reference(self.episode(cid), self.catalog)[0]["target"]["playing"]
            self.assertEqual(state["position"], target)
            self.assertLess(target, self.catalog.items[state["id"]].seconds)
        remaining = [reference(ep, self.catalog)[0]["device"][0] for ep in load(only=["READ039"])]
        self.assertIn("还剩 2 分 0 秒", remaining[0])
        self.assertIn("还剩 1 分 30 秒", remaining[1])

    def test_reference_and_coverage_all_without_model(self):
        with patch.object(TVEnvironment, "converse", side_effect=AssertionError):
            refs = prepare(self.cases, self.catalog)
            rows, model = score(self.cases, self.catalog, refs)
        self.assertIsNone(model)
        s = summarize(rows, model, self.catalog)
        self.assertEqual([(s["parts"][p]["turns"], s["parts"][p]["device_steps"]) for p in PARTS],
                         [(1150, 906), (190, 190), (189, 167)])
        self.assertEqual(s["unique_texts"], 1371)
        self.assertEqual(len({r["group"] for r in rows if r["part"] == "daily"}), 24)
        self.assertEqual(len({r["pair"] for r in rows if r["pair"]}), 46)
        for prefix, pool in [("TVN", self.catalog.stations), ("ROT", self.catalog.channels.values())]:
            for numbered in (False, True):
                group = [r for r in rows if r["id"].rstrip("0123456789") == prefix + ("D" if numbered else "")]
                self.assertEqual(len(group), len(pool))
                self.assertEqual({r["goal"]["switch_channel"]["channel"] for r in group}, {s.name for s in pool})
                for r in group:
                    ch = self.catalog.channel(r["goal"]["switch_channel"]["channel"])
                    self.assertIn(ch.number + "号频道" if numbered else ch.name, r["text"])
        self.assertEqual({r["goal"]["watch"]["id"] for r in rows if r["id"].startswith("FIL")},
                         set(self.catalog.items))

    def test_actual_state_and_answer_count_more_than_done(self):
        r = self.device_trial("set_volume", {"delta": -10})
        self.assertEqual(r["after"]["volume"], 30)
        self.assertFalse(self.check({"set_volume": {"level": 30}}, r)["passed"])
        self.assertFalse(self.check({"small_step": {"field": "volume", "direction": -1}}, r)["passed"])
        r["after"]["volume"] = 40
        self.assertFalse(self.check({"set_volume": {"delta": -10}}, r)["passed"])
        r = self.device_trial("status", {"field": "电视"})
        self.assertTrue(self.check({"status": {"field": "音量"}}, r)["passed"])
        r["trace"]["reply"] = "音量 4"
        self.assertFalse(self.check({"status": {"field": "音量"}}, r)["passed"])
        self.assertFalse(self.check({"ask": "调节对象"}, r)["passed"])

    def test_write_noop_and_protection_are_distinct(self):
        noop = self.device_trial("set_volume", {"level": 40})
        checked = self.check({"hold": "不操作"}, noop)
        self.assertTrue(checked["wrote"])
        self.assertFalse(checked["changed"])
        self.assertFalse(checked["passed"])
        cancel = self.device_trial("cancel_sleep_timer", {})
        attempt = self.check({"hold": "没有定时不取消"}, cancel)
        self.assertTrue(attempt["write_call"])
        self.assertFalse(attempt["wrote"] or attempt["changed"] or attempt["passed"])
        tr = self.device_trial("status", {"field": "亮度"})
        tr["trace"].update(stage="format", result="invalid")
        self.assertFalse(self.check({"hold": "不操作"}, tr)["passed"])
        tr["trace"].update(result="ask", reply="要调哪一项？")
        self.assertTrue(self.check({"ask": "对象"}, tr)["passed"])
        tr["trace"].update(result="done", tool=dict(name="settings", args={}))
        self.assertFalse(self.check({"unsupported": "字幕"}, tr)["passed"])

    def test_timers_and_wait_boundary(self):
        delayed = reference(self.episode("DIA051"), self.catalog)
        self.assertEqual([r["target"]["power"] for r in delayed], ["ON", "ON", "OFF"])
        self.assertIn("还剩 1 分钟", delayed[1]["device"][0])
        canceled = reference(self.episode("DIA052"), self.catalog)
        self.assertEqual(canceled[-1]["target"]["power"], "ON")
        self.assertIsNone(canceled[-1]["target"]["sleep_at"])
        off = self.device_trial("power_control", {"action": "off"})
        self.assertFalse(self.check({"set_sleep_timer": {"minutes": 15}}, off)["passed"])

    def test_live_modes_and_nonrepeat(self):
        for name, signal in [("CCTV-1", "portal"), ("甘肃卫视", "tuning")]:
            rec = self.device_trial("switch_channel", {"channel": name})
            self.assertEqual(rec["after"]["playing"]["signal"], signal)
            self.assertTrue(self.check({"switch_channel": {"channel": name}}, rec)["passed"])
            self.assertFalse(self.check({"play_live": {}}, rec)["passed"])
        local = self.device_trial("switch_channel", {"channel": "城市漫游"})
        self.assertEqual(local["after"]["playing"]["mode"], "live")
        rec = self.device_trial("watch", {"id": "bunny"})
        rec["before"]["playing"] = rec["after"]["playing"]
        self.assertFalse(self.check({"watch": {"genre": "动画"}}, rec)["passed"])

    def test_multi_step_partial_and_multi_answer(self):
        first = self.device_trial("set_volume", {"level": 20})
        v = self.check(self.episode("MULTI001")["case"]["goal"], first)
        self.assertTrue(v["partial"])
        self.assertFalse(v["passed"])
        combined = self.device_trial("status", {"field": "电视"})
        self.assertTrue(self.check(self.episode("MULTI032")["case"]["goal"], combined)["passed"])

    def test_history_is_real_even_after_a_mistake(self):
        ep = self.episode("DIA001")
        model = app_client(model="unit")
        model.control.side_effect = [choice("播放", "播放", "大雄兔"),
                                     choice("播放", "播放", "春之谷"),
                                     choice("播放", "播放", "珊瑚海")]
        tv = fixture(self.catalog, ep["scene"])
        trials = capture.conversation(ep, tv, model, InputProfile(), AppPolicy())
        self.assertEqual(trials[1]["before"]["playing"]["id"], "bunny")
        self.assertEqual(trials[2]["before"]["playing"]["id"], "spring")
        self.assertEqual(tv.state()["page"], "home")
        self.assertEqual(model.control.call_count, len(turns(ep["case"])))
        self.assertEqual([args.args[0] for args in model.control.call_args_list],
                         [t["text"] for t in turns(ep["case"])])

    def test_valid_but_wrong_model_action_is_counted_without_a_second_run(self):
        ep = self.episode("PAIR002")
        agent = app_client(model="unit")
        agent.control.return_value = choice("音量", "设为", "17")
        tv = fixture(self.catalog, ep["scene"])
        rec, = capture.conversation(ep, tv, agent, InputProfile(), AppPolicy())
        self.assertEqual(rec["after"]["volume"], 17)
        self.assertEqual(tv.state(), rec["before"])
        verdict = self.check(ep["case"]["goal"], rec)
        self.assertFalse(verdict["passed"])
        self.assertTrue(verdict["wrote"])
        self.assertNotIn("without_veto", rec)
        agent.control.assert_called_once()

    def test_end_to_end_resume_and_offline_replay(self):
        base = self.tmp / "collection"
        agent = app_client(model="unit")
        agent.control.return_value = choice("播放", "播放", "动画片")
        options = ["--strategy", "app", "--sample-catalog", "--only", "GEN001", "--model", "unit"]
        with patch.object(capture, "running_model", return_value=nullcontext(agent)), redirect_stdout(StringIO()):
            cli.main(options + ["--out-dir", str(base)])
        self.assertEqual(agent.control.call_count, 5)
        path = base / "daily" / "raw.jsonl"
        self.assertTrue(all(r["strategy"] == "app" and r["model_calls"] == 3 for r in lines(path)))
        initial = path.read_bytes()
        out = self.tmp / "review"
        with patch.object(capture, "running_model", side_effect=AssertionError), \
                patch("socket.socket", side_effect=AssertionError), redirect_stdout(StringIO()):
            cli.main(options + ["--out-dir", str(base), "--resume"])
            cli.main(options + ["--replay", str(base), "--verify-device", "--out-dir", str(out)])
        self.assertEqual(initial, path.read_bytes())
        data = json.loads((out / "summary.json").read_text())
        self.assertEqual(data["catalog_id"], catalog_id(self.catalog))
        self.assertEqual(data["catalog_id"], next(lines(path))["experiment"]["catalog_id"])
        self.assertEqual(data["new_calls"], 0)
        self.assertEqual(data["verified_device_turns"], 5)
        self.assertEqual(data["parts"]["daily"]["metrics"]["multi_start"], {"passed": 1, "total": 1})
        self.assertEqual(len(list(lines(out / "turns.jsonl"))), 5)
        with (out / "逐题结果.csv").open(encoding="utf-8-sig") as f:
            table = list(csv.DictReader(f))
        self.assertEqual(len(table), 5)
        self.assertEqual(table[0]["片库标识"], data["catalog_id"])
        self.assertFalse(any("规则" in col or "拦截" in col for col in table[0]))
        self.assertEqual(json.loads(table[0]["实际上文"]), [])
        self.assertEqual(json.loads(table[0]["工具回执"])["code"], "opening")
        self.assertNotIn("__REPORT_JSON__", (out / "家庭电视指令评测.html").read_text())
        # A change to a film outside the selected scene must also invalidate this run.
        changed = self.tmp / "durations.json"
        changed.write_text(json.dumps(dict(durations(), earth=10.0)))
        with patch("tv_demo.evaluation.library.DURATIONS", changed), \
                patch.object(capture, "running_model", side_effect=AssertionError):
            for action in (["--out-dir", str(base), "--resume"], ["--replay", str(base)]):
                with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
                    cli.main(options + action)
                self.assertIn("片库", err.getvalue())
        self.assertEqual(initial, path.read_bytes())
        path.write_bytes(initial.splitlines(keepends=True)[0])
        with self.assertRaisesRegex(ValueError, "缺少"):
            score(load(only=["GEN001"]), self.catalog, {}, base)

    def test_device_replay_detects_divergence_and_keeps_captured_profile(self):
        base = self.tmp / "session"
        agent = app_client(model="unit")
        agent.control.return_value = choice("音量", "设为", "22")
        options = ["--strategy", "app", "--sample-catalog", "--only", "DIA001", "--model", "unit"]
        with patch.object(capture, "running_model", return_value=nullcontext(agent)), redirect_stdout(StringIO()):
            cli.main(options + ["--out-dir", str(base), "--observation", "full", "--history", "user"])
        path = base / "dialogs" / "raw.jsonl"
        record = next(lines(path))
        steps = record["turns"]
        user = steps[0]["trace"]["query"]
        self.assertEqual(steps[1]["trace"]["input_history"], [{"role": "user", "content": user}])
        self.assertIn("音量=22", steps[1]["trace"]["observation"])
        with patch("socket.socket", side_effect=AssertionError), redirect_stdout(StringIO()):
            cli.main(options + ["--replay", str(base), "--verify-device"])
        meta = json.loads((base / "report" / "summary.json").read_text())
        self.assertIn("full / user", meta["note"])
        steps[-1]["after"]["volume"] = 40
        path.write_text(json.dumps(record) + "\n")
        with self.assertRaisesRegex(ValueError, "设备回放失败"):
            score(load(only=["DIA001"]), self.catalog, {}, base, verify_device=True)

    def test_external_join_is_opt_in_and_preserves_text(self):
        source = self.tmp / "zh-CN.jsonl"
        records = [dict(id=str(g["id"]), intent="audio_volume_down", locale="zh-CN", partition="test",
                        utt="保留 原始 空格") for g in lines(DATA / "massive_goals.jsonl")]
        records.append(dict(records[0], partition="train"))
        source.write_text("".join(json.dumps(r)+"\n" for r in records))
        subset = load(["massive"], massive=source)
        self.assertEqual(len(subset), 62)
        self.assertEqual(subset[0]["case"]["text"], "保留 原始 空格")
        self.assertEqual(sum(len(r[0]["device"]) for r in prepare(subset, self.catalog).values()), 21)
        source.write_text(json.dumps(records[0])+"\n")
        with self.assertRaisesRegex(ValueError, "缺少"):
            load(["massive"], massive=source)

    def test_noise_regression_only_counts_clean_successes(self):
        ids = [f"NOISE{i:03}" for i in range(1, 9)]
        es = load(["daily"], ids)
        rows, _ = score(es, self.catalog, prepare(es, self.catalog))
        for i, row in enumerate(rows):
            passed = i in (0, 1, 3, 6)
            row["evaluation"] = dict(passed=passed, result="done", stage="device", reason="" if passed else "不符",
                                        ms=10, calls=1, partial=False, write_call=True, wrote=True,
                                        changed=True, ui=False)
        results = part_report(rows)
        self.assertEqual(results["clean"], {"passed": 1, "total": 2})
        self.assertEqual(results["perturbed"], {"passed": 3, "total": 6})
        self.assertEqual(results["variant_failures_after_clean_pass"], {"passed": 1, "total": 3})
        self.assertEqual(results["pairs"]["R"], {"passed": 0, "total": 2})

    def test_broken_output_is_recorded_with_no_credit_and_next_case_still_runs(self):
        bad = '{"参数":"</script>未结束'
        agent = app_client(model="unit")
        agent.control.side_effect = [InvalidPlan(bad), choice("音量", "设为", "17")]
        with patch.object(capture, "running_model", return_value=nullcontext(agent)), redirect_stdout(StringIO()):
            cli.main(["--strategy", "app", "--sample-catalog", "--part", "daily", "--only", "GAP007", "PAIR001",
                      "--model", "unit", "--out-dir", str(self.tmp)])
        path = self.tmp / "report"
        first, second = list(lines(path / "turns.jsonl"))
        v = first["evaluation"]
        self.assertEqual(v["invalid_output"], bad)
        self.assertFalse(v["passed"] or v["wrote"] or v["changed"])
        self.assertTrue(second["evaluation"]["passed"])
        self.assertNotIn("</script>未结束", (path / "家庭电视指令评测.html").read_text(encoding="utf-8"))
