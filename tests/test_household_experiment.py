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
from tv_demo.television.agent import ModelClient
from tv_demo.television.policies import Decision, RawPolicy
from tv_demo.television.tools import Command


def reply(value, *, usage=True):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    result = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    if usage:
        result["usage"] = {"prompt_tokens": 15, "completion_tokens": 4}
    return result


def volume():
    return reply({"name": "status", "args": {"field": "音量"}})


def adapter():
    class Read:
        name, protocol = "test_read", "read-v1"

        def decide(self, request):
            raw = request.agent.complete([{"role": "user", "content": request.query + " / read"}])
            plan = json.loads(raw)
            return Decision(Command(**plan), details={"plan": plan})

    return Read()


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

    def test_api_base_app_answer_matching_by_chance_is_not_a_read(self):
        answers = iter([{"类别": "其他"}, {"意图": "查询"}, {"对象": "日常问答"}, {"类别": "其他"}, "音量 40"])

        def complete(data):
            value = next(answers)
            return 200, reply(value, usage=not isinstance(value, str))

        url, requests = self.serve(complete)
        options = self.opts + ["--strategy", "app", "--model", "experiment", "--api-base", url + "/chat/v1/",
                               "--api-key-env", "TV_TEST_TOKEN"]
        with patch.dict(os.environ, TV_TEST_TOKEN=self.key), patch.object(capture, "running_model", side_effect=AssertionError):
            meta = self.run_cli(*options)
        self.assertEqual((len(requests), meta["new_calls"], meta["captured_calls"]), (5, 5, 5))
        self.assertTrue(all(path == "/chat/v1/chat/completions" and auth == "Bearer " + self.key
                            and data["model"] == "experiment" for path, auth, data in requests))
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.key.encode(), path.read_bytes())
        record, = lines(self.root / "daily" / "raw.jsonl")
        self.assertEqual((record["strategy"], record["protocol"], record["model_calls"]), ("app", "app-v1", 5))
        turn, = record["turns"]
        self.assertEqual([item["messages"] for item in turn["trace"]["inference"]],
                         [data["messages"] for _, _, data in requests])
        self.assertIsNone(turn["read"])
        folder = self.root / "report"
        with (folder / "逐题结果.csv").open(encoding="utf-8-sig", newline="") as f:
            header, row = csv.reader(f)
        self.assertEqual(len(header), len(row))
        self.assertEqual(header.count("工具回执"), 1)
        self.assertFalse(any("规则" in label for label in header))
        result = meta["overall"]
        self.assertIsNone(result["prompt_tokens"])
        self.assertEqual(result["query_routes"]["wrong"], 1)
        self.assertEqual(result["query_to_chat"], 1)
        self.assertEqual(result["query_evidence"], {"no_read": 1})
        self.assertEqual(result["receipts"], {"answer": 1})
        self.assertEqual(result["status"]["passed"], 0)
        with patch("socket.socket", side_effect=AssertionError):
            again = self.run_cli("--replay", str(self.root), "--only", "READ003", "--verify-device")
            self.assertEqual(again["overall"], result)
            self.assertEqual((again["verified_device_turns"], again["new_calls"], again["captured_calls"]), (1, 0, 5))
            self.assertEqual(self.run_cli(*options, "--resume")["new_calls"], 0)
            with self.assertRaises(SystemExit):
                self.run_cli(*self.opts, "--resume", "--strategy", "raw")

    def test_timer_requires_device_read_and_a_correct_value(self):
        agent = LocalAgent(None)
        agent.online = lambda: True
        def send(path, data):
            field, = data["response_format"]["json_schema"]["schema"]["properties"]
            return reply({field: {"类别": "其他", "意图": "查询", "对象": "定时关机"}[field]})
        agent._request = send
        with patch.object(capture, "running_model", return_value=nullcontext(agent)):
            meta = self.run_cli("--strategy", "app", "--only", "READ025", "SLP008", "MIX006", "--sample-catalog",
                                "--out-dir", str(self.root))
        overall = meta["overall"]
        self.assertEqual(overall["status"], dict(passed=3, total=3))
        self.assertEqual(overall["command_status"]["passed"], 0)
        self.assertEqual(overall["timer_routes"]["wrong"], 1)
        self.assertEqual(overall["timer_routes"]["total"], overall["timer"]["total"])
        self.assertEqual(overall["query_routes"]["completed_after_correct_route"], dict(total=3, passed=3))
        self.assertEqual(overall["route_completion"], {"correct_completed": 3, "wrong_failed": 1})
        self.assertEqual(overall["timer"]["passed"], 0)
        with (self.root / "report" / "逐题结果.csv").open(encoding="utf-8-sig", newline="") as stream:
            timer = next(r for r in csv.DictReader(stream) if r["题号"] == "READ025")
        self.assertNotEqual(timer["判定"], "通过")  # Legacy control-only column.
        self.assertEqual([timer[k] for k in ("整轮完成", "实际去向", "分流正确", "查询依据")],
                         ["True", "timer", "True", "verified"])
        raw = next(r for r in lines(self.root / "daily" / "raw.jsonl") if r["case"]["id"] == "READ025")
        rec = raw["turns"][0]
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
        self.assertEqual(meta["strategy"], "test_read")
        self.assertEqual(meta["protocol"], "read-v1")
        raw, = lines(self.root / "daily" / "raw.jsonl")
        rec = raw["turns"][0]
        self.assertEqual(rec["read"]["path"], "status")
        self.assertIn(" / read", rec["trace"]["inference"][0]["messages"][-1]["content"])
        with patch.object(capture, "factory", side_effect=AssertionError), patch("socket.socket", side_effect=AssertionError):
            review = self.run_cli("--replay", str(self.root), "--only", "READ003", "--verify-device")
        self.assertEqual(review["new_calls"], 0)
        self.assertEqual(review["overall"], meta["overall"])

    def test_transport_counts_only_requests_in_this_turn(self):
        agent = LocalAgent(None)
        agent._request = lambda *args: volume()
        turn = ModelClient(agent)
        for _ in range(2):
            turn.complete([{"role": "user", "content": "音量"}])
        self.assertEqual([item["completion_tokens"] for item in turn.calls], [4, 4])
        self.assertEqual(evidence._cost(dict(trace=dict(inference=turn.calls), elapsed_ms=100))["prompt_tokens"], 30)
        self.assertEqual(ModelClient(agent).calls, [])

    def test_default_raw_read_and_inconsistent_record(self):
        agent = LocalAgent(None)
        agent.online = lambda: True
        agent._request = lambda *args: volume()
        with patch.object(capture, "running_model", return_value=nullcontext(agent)):
            meta = self.run_cli(*self.opts)
        self.assertEqual((meta["strategy"], meta["new_calls"]), ("raw", 1))
        self.assertEqual(meta["overall"]["status"]["passed"], 1)
        self.assertEqual(meta["overall"]["prompt_tokens"], 15)
        path = self.root / "daily" / "raw.jsonl"
        record, = lines(path)
        record["model_calls"] += 1
        path.write_text(json.dumps(record) + "\n")
        with cli.catalog_for(None, True) as catalog:
            episodes = load(only=["READ003"])
            with self.assertRaisesRegex(ValueError, "推理次数"):
                score(episodes, catalog, prepare(episodes, catalog), self.root)

    def test_external_endpoint_uses_only_catalogue_metadata_and_is_not_an_app_option(self):
        from tv_demo.television import server

        option = ["--api-base", "https://endpoint.invalid/openai/v1"]
        with patch.object(cli, "run") as call, patch("socket.socket", side_effect=AssertionError):
            self.run_cli(*option)
            args = call.call_args.args[0]
            self.assertTrue(args.sample_catalog)
            self.assertEqual(inference.config(args, RawPolicy())["backend"]["base_path"], "/openai/v1")
            with self.assertRaises(SystemExit):
                self.run_cli(*option, "--media", str(self.root))
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                server.options(option)

    def test_interrupted_endpoint_does_not_write_a_partial_turn(self):
        def answer(data):
            return (200, reply({"类别": "其他"})) if len(requests) == 1 else (503, {})

        url, requests = self.serve(answer)
        with patch.dict(os.environ, SPARKLABTV_API_KEY=""), self.assertRaises(SystemExit):
            self.run_cli(*self.opts, "--strategy", "app", "--api-base", url)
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
