"""Build a portable TV ZIP from an explicit set of files, without the checkout or user state."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tv_demo.television.catalog import PROGRAMMES
from tv_demo.television.server import HOME, MODEL, WEB_ASSETS

DATA = "outputs/television"
MODEL_LICENSE = Path("docs/licenses/Qwen3-0.6B-GGUF-LICENSE.txt")
LAUNCHERS = {
    "windows-x64": ("Windows.cmd", '@"%~dp0scripts\\start-tv.cmd" %*\r\n', "Windows x64　双击 Windows.cmd"),
    "linux-x64": ("Linux.sh", '#!/bin/sh\ncd "$(dirname "$0")" || exit 1\nexec /bin/sh scripts/start-tv.sh "$@"\n',
                  "Linux x64　在此目录执行 sh Linux.sh"),
    "macos-arm64": ("macOS.command", '#!/bin/zsh\ncd "$(dirname "$0")" || exit 1\n'
                    'exec /bin/zsh scripts/启动电视.command "$@"\n', "Mac Apple 芯片　双击 macOS.command"),
}
# Keep local experiments, other launchers and untracked files out of a distribution.
MODULES = {
    "tv_demo": "__init__ __main__",
    "tv_demo/television": "__init__ agent artwork artwork_sync assistant broadcasts catalog desktop device live_stream quick_hls "
                          "media model_tools observation policies receipt server session tools trajectory weather",
}
APP_FILES = ("Info.plist", "Resources/Television.icns", "_CodeSignature/CodeResources", "MacOS/SparkLabTV")


def software(targets):
    for directory, names in MODULES.items():
        for name in names.split():
            yield ROOT / directory / (name + ".py")
    for name in WEB_ASSETS:
        yield ROOT / "tv_demo/television/web" / name
    if "windows-x64" in targets:
        yield ROOT / "scripts/start-tv.cmd"
    if "linux-x64" in targets or "macos-arm64" in targets:
        yield ROOT / "scripts/start-tv.sh"
    if "macos-arm64" in targets:
        yield ROOT / "scripts/启动电视.command"
        for name in ("LocalSpeech.swift", "main.swift"):
            yield ROOT / "tv_demo/television/macos" / name
    for name in ("prepare_tv_runtime.py", "compress_media.py", "build_tv_app.py"):
        yield ROOT / "scripts" / name
    for name in ("跨平台运行.md", "电视使用与开发.md", "电视直播.md", "助手联网.md", "节目来源.md"):
        yield ROOT / "docs" / name


# CPU builds from prepare_tv_runtime.py (llama.cpp b13304 and embedded CPython 3.14).
# Name every component. A missing DLL must fail the build, and an unrelated .exe,
# .zip or .dylib dropped in these directories must never enter the package.
CPU_VARIANTS = ("alderlake cannonlake cascadelake cooperlake haswell icelake ivybridge piledriver "
                "sandybridge sapphirerapids skylakex sse42 x64 zen4").split()
PYTHON_FILES = ("LICENSE.txt _asyncio.pyd _bz2.pyd _ctypes.pyd _decimal.pyd _elementtree.pyd _hashlib.pyd "
                "_lzma.pyd _multiprocessing.pyd _overlapped.pyd _queue.pyd _remote_debugging.pyd _socket.pyd "
                "_sqlite3.pyd _ssl.pyd _uuid.pyd _wmi.pyd _zoneinfo.pyd _zstd.pyd libcrypto-3.dll libffi-8.dll "
                "libssl-3.dll libtommath.dll pyexpat.pyd python.cat python.exe python3.dll python314._pth "
                "python314.dll python314.zip pythonw.exe select.pyd sqlite3.dll unicodedata.pyd "
                "vcruntime140.dll vcruntime140_1.dll winsound.pyd").split()


def engine_names(target):
    yield "LICENSE"
    yield "llama-server.exe" if target == "windows-x64" else "llama-server"
    if target == "macos-arm64":
        yield "libllama-server-impl.dylib"
        for name in ("llama", "llama-common", "mtmd", "ggml", "ggml-base", "ggml-blas",
                     "ggml-cpu", "ggml-metal", "ggml-rpc"):
            yield f"lib{name}.1.dylib"
        return
    if target == "windows-x64":
        yield from ("LICENSE-LLVM-OpenMP", "libomp.dll", "llama-server-impl.dll", "llama-common.dll",
                    "llama.dll", "ggml.dll", "ggml-base.dll", "ggml-rpc.dll", "mtmd.dll")
        for arch in CPU_VARIANTS:
            yield f"ggml-cpu-{arch}.dll"
    elif target == "linux-x64":
        yield from ("libllama-server-impl.so", "libllama-common.so.1", "libllama.so.1", "libmtmd.so.1",
                    "libggml.so.1", "libggml-base.so.1", "libggml-rpc.so")
        for arch in CPU_VARIANTS:
            yield f"libggml-cpu-{arch}.so"
    else:
        raise ValueError(f"未知平台 {target}")


def runtime_files(home, target, *, include_app=True):
    directory = home / "bin" / target
    engine = directory
    if target == "macos-arm64" and not (directory / "llama-server").exists():
        engine = home / "bin/llama"
    for name in engine_names(target):
        path = engine / name
        # Preserve the library's loader name while flattening a local symlink.
        if path.is_symlink() and name.endswith((".dylib", ".so.1")):
            path = path.resolve(strict=True)
            if path.parent != engine.resolve():
                raise ValueError(f"运行库指向引擎目录外 {name}")
        yield path, Path("bin") / target / name
    for name in ("ffmpeg.exe" if target == "windows-x64" else "ffmpeg", "LICENSE-FFmpeg.txt", "SOURCES.txt"):
        yield directory / name, Path("bin") / target / name
    if target == "windows-x64":
        for name in PYTHON_FILES:
            item = directory / "python" / name
            yield item, item.relative_to(home)
        redist = directory / "optional/vc_redist.x64.exe"
        yield redist, redist.relative_to(home)
    if target == "macos-arm64" and include_app:
        for rel in APP_FILES:
            item = home / "SparkLabTV.app/Contents" / rel
            yield item, item.relative_to(home)


def media_files(home, programmes):
    for key in sorted(programmes):
        for suffix in (".mp4", ".jpg", ".json"):
            item = home / "media" / (key + suffix)
            yield item, item.relative_to(home)


def checked(path, root):
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(path)
    if path.resolve() != root.resolve() / path.relative_to(root):
        raise ValueError(f"文件路径经过符号链接 {path}")
    if not path.stat().st_size:
        raise ValueError(f"文件为空 {path}")
    return path


def app_files(targets, description, *, revision="main"):
    files = {p.relative_to(ROOT).as_posix(): checked(p, ROOT) for p in software(targets)}
    # Keep guides usable offline. Link source-only scripts and evaluations to the matching checkout.
    source = f"https://github.com/Wahuwahuuu/tv-agent-lab/blob/{revision}/"
    for name, stop in (("跨平台运行.md", "## 从源码准备与验证"),
                       ("电视使用与开发.md", "## 接入新的电视业务"),
                       ("电视直播.md", None), ("节目来源.md", None)):
        key = "docs/" + name
        text = files[key].read_text(encoding="utf-8")
        if stop:
            text = text.partition("\n" + stop)[0]
        for local in ("评测与回放.md", "../scripts/prepare_tv_media.py", "../cases/tv_household/README.md"):
            link = local[3:] if local.startswith("../") else "docs/" + local
            text = text.replace("](" + local, "](" + source + link)
        files[key] = text.replace("(../README.md)", "(跨平台运行.md)").encode("utf-8")
    lines = ["SparkLabTV", "", description, "", "请先完整解压到可写目录。不要直接在压缩包里启动。"]
    for target in targets:
        name, script, instruction = LAUNCHERS[target]
        files[name] = script.encode("utf-8")
        lines.append(instruction)
    lines.extend(("", "按 / 输入「把音量调到18」。方向键和回车选节目，Esc 返回。打开左侧遥控器可直接操作。",
                  "在「电视设置 → 开发者模式 → 操作记录」查看模型决定、设备结果和播放器回执。",
                  "联网查天气前请确认城市。数据范围见 docs/助手联网.md。首次使用与问题排查见 docs/跨平台运行.md。", ""))
    files["先读我.txt"] = "\r\n".join(lines).encode("utf-8-sig")
    return files


def write_zip(target, files, prefix="SparkLabTV", *, store_all=False):
    """Write reproducible paths, timestamps and permissions, streaming large assets."""
    with zipfile.ZipFile(target, "x") as archive:
        for name, source in sorted(files.items()):
            info = zipfile.ZipInfo(f"{prefix}/{name}")
            info.create_system = 3
            rel = Path(name)
            executable = rel.suffix in (".sh", ".command") or rel.name in ("llama-server", "ffmpeg", "SparkLabTV")
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            info.compress_type = (zipfile.ZIP_STORED if store_all or rel.suffix in (".mp4", ".jpg", ".gguf", ".zip", ".xz", ".gz")
                                  else zipfile.ZIP_DEFLATED)
            if isinstance(source, bytes):
                archive.writestr(info, source)
            elif rel.suffix == ".cmd":
                archive.writestr(info, source.read_text(encoding="utf-8").replace("\n", "\r\n").encode())
            else:
                info.file_size = source.stat().st_size
                with source.open("rb") as src, archive.open(info, "w") as dest:
                    shutil.copyfileobj(src, dest, length=1024 * 1024)


def pack(target, home, full):
    description = ("此为自用迁移包，包含演示节目、模型和运行文件，请勿上传或直接发布。"
                   if full else "此为程序包，片库、模型和各平台运行文件需另行准备。")
    files = app_files(LAUNCHERS, description)
    if full:
        files[MODEL_LICENSE.as_posix()] = checked(ROOT / MODEL_LICENSE, ROOT)
        model = home / "models" / (MODEL + ".gguf")
        files[f"{DATA}/models/{model.name}"] = checked(model, home)
        for path, rel in media_files(home, PROGRAMMES):
            files[f"{DATA}/{rel.as_posix()}"] = checked(path, home)
        for platform in LAUNCHERS:
            for path, rel in runtime_files(home, platform):
                files[f"{DATA}/{rel.as_posix()}"] = checked(path, home)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_zip(target, files)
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
