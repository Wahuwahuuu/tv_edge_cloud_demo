"""Stage official x64 CPU binaries for an offline SparkLabTV folder. Never install system software."""
from __future__ import annotations

import argparse
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tv_demo.television import desktop

LLAMA = "https://github.com/ggml-org/llama.cpp/releases/download/b13304/"
FFMPEG = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest/"
PYTHON = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
VC_REDIST = "https://aka.ms/vc14/vc_redist.x64.exe"
ASSETS = {
    "windows-x64": (LLAMA + "llama-b13304-bin-win-cpu-x64.zip",
                    FFMPEG + "ffmpeg-n8.1-latest-win64-gpl-8.1.zip"),
    "linux-x64": (LLAMA + "llama-b13304-bin-ubuntu-x64.tar.gz",
                  FFMPEG + "ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz"),
}


def obtain(cache, url, fetch, name=None):
    path = cache / (name or url.rsplit("/", 1)[1])
    if path.is_file():
        return path
    if not fetch:
        raise SystemExit(f"缺少 {path.name}，请将发行包放进 {cache} 或显式传 --fetch")
    cache.mkdir(parents=True, exist_ok=True)
    print("下载", path.name, flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "SparkLabTV/1.0"})
    with urllib.request.urlopen(request, timeout=90) as src, tempfile.NamedTemporaryFile(
            dir=cache, delete=False) as tmp:
        shutil.copyfileobj(src, tmp, length=1024 * 1024)
    Path(tmp.name).replace(path)
    return path


def member(name, program):
    """Select runtime components only. Never unpack archive paths or create symlinks."""
    base = PurePosixPath(name).name
    if not base or "\\" in base or ":" in base:
        return None
    if program == "ffmpeg":
        if base in ("ffmpeg", "ffmpeg.exe"):
            return base
        return "LICENSE-FFmpeg.txt" if base == "LICENSE.txt" else None
    if base in ("llama-server", "llama-server.exe", "LICENSE", "LICENSE-LLVM-OpenMP"):
        return base
    if base.endswith(".dll") and (base.startswith("ggml") or base in (
            "llama.dll", "llama-common.dll", "llama-server-impl.dll", "mtmd.dll", "libomp.dll")):
        return base
    if base.startswith(("libllama.", "libllama-common.", "libllama-server-impl.",
                        "libggml", "libmtmd.")) and ".so" in base:
        return base
    return None


def stage(archive, out, program):
    def save(fileobj, name):
        with fileobj, (out / name).open("wb") as dest:
            shutil.copyfileobj(fileobj, dest, length=1024 * 1024)
        if name in ("llama-server", "ffmpeg"):
            (out / name).chmod(0o755)

    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as source:
            for item in source.infolist():
                name = member(item.filename, program)
                if name and not item.is_dir():
                    save(source.open(item), name)
    else:
        # Streaming the xz archive avoids reading ffprobe and ffplay a second time.
        mode = "r|xz" if archive.suffix == ".xz" else "r:gz"
        with tarfile.open(archive, mode) as source:
            for item in source:
                name = member(item.name, program)
                if name and (item.isfile() or (item.issym() and program == "llama")):
                    save(source.extractfile(item), name)


def prepare(home, cache, target, fetch):
    directory = home / "bin" / target
    if directory.exists():
        raise SystemExit(f"{directory} 已存在，保留原有文件。可以指定另一个 --home。")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent) as work:
        output = Path(work) / target
        output.mkdir()
        for program, url in zip(("llama", "ffmpeg"), ASSETS[target]):
            stage(obtain(cache, url, fetch), output, program)
        if not (output / "LICENSE").exists():
            license_path = obtain(cache, "https://raw.githubusercontent.com/ggml-org/llama.cpp/b13304/LICENSE",
                                  fetch, "LICENSE-llama-b13304")
            shutil.copyfile(license_path, output / "LICENSE")
        (output / "SOURCES.txt").write_text("\n".join(ASSETS[target]) + "\n", encoding="utf-8")
        ext = ".exe" if target == "windows-x64" else ""
        for name in ("llama-server" + ext, "ffmpeg" + ext, "LICENSE", "LICENSE-FFmpeg.txt"):
            if not (output / name).is_file():
                raise RuntimeError(f"发行包中缺少 {name}")
        output.rename(directory)
    print("运行文件已放入", directory)


def windows_extras(home, cache, fetch, *, python=False, redist=False):
    folder = home / "bin" / "windows-x64"
    if python:
        target = folder / "python"
        if target.exists():
            raise FileExistsError(target)
        archive = obtain(cache, PYTHON, fetch)
        with zipfile.ZipFile(archive) as src:
            target.mkdir(parents=True)
            for item in src.namelist():
                if PurePosixPath(item).name == item and "\\" not in item and ":" not in item:
                    (target / item).write_bytes(src.read(item))
        # The embedded interpreter reads exactly this path. It never imports
        # packages or user scripts from the target computer.
        (target / "python314._pth").write_bytes(b"python314.zip\r\n.\r\n../../../../..\r\n")
    if redist:
        target = folder / "optional" / "vc_redist.x64.exe"
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(obtain(cache, VC_REDIST, fetch), target)


def check(home):
    for name, flag in (("llama-server", "--version"), ("ffmpeg", "-version")):
        path = desktop.executable(name, home)
        if not path or path.parent != (home / "bin" / desktop.target()).resolve():
            raise RuntimeError("未找到该平台的便携运行文件 " + name)
        ok, info = desktop.probe_program(path, flag)
        print(info)
        if not ok:
            raise RuntimeError(f"无法运行 {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", nargs="+", choices=tuple(ASSETS))
    parser.add_argument("--home", type=Path, default=desktop.data_home())
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--fetch", action="store_true", help="获取本机缺少的指定发行包")
    parser.add_argument("--check", action="store_true", help="运行本机架构的 --version 检查")
    parser.add_argument("--embed-python", action="store_true", help="为 Windows 便携版加入免安装 Python")
    parser.add_argument("--vc-installer", action="store_true", help="仅复制 Windows VC++ 安装包，不运行它")
    args = parser.parse_args()
    targets = args.target or [desktop.target()]
    cache = args.cache or args.home / "runtime-downloads"
    if args.check and not args.fetch and not args.target:
        check(args.home)
        return
    for target in targets:
        if target not in ASSETS:
            parser.error("请指定 windows-x64 或 linux-x64")
        prepare(args.home, cache, target, args.fetch)
    if "windows-x64" in targets:
        windows_extras(args.home, cache, args.fetch, python=args.embed_python, redist=args.vc_installer)
    if args.check:
        check(args.home)


if __name__ == "__main__":
    main()
