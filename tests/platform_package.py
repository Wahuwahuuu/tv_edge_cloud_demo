"""Run the ZIP's actual entry point outside the checkout, without user media or weights."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

from tv_demo import PROJECT_ROOT
from tv_demo.television import desktop


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--with-runtime", action="store_true", help="Use the runner's staged binaries")
    args = p.parse_args()
    base = PROJECT_ROOT / "outputs/television"
    with tempfile.TemporaryDirectory(prefix="spark-tv-") as tmp:
        unpack = Path(tmp) / "客厅 电视"
        with zipfile.ZipFile(base / "packages/SparkLabTV-App.zip") as app:
            app.extractall(unpack)
        root = unpack / "SparkLabTV"
        runtime = Path("bin") / desktop.target()
        if args.with_runtime:
            # Copy only the public runtime the runner prepared, never its media or model directory.
            shutil.copytree(base / runtime, root / "outputs/television" / runtime)
        env = {k: v for k, v in os.environ.items() if k not in ("SPARKLABTV_HOME", "PYTHONPATH")}
        command = {
            "macos": ["zsh", "macOS.command"],
            "linux": ["sh", "Linux.sh"],
            "windows": ["cmd.exe", "/d", "/c", "call", "Windows.cmd"],
        }[desktop.system_name()]
        result = subprocess.run([*command, "--doctor"], cwd=root, env=env,
                                capture_output=True, timeout=45, encoding="utf-8", errors="replace")
        print(result.stdout, flush=True)
        if result.returncode or desktop.target() not in result.stdout or unpack.name not in result.stdout:
            raise RuntimeError("Failed to launch from ZIP. " + result.stderr)
        if args.with_runtime:
            for value in ("ffmpeg version", "version:", "llama-server"):
                if value not in result.stdout:
                    raise RuntimeError("Runtime not ready: " + value)
            if os.name == "nt" and "Python 3.14.11" not in result.stdout:
                raise RuntimeError("Embedded Python not selected")


if __name__ == "__main__":
    main()
