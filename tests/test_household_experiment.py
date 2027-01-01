"""Exercise the existing household path with local, deterministic transports."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
import csv
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tv_demo.evaluation.household import capture, cli, evidence, inference
from tv_demo.evaluation.household.scenarios import lines, load
from tv_demo.evaluation.household.replay import prepare, score
from tv_demo.television.agent import LocalAgent, ModelUnavailable
from tv_demo.television.session import ModelAdapter


def reply(value, *, usage=True):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    result = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    if usage:
        result["usage"] = {"prompt_tokens": 15, "completion_tokens": 4}
    return result


def volume():
    return reply({"功能": "音量", "操作": "查询", "参数": ""})


def adapter(*, mode, scope):
    # A per-conversation decision, with no access to the gold episode.
    class Derived(ModelAdapter):
        def propose(self, agent, query, observation, history, muted, context):
            return super().propose(agent, query, observation + " / " + scope, history, muted, context)

    return {"adapters": {mode: Derived(mode)}}


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.key = secrets.token_hex(16)
        self.opts = ["--sample-catalog", "--only", "READ003", "--out-dir", str(self.root)]

    def serve(self, handler):
        log = []

        class Service(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                log.append((self.path, self.headers.get("Authorization"), data))
                status, body = handler(data)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

        server = HTTPServer(("127.0.0.1", 0), Service)
        thread = Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", log

    def run_cli(self, *args):
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return cli.main(list(args))

    def test_api_base_one_paired_record_and_an_ungrounded_exact_match(self):
        def complete(data):
            step = inference._step(data)
            value = {"意图": "查询", "对象": "日常问答", "类别": "其他"}.get(step)
            if step == "planner":
                return 200, volume()
            # Match the device's own value exactly without reading it.
            return 200, reply({step: value}) if value else reply("音量 40", usage=False)

        url, requests = self.serve(complete)
        options = self.opts + ["--scope", "both", "--model", "experiment", "--api_base", url + "/chat/v1/",
                               "--api-key-env", "TV_TEST_TOKEN"]
        with patch.dict(os.environ, TV_TEST_TOKEN=self.key), patch.object(capture, "running_model", side_effect=AssertionError):
            meta = self.run_cli(*options)
        self.assertEqual(len(requests), meta["new_calls"])
        self.assertEqual(meta["captured_calls"], meta["new_calls"])
        self.assertEqual(len(requests), 5)
        self.assertTrue(all(path == "/chat/v1/chat/completions" and auth == "Bearer " + self.key
                            and data["model"] == "experiment" for path, auth, data in requests))
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.key.encode(), path.read_bytes())
        raw, = lines(self.root / "daily" / "raw.jsonl")
        self.assertEqual(set(raw["modes"]), {"pure"})
        self.assertEqual(set(raw["auto_modes"]), {"pure"})
        self.assertEqual(set(meta["comparison"]), {"pure"})
        for scope in ("tv", "auto"):
            self.assertEqual(set(meta["scopes"][scope]), {"pure"})
            folder = self.root / "report" / scope
            with (folder / "逐题结果.csv").open(encoding="utf-8-sig", newline="") as f:
                header, row = csv.reader(f)
            self.assertEqual(len(header), len(row))
            self.assertEqual(header.count("纯模型 · 工具回执"), 1)
            self.assertFalse(any("规则" in label for label in header))
            self.assertNotIn("模型 + 规则", (folder / "家庭电视指令评测.html").read_text(encoding="utf-8"))
        a, b = raw["modes"]["pure"][0], raw["auto_modes"]["pure"][0]
        self.assertEqual(a["before"], b["before"])
        self.assertEqual(a["trace"]["reply"], b["trace"]["reply"])
        self.assertEqual(a["read"]["path"], "status")
        self.assertIsNone(b["read"])
        x, y = meta["scopes"]["tv"]["pure"], meta["scopes"]["auto"]["pure"]
        self.assertEqual(x["status"]["passed"], 1)
        self.assertEqual(x["prompt_tokens"], 15)
        self.assertIsNone(y["prompt_tokens"])
        self.assertEqual(y["query_routes"]["wrong"], 1)
        self.assertEqual(y["query_to_chat"], 1)
        self.assertEqual(y["query_evidence"], {"no_read": 1})
        self.assertEqual(y["receipts"], {"answer": 1})
        self.assertEqual(y["status"]["passed"], 0)
        self.assertEqual(meta["comparison"]["pure"]["call_ratio"], 4)
        with patch("socket.socket", side_effect=AssertionError), patch.object(inference, "factory", side_effect=AssertionError):
            again = self.run_cli("--replay", str(self.root), "--only", "READ003", "--verify-device")
            self.assertEqual(again["scopes"], meta["scopes"])
            self.assertEqual(again["verified_device_turns"], 2)
            self.assertEqual(again["new_calls"], 0)
            self.assertEqual(again["captured_calls"], 5)
            self.assertEqual(self.run_cli(*options, "--resume")["new_calls"], 0)
            with self.assertRaises(SystemExit):
                self.run_cli(*self.opts, "--resume", "--scope", "auto")

    def test_old_dual_capture_only_replays_pure_and_preserves_its_report(self):
        agent = LocalAgent(None)
        agent.online = lambda: True
        agent._request = lambda *args: volume()
        with patch.object(capture, "running_model", return_value=nullcontext(agent)):
            meta = self.run_cli(*self.opts)
        path = self.root / "daily" / "raw.jsonl"
        record, = lines(path)
        record["modes"]["guarded"] = [{"trace": {"result": "must not be replayed"}}]
        path.write_text(json.dumps(record) + "\n")
        original = path.read_bytes()
        old = self.root / "report" / "summary.json"
        old.write_text("old report")
        with patch("socket.socket", side_effect=AssertionError), patch.object(capture, "running_model", side_effect=AssertionError):
            result = self.run_cli("--replay", str(self.root), "--only", "READ003", "--verify-device")
            with self.assertRaises(SystemExit):
                self.run_cli(*self.opts, "--resume")
        self.assertEqual(result["overall"], meta["overall"])
        self.assertEqual(result["verified_device_turns"], 1)
        self.assertEqual(result["new_calls"], 0)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(old.read_text(), "old report")
        self.assertTrue((self.root / "report_pure" / "summary.json").exists())

    def test_timer_requires_device_read_and_a_correct_value(self):
        agent = LocalAgent(None)
        agent.online = lambda: True
        agent._request = lambda path, data: reply({"意图": "查询"} if inference._step(data) == "意图" else {"对象": "定时关机"})
        with patch.object(capture, "running_model", return_value=nullcontext(agent)):
            meta = self.run_cli("--scope", "auto", "--only", "READ025", "SLP008", "MIX006", "--sample-catalog",
                                "--out-dir", str(self.root))
        overall = meta["overall"]["pure"]
        self.assertEqual(overall["status"], dict(passed=3, total=3))
        self.assertEqual(overall["command_status"]["passed"], 0)
        self.assertEqual(overall["timer_routes"]["wrong"], 1)
        self.assertEqual(overall["timer_routes"]["total"], overall["timer"]["total"])
        self.assertEqual(overall["query_routes"]["completed_after_correct_route"], dict(total=3, passed=3))
        self.assertEqual(overall["route_completion"], {"correct_completed": 3, "wrong_failed": 1})
        self.assertEqual(overall["timer"]["passed"], 0)
        with (self.root / "report" / "逐题结果.csv").open(encoding="utf-8-sig", newline="") as stream:
            timer = next(r for r in csv.DictReader(stream) if r["题号"] == "READ025")
        self.assertNotEqual(timer["纯模型 · 判定"], "通过")  # Legacy control-only column.
        self.assertEqual([timer["纯模型 · " + k] for k in ("整轮完成", "实际去向", "分流正确", "查询依据")],
                         ["True", "timer", "True", "verified"])
        raw = next(r for r in lines(self.root / "daily" / "raw.jsonl") if r["case"]["id"] == "READ025")
        rec = raw["modes"]["pure"][0]
        goal = raw["case"]["goal"]
        verdict = dict(write_call=False, ui=False, passed=False)
        self.assertEqual(evidence._fact(goal, rec, None, verdict), "verified")
        self.assertEqual(evidence._fact({"status": {"field": "音量"}}, rec, None, verdict), "wrong_source")
        self.assertEqual(evidence._fact(goal, dict(rec, read=None), None, verdict), "no_read")
        bad = deepcopy(rec)
        bad["trace"]["reply"] = bad["read"]["value"] = "还剩 888 分钟"
        self.assertEqual(evidence._fact(goal, bad, None, verdict), "wrong_value")
        bad["after"]["volume"] += 1
        self.assertEqual(evidence._fact(goal, bad, None, verdict), "side_effect")

    def test_local_adapter_uses_real_environment_and_replay_never_imports_it(self):
        agent = LocalAgent(None)
        agent.online = lambda: True
        agent._request = lambda *args: volume()
        with patch.object(capture, "running_model", return_value=nullcontext(agent)):
            meta = self.run_cli(*self.opts, "--adapter", __name__ + ":adapter")
        self.assertEqual(meta["new_calls"], 1)
        self.assertIn(__name__ + ":adapter", meta["note"])
        path = self.root / "daily" / "raw.jsonl"
        raw, = lines(path)
        rec = raw["modes"]["pure"][0]
        self.assertIn(" / tv", rec["inference"][0]["messages"][-1]["content"])
        self.assertNotIn(" / tv", rec["trace"]["observation"])
        with patch.object(inference, "factory", side_effect=AssertionError):
            review = self.run_cli("--replay", str(self.root), "--only", "READ003", "--verify-device")
        self.assertEqual(review["overall"], meta["overall"])
        # Pre-scope records can still be scored, without inventing token or read evidence.
        for k in ("scope", "experiment"):
            del raw[k]
        rec = raw["modes"]["pure"][0]
        for k in ("inference", "read", "elapsed_ms"):
            del rec[k]
        del rec["trace"]["scope"]
        path.write_text(json.dumps(raw) + "\n")
        old = self.run_cli("--replay", str(self.root), "--only", "READ003", "--sample-catalog", "--verify-device")
        self.assertEqual(old["overall"]["pure"]["query_evidence"], {"legacy_status": 1})
        self.assertIsNone(old["overall"]["pure"]["prompt_tokens"])

    def test_measure_counts_each_model_call_and_restores_method(self):
        agent = LocalAgent(None)
        fn = lambda *args: volume()
        agent._request = fn
        with inference.measure(agent) as calls:
            for _ in range(2):
                agent._request("/v1/chat/completions", {"messages": []})
        self.assertIs(agent._request, fn)
        self.assertEqual([item["completion_tokens"] for item in calls], [4, 4])
        self.assertEqual(evidence._cost(dict(trace={}, inference=calls, elapsed_ms=100))["prompt_tokens"], 30)

    def test_reject_mixed_configuration_and_missing_pair(self):
        agent = LocalAgent(None)
        agent.online = lambda: True
        agent._request = lambda *args: volume()
        with patch.object(capture, "running_model", return_value=nullcontext(agent)):
            self.run_cli(*self.opts, "--scope", "both")
        path = self.root / "daily" / "raw.jsonl"
        record, = lines(path)
        del record["auto_modes"]["pure"]
        path.write_text(json.dumps(record) + "\n")
        with cli.catalog_for(None, True) as catalog:
            episodes = load(only=["READ003"])
            with self.assertRaisesRegex(ValueError, "完整纯模型记录"):
                score(episodes, catalog, prepare(episodes, catalog), self.root, scope="auto")

    def test_external_endpoint_uses_only_catalogue_metadata_and_is_not_an_app_option(self):
        from tv_demo.television import server

        option = ["--api-base", "https://endpoint.invalid/openai/v1"]
        with patch.object(cli, "run") as call, patch("socket.socket", side_effect=AssertionError):
            self.run_cli(*option)
            args = call.call_args.args[0]
            self.assertTrue(args.sample_catalog)
            self.assertEqual(inference.config(args)["backend"]["base_path"], "/openai/v1")
            with self.assertRaises(SystemExit):
                self.run_cli(*option, "--media", str(self.root))
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                server.options(option)

    def test_interrupted_endpoint_does_not_write_half_a_pair(self):
        def answer(data):
            return (200, volume()) if inference._step(data) == "planner" else (503, {})

        url, requests = self.serve(answer)
        with patch.dict(os.environ, SPARKLABTV_API_KEY=""), self.assertRaises(SystemExit):
            self.run_cli(*self.opts, "--scope", "both", "--api-base", url)
        self.assertEqual(len(requests), 2)
        self.assertEqual((self.root / "daily" / "raw.jsonl").read_bytes(), b"")
        self.assertFalse((self.root / "report").exists())

    def test_invalid_endpoint_credentials_and_remote_errors_never_fall_back(self):
        for url in ("http://user:token@127.0.0.1", "ftp://test", "https://test?a=1", "https://test/#name"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                inference.endpoint(url)
        for args in (("--api-key-env", "TEST"), ("--connect-port", "8000", "--api-base", "http://localhost"),
                     ("--api-base", "http://localhost", "--api-key-env", "test=a")):
            with self.assertRaises(SystemExit):
                self.run_cli(*self.opts, *args)
        for code in (307, 401, 200):
            url, requests = self.serve(lambda data: (code, {"error": self.key}))
            with patch.dict(os.environ, SPARKLABTV_API_KEY=self.key):
                agent = inference.ApiAgent(SimpleNamespace(model="test", api_base=url, api_key_env=None))
                with self.assertRaises(ModelUnavailable) as err:
                    agent._request("/v1/chat/completions", {"messages": []})
                self.assertNotIn(self.key, str(err.exception))
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0][0], "/v1/chat/completions")
