"""Launch an extracted TV ZIP in a disposable directory, isolated from user settings."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
import zipfile

from scripts import release_tv
from tv_demo import PROJECT_ROOT
from tv_demo.television import desktop, server
from tv_demo.television.catalog import Catalog, LINEUP, PROGRAMMES
from tv_demo.television.device import Television
from tv_demo.television.session import Session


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


def check_model(home):
    """Run a real, local command using only the extracted engine and weights."""
    args = SimpleNamespace(home=home, model=release_tv.MODEL, connect_port=None, gpu_layers=0,
                           engine=home / "bin" / desktop.target() /
                           ("llama-server.exe" if os.name == "nt" else "llama-server"),
                           weights=home / "models" / (release_tv.MODEL + ".gguf"))
    with server.running_model(args) as agent:
        deadline = time.monotonic() + 90
        while not agent.online():
            if time.monotonic() > deadline or not agent.loading:
                raise RuntimeError("The packaged model did not start")
            time.sleep(0.3)
        session = Session(Television(Catalog(home / "media")), agent)
        result = session.converse({"text": "把音量调到18", "mode": "pure"})
        if not result["ok"] or result["state"]["volume"] != 18 or result["trace"]["mode"] != "pure":
            raise RuntimeError("Unexpected model result for the volume command")
        print("Offline model command OK, volume = 18", flush=True)


def check_release(directory, unpack, with_model=False):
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
    if with_model:
        check_model(home)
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
    args = p.parse_args()
    if args.test_model and not args.release:
        p.error("--test-model requires --release")
    base = PROJECT_ROOT / "outputs/television"
    with tempfile.TemporaryDirectory(prefix="spark-tv-") as tmp:
        unpack = Path(tmp).resolve() / "客厅 电视"
        if args.release:
            check_release(args.release.resolve(), unpack, args.test_model)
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
