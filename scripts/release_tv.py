"""Build SparkLabTV release ZIPs locally. Never upload, tag or publish."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_live_tools, build_tv_app, package_tv as package
from tv_demo.television.catalog import LINEUP, PROGRAMMES
from tv_demo.television.server import HOME, MODEL

# GitHub release assets must be strictly smaller than 2 GiB, including ZIP overhead.
ASSET_LIMIT = 2 * 1024**3
# https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/blob/main/Qwen3-0.6B-Q8_0.gguf
MODEL_SHA256 = "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031"
# Fixed across platforms. Each local channel keeps a real next programme, and
# every genre is present even when the optional media ZIP is never downloaded.
STARTER = frozenset("""
    shanghai china   hoops pitch    charge spring   reef earth dunes
    pets lama        snow bike      stage keys      alps falls
    london italy     wild rain      tea brunch      dream cosmos
    wing glass       sunny sharks
""".split())
EXTRA = PROGRAMMES.keys() - STARTER
EXTRA_DIR = "SparkLabTV-Media-Extra"
REPO = "https://github.com/Wahuwahuuu/tv_edge_cloud_demo"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def media(home, keys):
    entries = {}
    for path, rel in package.media_files(home, keys):
        item = package.checked(path, home)
        if path.suffix in (".mp4", ".jpg"):
            with path.open("rb") as source:
                header = source.read(12)
            if path.suffix == ".mp4" and header[4:8] != b"ftyp":
                raise ValueError(f"节目不是 MP4 文件 {path.name}")
            if path.suffix == ".jpg" and not header.startswith(b"\xff\xd8\xff"):
                raise ValueError(f"封面不是 JPEG 文件 {path.name}")
        else:
            # A user may have edited a film's tags, description or other fields.
            # The stock titles and credits already live in PROGRAMMES.
            meta = json.loads(path.read_text(encoding="utf-8"))
            seconds = meta.get("seconds") if isinstance(meta, dict) else None
            if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
                raise ValueError(f"节目时长无效 {path.name}")
            item = json.dumps({"seconds": seconds}).encode()
        entries[rel.name] = item
    return entries


def live_files(tools, target):
    """Keep the independent FFmpeg executable with its actual sources and build recipe."""
    directory = tools / "runtime" / target
    binary = "ffmpeg.exe" if target == "windows-x64" else "ffmpeg"
    base = f"{package.DATA}/bin/{target}"
    files = {f"{base}/{name}": package.checked(directory / name, tools)
             for name in (binary, *build_live_tools.LICENSES)}
    sources = ["SparkLabTV · third-party components",
               "llama.cpp b13304 (MIT) https://github.com/ggml-org/llama.cpp/releases/tag/b13304",
               "Qwen3-0.6B Q8_0 (Apache-2.0) https://huggingface.co/Qwen/Qwen3-0.6B-GGUF"]
    if target == "windows-x64":
        sources.append("CPython 3.14.11 https://www.python.org/downloads/release/python-31411/")
    sources += ["", "FFmpeg 8.1.4 (LGPL-2.1-or-later), libvpx and Opus (BSD).",
                "Unmodified sources and build script: SparkLabTV/docs/sources/",
                f"From that directory: python3 build_live_tools.py {target} --out build",
                "See docs/跨平台运行.md for build prerequisites.",
                f"{sha256(directory / binary)}  {binary}"]
    script = Path("scripts/build_live_tools.py")
    files["docs/sources/" + script.name] = package.checked(package.ROOT / script, package.ROOT)
    for name, (url, digest) in build_live_tools.SOURCES.items():
        source = package.checked(tools / "source" / name, tools)
        build_live_tools.check_source(source)
        files["docs/sources/" + name] = source
        sources.extend([url, f"{digest}  {name}"])
    files[f"{base}/SOURCES.txt"] = ("\n".join(sources) + "\n").encode()
    return files


def platform_files(home, target, version, model, starter, work, live_tools=None):
    notice = "候选包仅供本机审查。" if "-rc." in version else "第三方许可与节目来源见 docs 和各程序所在目录。"
    description = (f"{version} · {target} · 含 {MODEL} 和 {len(STARTER)} 部节目。\r\n"
                   f"可选片库为 SparkLabTV-{version}-media-extra.zip。将 {EXTRA_DIR} 中的 MP4、JPG 和 JSON 复制到 "
                   f"{package.DATA}/media 后重启。请勿覆盖同名文件。{notice}")
    entries = package.app_files([target], description)
    license_path = package.MODEL_LICENSE
    entries[license_path.as_posix()] = package.checked(package.ROOT / license_path, package.ROOT)
    if target == "macos-arm64":
        app = work / "SparkLabTV.app"
        build_tv_app.build_macos(app, "arm64", version[1:].split("-")[0])
        for rel in package.APP_FILES:
            path = app / "Contents" / rel
            entries[f"{package.DATA}/SparkLabTV.app/Contents/{rel}"] = package.checked(path, work)
    if live_tools is not None:
        entries.update(live_files(live_tools, target))
    for path, rel in package.runtime_files(home, target, include_app=False):
        if live_tools is not None and rel.name in {
                "ffmpeg", "ffmpeg.exe", "LICENSE-FFmpeg.txt", "SOURCES.txt", "vc_redist.x64.exe"}:
            continue
        entries[f"{package.DATA}/{rel.as_posix()}"] = package.checked(path, home)
    entries[f"{package.DATA}/models/{MODEL}.gguf"] = model
    for name, item in starter.items():
        entries[f"{package.DATA}/media/{name}"] = item
    return entries


def check_size(name, size):
    if size >= ASSET_LIMIT:
        raise ValueError(f"{name} 达到或超过 2 GiB 限制，请调整片库拆分后重新构建")


def asset(directory, version, target, files):
    prefix = EXTRA_DIR if target == "media-extra" else "SparkLabTV"
    path = directory / f"SparkLabTV-{version}-{target}.zip"
    # Fail early on large stored inputs, then enforce the limit on the actual ZIP.
    check_size(path.name, sum(item.stat().st_size for item in files.values()
                              if isinstance(item, Path) and item.suffix in (".mp4", ".gguf")))
    # Keep release bytes independent of the host zlib build. This lets each
    # x64 runner reproduce the exact unpublished ZIP from public inputs.
    package.write_zip(path, files, prefix, store_all="-rc." not in version)
    size = path.stat().st_size
    check_size(path.name, size)
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f"{path.name} 校验失败 {bad}")
    result = {"file": path.name, "target": target, "bytes": size, "sha256": sha256(path)}
    print(path.name, f"{size / 1024**3:.3f} GiB", flush=True)
    return result


def write_notes(directory, version, assets):
    instructions = {key: item[2] for key, item in package.LAUNCHERS.items()}
    instructions["media-extra"] = f"三端通用，另加 {len(EXTRA)} 部节目"
    candidate = "-rc." in version
    def link(name):
        return f"`{name}`" if candidate else f"[{name}]({REPO}/releases/download/{version}/{name})"

    title = "本机候选包" if candidate else "影院首页、屏幕遥控器与本机助手"
    notice = ("这些文件仅供本机审查，尚未发布。" if candidate else
              f"各平台包内含节目来源、模型与软件许可，以及直播工具的对应源码和构建脚本。"
              f"[运行指南]({REPO}/blob/{version}/docs/跨平台运行.md) · "
              f"[节目来源]({REPO}/blob/{version}/docs/节目来源.md)")
    rows = [f"| {link(a['file'])} | {a['bytes'] / 1024**3:.3f} GiB | {instructions[a['target']]} |"
            for a in assets]
    table = "\n".join(rows)
    notes = f"""# SparkLabTV {version} · {title}

**先选与你电脑对应的一个平台包。** 每包都有 {MODEL}、推理引擎、FFmpeg、{len(STARTER)} 部节目和 {len(LINEUP)} 个本地轮播频道。
完整解压到新的可写目录，进入 `SparkLabTV` 后启动。请保留旧版目录。等助手就绪后，按 `/` 输入「把音量调到18」，从音量条和操作记录核对结果。

| 文件 | 大小 | 用法 |
|---|---:|---|
{table}

Windows 10/11 x64 含免安装 Python，若缺少 VC++ 运行库请使用[微软官方安装程序](https://aka.ms/vc14/vc_redist.x64.exe)。
Linux x64 推荐 Ubuntu 24.04，Mac 需要 Apple 芯片及 macOS 13.3+，两者都需要 Python 3.9+。Mac 应用仅做临时签名，未经 Apple 公证。
本地模型、点播和轮播可离线使用。网络频道受地区和线路影响。GitHub 自动生成的 Source code 只含源码。

## 新版试用

- **影院首页**　在首排移动焦点，主画面和助手看到的片名会一起变化。按 I 看详情，在第一张海报上按 ← 展开侧栏。
- **屏幕遥控器**　用方向键和 OK 选片，切换频道、调节音量或让点播快进十秒。助手和遥控器共用同一台电视，手动接手会单独留痕。
- **直播**　移动焦点浏览频道，确认后换台。短暂离开时最多保留一路静音连接约 20 秒，期间仍会使用流量。是否出画以播放器回执为准。
- **问答与天气**　问「现在几点」读取本机时钟。查天气时先确认城市，城市搜索和预报会访问 Open-Meteo。普通问答可离线使用，留意「未联网核实」提示。联网范围见包内 `docs/助手联网.md`。
- **纯模型单线**　默认「控屏与问答」，可在「电视设置 → 开发者模式」改为「仅控屏」。两种入口都由模型决定动作，程序校验格式、参数和设备能力。小模型仍可能误操作。打开「操作记录」可分别查看模型提议、设备结果和播放器回执。

## 可选的完整片库

退出电视，单独解压同版本的 `media-extra` 包。把 `{EXTRA_DIR}` 中的 **{3 * len(EXTRA)} 个 MP4、JPG 和 JSON 文件**复制到平台包的
`SparkLabTV/{package.DATA}/media/`，保留原有目录和文件。若遇同名文件，请先核对版本和个人影片。
重启后共有 {len(PROGRAMMES)} 部节目。只用平台包也可正常点播和换台。

## 核对下载

将所选文件的 SHA-256 与 {link('SHA256SUMS.txt')} 对照。{link('manifest.json')} 列出文件字节数和片库分组。Windows 用 `Get-FileHash 文件名.zip`，
Linux 用 `sha256sum 文件名.zip`，macOS 用 `shasum -a 256 文件名.zip`。

{notice}
"""
    (directory / "RELEASE.md").write_text(notes, encoding="utf-8")
    manifest = {"version": version, "model": MODEL, "model_sha256": MODEL_SHA256,
                "starter": sorted(STARTER), "extra": sorted(EXTRA), "assets": assets}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    checksums = [f"{a['sha256']}  {a['file']}" for a in assets]
    checksums.extend(f"{sha256(directory / name)}  {name}" for name in ("manifest.json", "RELEASE.md"))
    (directory / "SHA256SUMS.txt").write_bytes(("\n".join(checksums) + "\n").encode("ascii"))


def build(home, output, version, targets, live_tools=None):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", version):
        raise ValueError("版本格式应为 v0.2.0 或 v0.2.0-rc.1")
    dest = output / version
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(f"保留已有目录 {dest}，请选择新的版本或输出目录")
    if not STARTER < PROGRAMMES.keys() or any(len(STARTER.intersection(ids)) < 2 for ids in LINEUP.values()):
        raise ValueError("请检查基础片库和轮播编排，每个频道至少应有两个节目")
    if {PROGRAMMES[k][1] for k in STARTER} != {row[1] for row in PROGRAMMES.values()}:
        raise ValueError("请检查基础片库，应覆盖全部节目分类")
    model = package.checked(home / "models" / (MODEL + ".gguf"), home)
    if sha256(model) != MODEL_SHA256:
        raise ValueError(f"{model.name} 与官方 Q8_0 权重的 SHA-256 不一致")
    starter, extra = media(home, STARTER), media(home, EXTRA)
    if "-rc." not in version:
        live_tools = live_tools or home / "release-tools"
        credits = package.checked(package.ROOT / "docs/节目来源.md", package.ROOT).read_text(encoding="utf-8")
        extra["节目来源.md"] = ("# SparkLabTV · 节目来源\n\n" + credits[credits.index("## 完整影片"):]).encode()
    output.mkdir(parents=True, exist_ok=True)
    # Move the set into view only when every input, ZIP and checksum is ready.
    with TemporaryDirectory(dir=output) as work:
        platforms = {t: platform_files(home, t, version, model, starter, Path(work), live_tools) for t in targets}
        stage = Path(work) / version
        stage.mkdir()
        assets = [asset(stage, version, t, entries) for t, entries in platforms.items()]
        assets.append(asset(stage, version, "media-extra", extra))
        write_notes(stage, version, assets)
        stage.rename(dest)
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="版本号，如 v0.2.0 或 v0.2.0-rc.1")
    parser.add_argument("--home", type=Path, default=HOME, help="已备齐模型、影片及运行文件的数据目录")
    parser.add_argument("--out-dir", type=Path, help="版本目录的父目录，默认为 <home>/releases")
    parser.add_argument("--live-tools", type=Path, help="含 source 和 runtime 的直播工具目录，正式版默认 <home>/release-tools")
    parser.add_argument("--target", choices=package.LAUNCHERS, help="只构建一个平台及通用扩展包，默认三端")
    args = parser.parse_args()
    if args.target in (None, "macos-arm64") and sys.platform != "darwin":
        parser.error("构建 Mac 原生窗口需要 macOS 和 Swift。其他系统可用 --target 选择单个平台。")
    try:
        result = build(args.home.resolve(), args.out_dir or args.home / "releases", args.version,
                       [args.target] if args.target else package.LAUNCHERS,
                       args.live_tools.resolve() if args.live_tools else None)
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print("本地构建完成", result)


if __name__ == "__main__":
    main()
