"""检查包入口、默认路径与旧脚本兼容性，不依赖任何历史运行产物。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tv_demo import PROJECT_ROOT
from tv_demo.evaluation import eval_runner, make_report, semantic_contract, semantic_eval


class LayoutTests(unittest.TestCase):
    def invoke(self, *args, cwd=PROJECT_ROOT, expected=0):
        env = dict(os.environ, PYTHONPATH=str(PROJECT_ROOT))
        result = subprocess.run(
            [sys.executable, "-B", *args], cwd=cwd, env=env,
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout

    def test_commands_and_argument_forwarding(self):
        for command in ("tv", "web", "demo", "semantic", "eval", "report", "smoke"):
            with self.subTest(command=command):
                help_text = self.invoke("-m", "tv_demo", command, "--help")
                self.assertIn("tv_demo " + command, help_text)
        self.invoke("-m", "tv_demo", "missing", expected=2)
        self.invoke("-m", "tv_demo", "semantic", "--backend", "invalid", expected=2)

    def test_defaults_are_anchored_to_the_checkout(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(semantic_contract.DEV_CASES, root / "cases/tv_dev_semantic_boundary.json")
        self.assertEqual(eval_runner.DEFAULT_CASES_PATH, root / "cases/tv_cases_32.json")
        self.assertEqual(eval_runner.DEFAULT_OUTPUTS_DIR, root / "outputs/runs")
        self.assertEqual(semantic_eval.RUNS, root / "outputs/semantic_runs")
        self.assertEqual(make_report.RUNS_DIR, eval_runner.DEFAULT_OUTPUTS_DIR)
        self.assertEqual(make_report.LATEST_DIR, root / "outputs/latest_report")

    def test_relative_output_and_replay_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            self.invoke("-m", "tv_demo", "semantic", "--backend", "mock",
                        "--out-dir", "first", cwd=directory)
            self.invoke("-m", "tv_demo", "semantic", "--replay", "first/raw_plans.jsonl",
                        "--out-dir", "second", cwd=directory)
            first, second = (Path(directory) / name for name in ("first", "second"))
            self.assertEqual((first / "raw_plans.jsonl").read_bytes(),
                             (second / "raw_plans.jsonl").read_bytes())
            meta = json.loads((second / "run_meta.json").read_text(encoding="utf-8"))
            self.assertTrue(meta["replay_only"])
            self.assertEqual((meta["planner_calls"], meta["gated_calls"], meta["live_calls"]), (0, 0, 0))
            self.assertTrue((second / "summary_table.md").is_file())

    def test_legacy_directory_is_optional_and_does_not_replace_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            script = root / "scripts/prepare_legacy.py"
            script.parent.mkdir()
            script.write_bytes((PROJECT_ROOT / "scripts/prepare_legacy.py").read_bytes())
            self.invoke(str(script), cwd=root)
            self.invoke(str(script), cwd=root)
            legacy = root / "outputs/legacy_cli"
            self.assertFalse(list(root.glob("*.py")))
            self.invoke("-c", "import agent_runtime, semantic_eval; "
                        "assert agent_runtime is semantic_eval.ar", cwd=legacy)
            self.invoke("web_app.py", "--help", cwd=legacy)
            sentinel = legacy / "demo.py"
            sentinel.write_bytes(b"custom")
            self.invoke(str(script), cwd=root, expected=1)
            self.assertEqual(sentinel.read_bytes(), b"custom")


if __name__ == "__main__":
    unittest.main()
