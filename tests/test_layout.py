"""检查源码版的三个入口和独立工作目录下的评测路径。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tv_demo import PROJECT_ROOT
from tv_demo.__main__ import COMMANDS
from tv_demo.evaluation.household.scenarios import DATA
from tv_demo.evaluation.tv_commands import CASES


class LayoutTests(unittest.TestCase):
    def invoke(self, *args, cwd=PROJECT_ROOT, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "tv_demo", *args], cwd=cwd,
            env=dict(os.environ, PYTHONPATH=str(PROJECT_ROOT), PYTHONUTF8="1"),
            capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout

    def test_commands_and_argument_forwarding(self):
        self.assertEqual(set(COMMANDS), {"tv", "commands", "household"})
        for name in COMMANDS:
            with self.subTest(command=name):
                self.assertIn("--strategy", self.invoke(name, "--help"))
        self.invoke("missing", expected=2)
        self.invoke("household", "--strategy", "invalid", expected=2)

    def test_defaults_are_anchored_to_the_checkout(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(CASES, root / "cases/tv_commands_dev.json")
        self.assertEqual(DATA, root / "cases/tv_household")

    def test_relative_output_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            self.invoke("household", "--sample-catalog", "--device-only", "--only",
                        "READ003", "--out-dir", "local", cwd=directory)
            path = Path(directory) / "local/report/summary.json"
            meta = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((meta["strategy"], meta["new_calls"]), ("device", 0))
            self.assertTrue(meta["sample_catalog"])


if __name__ == "__main__":
    unittest.main()
