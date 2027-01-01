"""Batch import local videos into SparkLabTV without modifying the source tree."""
from __future__ import annotations

import argparse
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tv_demo.television import desktop
from tv_demo.television.media import COVERS, VIDEO, walk_media

PRESETS = {"compact": (720, 28), "balanced": (720, 24), "hq": (1080, 22)}
INPUTS = VIDEO + (".mkv", ".avi", ".ts", ".m2ts", ".flv", ".mpeg", ".mpg", ".wmv")


def ffmpeg_command(binary, source, target, preset):
    height, crf = PRESETS[preset]
    width = height * 16 // 9
    scale = (f"scale=w='min(iw,{width})':h='min(ih,{height})':"
             "force_original_aspect_ratio=decrease:force_divisible_by=2")
    return [str(binary), "-hide_banner", "-nostdin", "-loglevel", "error", "-n", "-xerror",
            "-protocol_whitelist", "file", "-i", str(source), "-map", "0:V:0", "-map", "0:a:0?",
            "-vf", scale, "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
            "-movflags", "+faststart", str(target)]


def plan(source, output):
    """Check for naming collisions before writing. Preserve covers and sidecars."""
    if not source.is_dir():
        raise ValueError("源目录不存在")
    if source == output or source in output.parents or output in source.parents:
        raise ValueError("请将源目录和输出目录分开放置，避免重复转码")
    seen = set()
    for path in walk_media(source, INPUTS):
        rel = path.relative_to(source)
        target = output / rel.with_suffix(".mp4")
        if target.resolve() != target:
            raise ValueError(f"输出路径不能经过符号链接 {rel}")
        if target in seen:
            raise ValueError(f"同一目录下的多个输入会生成 {target.name}，请先区分文件名")
        seen.add(target)
        yield path, target
        for sidecar in (path.with_suffix(ext) for ext in (*COVERS, ".json")):
            if sidecar.is_file() and not sidecar.is_symlink():
                dest = output / sidecar.relative_to(source)
                if dest not in seen:
                    seen.add(dest)
                    yield sidecar, dest
        for directory in path.relative_to(source).parents:
            for ext in COVERS:
                name = directory / ("cover" + ext)
                dest = output / name
                if dest not in seen and (source / name).is_file() and not (source / name).is_symlink():
                    seen.add(dest)
                    yield source / name, dest


def convert(binary, path, dest, preset):
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Partial MP4s are invisible to TV discovery. Only publish a finished file.
    with tempfile.TemporaryDirectory(prefix=".compress-", dir=dest.parent) as tmp:
        staged = Path(tmp) / dest.name
        if dest.suffix == ".mp4":
            subprocess.run(ffmpeg_command(binary, path, staged, preset), check=True,
                           **desktop.child_options())
        else:
            shutil.copyfile(path, staged)
        if not staged.stat().st_size:
            raise ValueError("输出文件为空")
        os.link(staged, dest)  # Atomic create without replacing an existing file.


def main(argv=None):
    p = argparse.ArgumentParser(description="本地视频批量压缩为 H.264 / AAC MP4，保留目录，跳过已有文件")
    p.add_argument("source", type=Path, help="源片库根目录（包含分类目录）")
    p.add_argument("--output", "--out", type=Path, default=ROOT / "media_sensitive",
                   help="输出到独立目录，默认仓库根目录下的 media_sensitive")
    p.add_argument("--preset", choices=PRESETS, default="balanced",
                   help="compact 720p CRF28，balanced 720p CRF24，hq 1080p CRF22")
    p.add_argument("--ffmpeg", type=Path, help="包含 libx264 和 AAC 的 FFmpeg 可执行文件")
    p.add_argument("--dry-run", action="store_true", help="只预览，不写文件，不启动 FFmpeg")
    args = p.parse_args(argv)
    source, output = (path.expanduser().resolve() for path in (args.source, args.output))
    try:
        pairs = list(plan(source, output))
    except (ValueError, OSError) as exc:
        p.error(str(exc))
    binary = None
    if not args.dry_run and any(d.suffix == ".mp4" and not d.exists() for _, d in pairs):
        override = args.ffmpeg or os.getenv("FFMPEG")
        binary = desktop.executable("ffmpeg", desktop.data_home(), override)
        if not binary and not override and sys.platform == "darwin":
            bundle = Path.home() / "Applications/SparkLabTV.app/Contents/Resources/TV"
            binary = desktop.executable("ffmpeg", bundle)
        if not binary:
            p.error("找不到 FFmpeg，请用 --ffmpeg 指向含 libx264 的版本")
        encoders = subprocess.check_output([str(binary), "-hide_banner", "-encoders"],
                                          **desktop.child_options()).split()
        if not {b"libx264", b"aac"}.issubset(encoders):
            p.error("此 FFmpeg 缺少 libx264 或 AAC，请用 --ffmpeg 指定完整版本")
    height, crf = PRESETS[args.preset]
    print(f"{args.preset} · 最高 {height}p · CRF {crf} · {output}")
    failures = skipped = count = original = encoded = 0
    for path, target in pairs:
        video = target.suffix == ".mp4"
        name = str(target.relative_to(output))
        try:
            if target.is_symlink() or (target.exists() and (not target.is_file() or not target.stat().st_size)):
                raise ValueError("目标已存在但不是有效的非空文件，未覆盖")
            if target.exists():
                skipped += int(video)
                print("跳过", name)
                continue
            print("转码" if video else "复制", name, flush=True)
            if not args.dry_run:
                convert(binary, path, target, args.preset)
                if video:
                    original += path.stat().st_size
                    encoded += target.stat().st_size
            count += int(video)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            failures += 1
            print(f"失败 {name} · {exc}", file=sys.stderr)
    print(f"{'预计转码' if args.dry_run else '已转码'} {count} 个视频，跳过 {skipped} 个视频，失败 {failures} 项")
    if original:
        print(f"{original/1e6:.2f} MB → {encoded/1e6:.2f} MB")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
