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
from tv_demo.evaluation.library import catalog_for, catalog_id, durations
from tv_demo.television.catalog import LINEUP, PROGRAMMES
from tv_demo.television.server import HOME, MODEL

# GitHub release assets must be strictly smaller than 2 GiB, including ZIP overhead.
ASSET_LIMIT = 2 * 1024**3
# https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/blob/main/Qwen3-0.6B-Q8_0.gguf
MODEL_SHA256 = "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031"
REPO = "https://github.com/Wahuwahuuu/tv-agent-lab"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def media(home, keys, *, lengths=None):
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
            if lengths is not None and round(seconds, 2) != lengths[path.stem]:
                raise ValueError(f"节目时长与标准片库不符 {path.name}")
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


def platform_files(home, target, version, model, library, work, live_tools=None):
    notice = "候选包仅供本机审查。" if "-rc." in version else "第三方许可与节目来源见 docs 和各程序所在目录。"
    description = (f"{version} · {target} · 含 {MODEL} 和完整演示片库。\r\n"
                   f"{len(PROGRAMMES)} 个视频、{len(LINEUP)} 个本地轮播频道，解压即可离线使用。{notice}")
    entries = package.app_files([target], description, revision=version if "-rc." not in version else "main")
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
    for name, item in library.items():
        entries[f"{package.DATA}/media/{name}"] = item
    return entries


def check_size(name, size):
    if size >= ASSET_LIMIT:
        raise ValueError(f"{name} 达到或超过 2 GiB 限制，请检查影片压缩和打包内容")


def asset(directory, version, target, files):
    path = directory / f"SparkLabTV-{version}-{target}.zip"
    # Fail early on large stored inputs, then enforce the limit on the actual ZIP.
    check_size(path.name, sum(item.stat().st_size for item in files.values()
                              if isinstance(item, Path) and item.suffix in (".mp4", ".gguf")))
    # Keep release bytes independent of the host zlib build. This lets each
    # x64 runner reproduce the exact unpublished ZIP from public inputs.
    package.write_zip(path, files, store_all="-rc." not in version)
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
    with catalog_for(None, True) as catalog:
        identifier = catalog_id(catalog)
        works = len(list(catalog.works()))
    candidate = "-rc." in version
    def link(name):
        return f"`{name}`" if candidate else f"[{name}]({REPO}/releases/download/{version}/{name})"

    title = "本机候选包" if candidate else "完整演示片库与剧集播放"
    notice = ("这些文件仅供本机审查，尚未发布。" if candidate else
              f"各平台包内含节目来源、模型与软件许可，以及直播工具的对应源码和构建脚本。"
              f"[运行指南]({REPO}/blob/{version}/docs/跨平台运行.md) · "
              f"[节目来源]({REPO}/blob/{version}/docs/节目来源.md)")
    rows = [f"| {link(a['file'])} | {a['bytes'] / 1024**3:.3f} GiB | {instructions[a['target']]} |"
            for a in assets]
    table = "\n".join(rows)
    notes = f"""# SparkLabTV {version} · {title}

选一个适合你电脑的平台包，解压到新目录，打开 `SparkLabTV` 文件夹，按下表启动。
每个平台包都带有 {MODEL}、推理引擎、FFmpeg、{len(PROGRAMMES)} 个演示视频和 {len(LINEUP)} 个本地轮播频道。
影片最长 3 分钟，按作品展示为 {works} 张卡片。只需下载一个平台包，不用再下载扩展片库。

| 文件 | 大小 | 用法 |
|---|---:|---|
{table}

Windows 10/11 x64 含免安装 Python，若缺少 VC++ 运行库请使用[微软官方安装程序](https://aka.ms/vc14/vc_redist.x64.exe)。
Linux x64 推荐 Ubuntu 24.04，Mac 需要 Apple 芯片及 macOS 13.3+，两者都需要 Python 3.9+。Mac 应用仅做临时签名，未经 Apple 公证。
本地模型、点播和轮播可离线使用。网络频道受地区和线路影响。GitHub 自动生成的 Source code 只含源码。

## 试试新版

打开「片库 → 少儿 → 羊驼奇遇记 → 选集」，可以直接选第 1 至 3 集。回到首页后，选中封面可预览，按「播放」从上次的位置继续。想重看可在详情中选「从头播放」。

等助手就绪后，按 `/` 输入「把音量调到18」，观察屏幕上的音量条。

- **影院首页**　在首排移动焦点，主画面和助手看到的片名会一起变化。按 I 看详情，在第一张海报上按 ← 展开侧栏。
- **屏幕遥控器**　用方向键和 OK 选片，切换频道、调节音量或让点播快进十秒。助手和遥控器共用同一台电视，手动接手会单独留痕。
- **直播**　移动焦点浏览频道，确认后换台。短暂离开时最多保留一路静音连接约 20 秒，期间仍会使用流量。是否出画以播放器回执为准。
- **问答与天气**　问「现在几点」读取本机时钟。查天气时先确认城市，城市搜索和预报会访问 Open-Meteo。普通问答可离线使用，留意「未联网核实」提示。联网范围见包内 `docs/助手联网.md`。
- **电视助手**　「电视设置 → 开发者模式」提供两种纯模型策略。默认助手可分步处理，原始模型只决策一次。打开「操作记录」可查看模型选了什么、电视做了什么和播放器回执。

## 用同一份片库做实验

在对应版本的[源码仓库]({REPO}/tree/{version})中运行 `commands` 或 `household`。用 `--media` 指向解压后的
`SparkLabTV/{package.DATA}/media`，也可用 `--sample-catalog` 读取相同的标准元数据。标准片库标识为 `{identifier}`。
评测入口和题库保留在源码仓库。个人影片放在 `SparkLabTV/media_sensitive/`，不覆盖内置影片。

## 相关资料

{notice}
"""
    (directory / "RELEASE.md").write_text(notes, encoding="utf-8")
    manifest = {"version": version, "model": MODEL, "model_sha256": MODEL_SHA256,
                "programmes": sorted(PROGRAMMES), "works": works, "catalog_id": identifier,
                "local_channels": len(LINEUP), "assets": assets}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    checksums = [f"{a['sha256']}  {a['file']}" for a in assets]
    checksums.extend(f"{sha256(directory / name)}  {name}" for name in ("manifest.json", "RELEASE.md"))
    (directory / "SHA256SUMS.txt").write_bytes(("\n".join(checksums) + "\n").encode("ascii"))


def build(home, output, version, targets, live_tools=None):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", version):
        raise ValueError("版本格式应为 v0.3.0 或 v0.3.0-rc.1")
    dest = output / version
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(f"保留已有目录 {dest}，请选择新的版本或输出目录")
    if any(len(set(ids)) < 2 or not set(ids) <= PROGRAMMES.keys() for ids in LINEUP.values()):
        raise ValueError("请检查轮播编排，每个频道至少应有两个有效节目")
    model = package.checked(home / "models" / (MODEL + ".gguf"), home)
    if sha256(model) != MODEL_SHA256:
        raise ValueError(f"{model.name} 与官方 Q8_0 权重的 SHA-256 不一致")
    library = media(home, PROGRAMMES, lengths=durations())
    if "-rc." not in version:
        live_tools = live_tools or home / "release-tools"
    output.mkdir(parents=True, exist_ok=True)
    # Move the set into view only when every input, ZIP and checksum is ready.
    with TemporaryDirectory(dir=output) as work:
        platforms = {t: platform_files(home, t, version, model, library, Path(work), live_tools) for t in targets}
        stage = Path(work) / version
        stage.mkdir()
        assets = [asset(stage, version, t, entries) for t, entries in platforms.items()]
        write_notes(stage, version, assets)
        stage.rename(dest)
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="版本号，如 v0.3.0 或 v0.3.0-rc.1")
    parser.add_argument("--home", type=Path, default=HOME, help="已备齐模型、影片及运行文件的数据目录")
    parser.add_argument("--out-dir", type=Path, help="版本目录的父目录，默认为 <home>/releases")
    parser.add_argument("--live-tools", type=Path, help="含 source 和 runtime 的直播工具目录，正式版默认 <home>/release-tools")
    parser.add_argument("--target", choices=package.LAUNCHERS, help="只构建一个含完整片库的平台包，默认三端")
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
