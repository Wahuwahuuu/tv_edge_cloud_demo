"""Rebuild untagged x64 ZIPs from public inputs. No checkout data or uploads."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from scripts import build_live_tools, package_tv as package, release_tv as release

SPEC = package.ROOT / "configs/releases/v0.2.0.json"


def verified_asset(folder, version, target, checksums):
    path = folder / f"SparkLabTV-{version}-{target}.zip"
    digest = release.sha256(path)
    if digest != checksums[target]:
        raise ValueError(f"SHA-256 mismatch for {path.name}: {digest}")
    print("SHA-256 OK", path.name, digest, flush=True)
    return path


def copy_member(archive, name, dest):
    # Only copy specified input files. All app code, launchers, docs and the
    # build recipe must come from this checkout, never from the old package.
    dest.parent.mkdir(exist_ok=True, parents=True)
    with archive.open(name) as src, dest.open("xb") as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)


def stage_inputs(home, target, platform_zip, extra_zip):
    tools = home / "release-tools"
    prefix = "SparkLabTV/" + package.DATA + "/"
    with ZipFile(platform_zip) as app, ZipFile(extra_zip) as extra:
        for path, rel in package.media_files(home, release.STARTER):
            copy_member(app, prefix + rel.as_posix(), path)
        for path, rel in package.media_files(home, release.EXTRA):
            copy_member(extra, f"{release.EXTRA_DIR}/{rel.name}", path)
        weights = f"models/{release.MODEL}.gguf"
        copy_member(app, prefix + weights, home / weights)
        binary = "ffmpeg.exe" if target == "windows-x64" else "ffmpeg"
        for path, rel in package.runtime_files(home, target, include_app=False):
            if rel.name not in {binary, "SOURCES.txt", "LICENSE-FFmpeg.txt", "vc_redist.x64.exe"}:
                copy_member(app, prefix + rel.as_posix(), path)
        for name in (binary, *build_live_tools.LICENSES):
            copy_member(app, f"{prefix}bin/{target}/{name}", tools / "runtime" / target / name)
        for name in build_live_tools.SOURCES:
            copy_member(app, "SparkLabTV/docs/sources/" + name, tools / "source" / name)


def rebuild(inputs, output, target):
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    previous, version = spec["resources"], spec["version"]
    sources = [verified_asset(inputs, previous, name, spec["resource_sha256"])
               for name in (target, "media-extra")]
    with TemporaryDirectory(prefix="tv-inputs-") as temp:
        home = Path(temp).resolve()
        stage_inputs(home, target, *sources)
        dest = release.build(home, output, version, [target])
    for name in (target, "media-extra"):
        verified_asset(dest, version, name, spec["candidate_sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("windows-x64", "linux-x64"))
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    rebuild(args.inputs, args.output, args.target)
