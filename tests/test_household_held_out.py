"""Test only by re-encoding existing public development annotations."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tv_demo.evaluation.household import capture, cli
from tv_demo.evaluation.household.held_out import FIELDS, load_held_out
from tv_demo.evaluation.household.scenarios import DATA, PARTS, lines, load
from tv_demo.television.agent import LocalAgent
from tv_demo.television.tools import TOOLS


class AnnotationsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "public.json"
        ex = load(only=["READ003"])[0]
        self.data = dict(schema_version=1, split="held_out", scenes={ex["start"]: ex["scene"]}, cases=[ex["case"]])

    def write(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(self.path)

    def test_catalogue_and_public_roundtrip_validation(self):
        schema = json.loads((DATA / "held_out" / "schema.json").read_text(encoding="utf-8"))
        defs = schema["$defs"]
        goals = defs["step"]["properties"]
        # The frozen v1 labels cover the original 24 tools, not library lookup.
        self.assertEqual(set(goals) - {"small_step"} | {"ask", "hold"}, set(TOOLS) - {"search_library"})
        self.assertEqual(defs["status"]["properties"]["field"]["enum"], list(FIELDS))
        scenes = json.loads((DATA / "scenes.json").read_text(encoding="utf-8"))
        self.write(dict(self.data, scenes=scenes, cases=[c for p in PARTS for c in lines(DATA / (p + ".jsonl"))]))
        self.assertEqual(load_held_out(self.path), [dict(ep, part="held_out") for ep in load()])
        out = StringIO()
        with patch("socket.socket", side_effect=AssertionError), patch.object(capture, "running_model", side_effect=AssertionError), \
                redirect_stdout(out):
            cli.main(["--validate-only", "--cases", str(self.path)])
        self.assertIn("1529 轮", out.getvalue())
        self.assertNotIn(self.data["cases"][0]["text"], out.getvalue())
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_wrong_shape_duplicate_or_ambiguous_annotations(self):
        case = self.data["cases"][0]
        for data in (dict(self.data, cases=[]), dict(self.data, split="development"), dict(self.data, schema_version=True),
                     dict(self.data, unexpected="x"), dict(self.data, cases=[case, case]),
                     dict(self.data, scenes={"other": {}}), dict(self.data, cases=[dict(case, starts=case["starts"]*2)]),
                     dict(self.data, cases=[dict(case, text=" ")]), dict(self.data, cases=[dict(case, wait=-1)]),
                     dict(self.data, cases=[dict(case, turns=[])])):
            self.write(data)
            with self.assertRaises(ValueError):
                load_held_out(self.path)
        self.path.write_text('{"cases": [],"cases": []}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重复字段"):
            load_held_out(self.path)

    def test_arguments_are_typed_and_references_must_be_executable(self):
        for invalid in ({"mute": {"enabled": 1}}, {"set_volume": {"level": True}},
                        {"set_volume": {"level": 80, "delta": -1}}, {"set_brightness": {"delta": 0}},
                        {"set_sleep_timer": {"minutes": 721}}, {"set_picture": {}}, {"seek": {"seconds": 5}},
                        {"status": {"field": "其它"}}, {"status": {"channel": "CCTV-4"}},
                        {"hold": ""}, {"steps": [{"hold": "x"}, {"ask": "x"}]}, {"steps": {}},
                        {"small_step": {"direction": True, "field": "volume"}}, {"unknown": {}}):
            changed = deepcopy(self.data)
            changed["cases"][0]["goal"] = invalid
            self.write(changed)
            with self.subTest(goal=invalid), self.assertRaises(ValueError):
                load_held_out(self.path)
        for setup in ([["seek", {"position": 2}]], [["signal"]], [["status"]], [["nonexistent"]]):
            self.write(dict(self.data, scenes={key: dict(setup=setup) for key in self.data["scenes"]}))
            with patch("socket.socket", side_effect=AssertionError), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                cli.main(["--cases", str(self.path), "--validate-only"])

    def test_held_out_uses_normal_capture_and_replay_but_cannot_mix_partitions(self):
        root = self.path.parent / "run"
        args = ["--cases", self.write(self.data)]
        for extra in (["--only", "READ003"], ["--part", "daily"], ["--massive", "unused"]):
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                cli.main(args + extra + ["--validate-only"])
        model = LocalAgent(None)
        model.online = lambda: True
        def request(path, data):
            schema = data["response_format"]["json_schema"]["schema"]
            fields = schema.get("properties", {})
            choice = {"意图": "控制"} if "意图" in fields else {"功能": "音量", "操作": "查询", "参数": ""}
            return {"choices": [{"message": {"content": json.dumps(choice)}}]}
        model._request = request
        with patch.object(capture, "running_model", return_value=nullcontext(model)), redirect_stdout(StringIO()):
            live = cli.main(args + ["--scope", "both", "--model", model.model, "--out-dir", str(root)])
        self.assertEqual(live["split"], "held_out")
        self.assertEqual(live["new_calls"], 3)
        raw, = lines(root / "held_out" / "raw.jsonl")
        self.assertFalse((root / "daily").exists())
        for field in ("modes", "auto_modes"):
            self.assertEqual(set(raw[field]), {"pure"})
            for trial in raw[field].values():
                for call in trial[0]["inference"]:
                    messages = json.dumps(call["messages"], ensure_ascii=False)
                    self.assertNotIn(raw["case"]["id"], messages)
                    self.assertNotIn(raw["start"], messages)
                    self.assertNotIn("goal", messages)
        with patch("socket.socket", side_effect=AssertionError), redirect_stdout(StringIO()):
            review = cli.main(args + ["--replay", str(root), "--verify-device"])
        self.assertEqual(review["verified_device_turns"], 2)
        self.assertEqual(live["scopes"], review["scopes"])
