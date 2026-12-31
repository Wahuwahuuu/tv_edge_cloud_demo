"""Create a private portable TV distribution from an explicit set of runtime files."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tv_demo.television.catalog import PROGRAMMES
from tv_demo.television.server import HOME, MODEL
from scripts.prepare_tv_runtime import member


def software():
    """The distributed program has no access to repo history or evaluation runs."""
    yield ROOT / "tv_demo/__init__.py"
    yield ROOT / "tv_demo/__main__.py"
    for subdir in ("television", "runtime", "simulator", "context"):
        yield from sorted((ROOT / "tv_demo" / subdir).glob("*.py"))
    for subdir, exts in (("web", {".html", ".css", ".js", ".svg"}), ("macos", {".swift"})):
        for path in sorted((ROOT / "tv_demo/television" / subdir).iterdir()):
            if path.suffix in exts and not path.name.startswith("."):
                yield path
    for name in ("start-tv.cmd", "start-tv.sh", "启动电视.command", "prepare_tv_runtime.py",
                 "prepare_tv_media.py", "build_tv_app.py"):
        yield ROOT / "scripts" / name
    for name in ("跨平台运行.md", "电视使用与开发.md", "电视直播.md", "节目来源.md"):
        yield ROOT / "docs" / name


def resources(home):
    """Only the original demo programmes and their covers. No user imports or runtime preferences."""
    for key in sorted(PROGRAMMES):
        for suffix in (".mp4", ".jpg", ".json"):
            path = home / "media" / (key + suffix)
            yield path, path.relative_to(home)
    yield home / "models" / (MODEL + ".gguf"), Path("models") / (MODEL + ".gguf")
    for target in ("windows-x64", "linux-x64", "macos-arm64"):
        path = home / "bin" / target
        engine = path if target != "macos-arm64" else home / "bin/llama"
        suffix = ".exe" if target == "windows-x64" else ""
        for binary in (engine / ("llama-server" + suffix), path / ("ffmpeg" + suffix)):
            if not binary.is_file():
                raise FileNotFoundError(binary)
        for item in sorted(engine.iterdir()):
            base = item.name
            if not (member(base, "llama") or (target == "macos-arm64" and base.endswith(".dylib"))):
                continue
            if item.resolve().parent != engine.resolve():
                raise ValueError(f"运行文件必须在引擎目录中 {base}")
            # Flatten shared-library symlinks. ZIP extraction on Windows cannot rely on them.
            yield item.resolve(), Path("bin") / target / base
        for base in ("ffmpeg" + suffix, "LICENSE-FFmpeg.txt", "SOURCES.txt"):
            yield path / base, Path("bin") / target / base

    windows = home / "bin/windows-x64"
    for required in ("python/python.exe", "python/python314._pth", "python/python314.zip",
                     "optional/vc_redist.x64.exe"):
        if not (windows / required).is_file():
            raise FileNotFoundError(windows / required)
    for item in sorted((windows / "python").iterdir()):
        if item.suffix.lower() in (".pyd", ".dll", ".exe", ".zip", "._pth", ".cat") or item.name == "LICENSE.txt":
            yield item, item.relative_to(home)
    redist = windows / "optional/vc_redist.x64.exe"
    yield redist, redist.relative_to(home)
    for rel in ("Info.plist", "Resources/Television.icns", "_CodeSignature/CodeResources", "MacOS/SparkLabTV"):
        app = home / "SparkLabTV.app/Contents" / rel
        yield app, app.relative_to(home)


def pack(target, home, full):
    source = [(path, path.relative_to(ROOT)) for path in software()]
    if full:
        source += [(path, Path("outputs/television") / name) for path, name in resources(home)]
    for path, _ in source:
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    prefix = "SparkLabTV/"
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        def text(name, data, executable=False):
            info = zipfile.ZipInfo(prefix + name)
            info.create_system = 3
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            archive.writestr(info, data.encode("utf-8"))
        text("Windows.cmd", '@"%~dp0scripts\\start-tv.cmd" %*\r\n')
        text("Linux.sh", '#!/bin/sh\ncd "$(dirname "$0")" || exit 1\nexec /bin/sh scripts/start-tv.sh "$@"\n', True)
        text("macOS.command", '#!/bin/zsh\ncd "$(dirname "$0")" || exit 1\nexec /bin/zsh scripts/启动电视.command "$@"\n', True)
        description = ("此为自用迁移包，包含演示节目、模型和运行文件，请勿上传或直接发布。"
                       if full else "此为程序包，片库、模型和各平台运行文件需另行准备。")
        text("先读我.txt", "\ufeffSparkLabTV\r\n\r\n" + description + "\r\n"
             "请先完整解压到可写目录。不要直接在压缩包里启动。\r\n"
             "Windows x64　双击 Windows.cmd\r\n"
             "Linux x64　在此目录执行 sh Linux.sh\r\n"
             "Mac　双击 macOS.command，或用终端执行 zsh macOS.command\r\n\r\n"
             "按 / 输入指令，方向键和回车选节目，Esc 返回。首次使用与问题排查见 docs/跨平台运行.md。\r\n")
        for path, rel in source:
            name = prefix + rel.as_posix()
            if path.suffix == ".cmd":
                text(rel.as_posix(), path.read_text(encoding="utf-8").replace("\n", "\r\n"))
                continue
            info = zipfile.ZipInfo.from_file(path, name)
            info.create_system = 3
            executable = path.suffix in (".sh", ".command") or path.name in ("llama-server", "ffmpeg", "SparkLabTV")
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            info.compress_type = (zipfile.ZIP_STORED if path.suffix in (".mp4", ".jpg", ".gguf", ".zip")
                                  else zipfile.ZIP_DEFLATED)
            with path.open("rb") as src, archive.open(info, "w") as dest:
                shutil.copyfileobj(src, dest, length=1024 * 1024)
    print(target, f"{target.stat().st_size / 1024**2:.1f} MiB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="打包本机已备齐的三平台运行文件、演示片库和模型")
    parser.add_argument("--home", type=Path, default=HOME)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    name = "SparkLabTV-Portable.zip" if args.full else "SparkLabTV-App.zip"
    pack(args.out or args.home / "packages" / name, args.home.resolve(), args.full)


if __name__ == "__main__":
    main()
