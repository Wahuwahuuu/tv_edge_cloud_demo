"""Launch an extracted TV ZIP in a disposable directory, isolated from user settings."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import zipfile

from scripts import release_tv
from tv_demo import PROJECT_ROOT
from tv_demo.television import desktop
from tv_demo.television.catalog import Catalog, LINEUP, PROGRAMMES


def unpack_archive(archive, dest):
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            path = Path(z.extract(entry, dest))
            # Python's extract() does not restore the Unix executable bits.
            if os.name != "nt" and entry.external_attr >> 16 & 0o111:
                path.chmod(0o755)


def doctor(root, runtime=False):
    env = {k: v for k, v in os.environ.items() if k not in ("SPARKLABTV_HOME", "PYTHONPATH", "FFMPEG")}
    command = {
        "macos": ["zsh", "macOS.command"],
        "linux": ["sh", "Linux.sh"],
        "windows": ["cmd.exe", "/d", "/c", "call", "Windows.cmd"],
    }[desktop.system_name()]
    result = subprocess.run([*command, "--doctor"], cwd=root, env=env,
                            capture_output=True, timeout=45, encoding="utf-8", errors="replace")
    print(result.stdout, flush=True)
    if result.returncode or desktop.target() not in result.stdout or root.parent.name not in result.stdout:
        raise RuntimeError("Failed to launch from ZIP. " + result.stderr)
    if runtime:
        directory = root / "outputs/television/bin" / desktop.target()
        for value in ("ffmpeg version", "version:", str(directory / "llama-server"), str(directory / "ffmpeg")):
            if value not in result.stdout:
                raise RuntimeError("Runtime not ready: " + value)
        if os.name == "nt" and "Python 3.14.11" not in result.stdout:
            raise RuntimeError("Embedded Python not selected")


def verify_catalogue(media, expected):
    catalog = Catalog(media)
    if set(catalog.items) != expected or any(not p.cover or not p.seconds for p in catalog.items.values()):
        raise RuntimeError("Missing programmes, cover art or timing data")
    expected_lineup = {k: tuple(i for i in ids if i in expected) for k, ids in LINEUP.items()}
    if {k: ch.lineup for k, ch in catalog.channels.items()} != expected_lineup:
        raise RuntimeError("Incomplete channel lineup")
    print(len(catalog.items), "programmes,", len(catalog.channels), "channels", flush=True)


def run_packaged(root, version, with_model, browser, stream):
    executable = (root / "outputs/television/bin/windows-x64/python/python.exe"
                  if os.name == "nt" else Path(sys.executable))
    check = Path(__file__).resolve().with_name("packaged_checks.py")
    argv = [str(executable), "-I", "-S", "-B", "-X", "utf8", str(check)]
    if with_model:
        argv.append("--model")
    if version.startswith("v0.1."):
        argv.append("--legacy")
    if browser:
        argv.append("--browser")
    if stream:
        argv.extend(["--stream", str(stream.resolve(strict=True))])
    env = {k: v for k, v in os.environ.items() if k not in ("SPARKLABTV_HOME", "PYTHONPATH", "FFMPEG")}
    subprocess.run(argv, cwd=root, env=env, check=True, timeout=330)


def check_release(directory, unpack, with_model=False, browser=False, stream=None):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    for target in (desktop.target(), "media-extra"):
        name = f"SparkLabTV-{directory.name}-{target}.zip"
        path = directory / name
        entry = next((a for a in manifest["assets"] if a["file"] == name), None)
        if not entry or release_tv.sha256(path) != entry["sha256"]:
            raise ValueError(f"Missing or mismatched release asset {name}")
        unpack_archive(path, unpack)
    root = unpack / "SparkLabTV"
    home = root / "outputs/television"
    if release_tv.sha256(home / "models" / (release_tv.MODEL + ".gguf")) != release_tv.MODEL_SHA256:
        raise ValueError("Mismatched model")
    if desktop.system_name() == "macos":
        subprocess.run(["codesign", "--verify", "--deep", "--strict", home / "SparkLabTV.app"], check=True)
    doctor(root, runtime=True)
    verify_catalogue(home / "media", release_tv.STARTER)
    if with_model or browser or stream:
        run_packaged(root, directory.name, with_model, browser, stream)
    for file in (unpack / release_tv.EXTRA_DIR).iterdir():
        if file.name == "节目来源.md":
            continue
        with file.open("rb") as src, (home / "media" / file.name).open("xb") as dest:
            shutil.copyfileobj(src, dest)
    verify_catalogue(home / "media", set(PROGRAMMES))


def main():
    p = argparse.ArgumentParser()
    inputs = p.add_mutually_exclusive_group()
    inputs.add_argument("--with-runtime", action="store_true", help="Use the runner's staged binaries")
    inputs.add_argument("--release", type=Path, help="Test this host's ZIP and optional media from a local build")
    p.add_argument("--test-model", action="store_true", help="Also run a real offline command with --release")
    p.add_argument("--test-browser", action="store_true", help="Run browser checks on the extracted app")
    p.add_argument("--test-stream", type=Path, help="Full FFmpeg to create and decode a local test signal")
    args = p.parse_args()
    if (args.test_model or args.test_browser or args.test_stream) and not args.release:
        p.error("Packaged model, browser and stream checks require --release")
    base = PROJECT_ROOT / "outputs/television"
    with tempfile.TemporaryDirectory(prefix="spark-tv-") as tmp:
        unpack = Path(tmp).resolve() / "客厅 电视"
        if args.release:
            check_release(args.release.resolve(), unpack, args.test_model, args.test_browser, args.test_stream)
            return
        unpack_archive(base / "packages/SparkLabTV-App.zip", unpack)
        root = unpack / "SparkLabTV"
        if args.with_runtime:
            # Copy only the public runtime the runner prepared, never its media or model directory.
            runtime = Path("bin") / desktop.target()
            shutil.copytree(base / runtime, root / "outputs/television" / runtime)
        doctor(root, args.with_runtime)


if __name__ == "__main__":
    main()
