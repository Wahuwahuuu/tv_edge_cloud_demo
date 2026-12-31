"""Build the standalone FFmpeg command for SparkLabTV. Never install into the system."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

# Only unpack exact upstream archives. Keep them alongside this script in each release.
SOURCES = {
    "ffmpeg-8.1.4.tar.xz": ("https://ffmpeg.org/releases/ffmpeg-8.1.4.tar.xz",
                            "8155bdaf6640bfcec206d543a152832d1737a225eb64edf7d9e4f912f0f04bac"),
    "libvpx-1.17.0.tar.gz": ("https://github.com/webmproject/libvpx/archive/refs/tags/v1.17.0.tar.gz",
                             "1020f184046187baa2985dbde38e0691f49c44088bca7a1842b0236c6081dc0a"),
    "opus-1.6.1.tar.gz": ("https://downloads.xiph.org/releases/opus/opus-1.6.1.tar.gz",
                          "6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1"),
}
LICENSES = {
    "LICENSE-FFmpeg.txt": "ffmpeg-8.1.4/COPYING.LGPLv2.1",
    "LICENSE-libvpx.txt": "libvpx-1.17.0/LICENSE",
    "PATENTS-libvpx.txt": "libvpx-1.17.0/PATENTS",
    "LICENSE-opus.txt": "opus-1.6.1/COPYING",
}


def check_source(path):
    if path.is_symlink() or path.stat().st_size > 32 * 1024**2 or (
            hashlib.sha256(path.read_bytes()).hexdigest() != SOURCES[path.name][1]):
        raise ValueError(f"Wrong source archive: {path.name}")


def build(args, work):
    def run(*cmd, cwd=work, **options):
        try:
            subprocess.run(cmd, cwd=cwd, check=True, **options)
        except subprocess.CalledProcessError:
            log = cwd / "ffbuild/config.log"
            if cmd[0] == "./configure" and log.is_file():
                for line in log.read_text(errors="replace").splitlines()[-45:]:
                    if any(key in line for key in ("undefined reference", "cannot find", "error:", "ERROR:")):
                        print(line, file=sys.stderr)
            raise

    args.sources.mkdir(exist_ok=True, parents=True)
    for name, (url, _) in SOURCES.items():
        path = args.sources.resolve() / name
        if not path.exists() and args.fetch:
            run("curl", "-fsSL", "--proto", "=https", "--retry", "3", "-o", name, url)
            check_source(work / name)
            with path.open("xb") as stream:
                stream.write((work / name).read_bytes())
        check_source(path)
        run("tar", "xf", path)
    prefix = work / "deps"
    env = dict(os.environ, PKG_CONFIG_PATH=str(prefix / "lib/pkgconfig"))
    opus, vpx, ffmpeg = (work / name for name in ("opus-1.6.1", "libvpx-1.17.0", "ffmpeg-8.1.4"))
    exe, host = "ffmpeg", []
    if args.target == "windows-x64":
        exe = "ffmpeg.exe"
        host = ["--host=x86_64-w64-mingw32"]
        env.update(CROSS="x86_64-w64-mingw32-", PKG_CONFIG_LIBDIR=env["PKG_CONFIG_PATH"])
        arch = "x86_64-win64-gcc"
        flags = ["--enable-cross-compile", "--arch=x86_64", "--target-os=mingw32",
                 "--cross-prefix=x86_64-w64-mingw32-", "--extra-ldflags=-static", "--enable-schannel"]
    elif args.target == "macos-arm64":
        if sys.platform != "darwin" or platform.machine() != "arm64":
            raise ValueError("Use an Apple Silicon Mac")
        env.update(MACOSX_DEPLOYMENT_TARGET="13.0")
        arch, flags = "arm64-darwin24-gcc", ["--enable-securetransport"]
    else:
        if sys.platform != "linux" or platform.machine() != "x86_64":
            raise ValueError("Use x64 Linux")
        arch, flags = "x86_64-linux-gcc", ["--enable-openssl"]
    run("./configure", f"--prefix={prefix}", "--disable-shared", "--disable-extra-programs",
        "--disable-doc", *host, cwd=opus, env=env)
    run("./configure", f"--prefix={prefix}", f"--target={arch}", "--disable-vp9",
        "--disable-examples", "--disable-tools", "--disable-docs", "--disable-unit-tests",
        "--disable-shared", "--disable-libyuv", cwd=vpx, env=env)
    for project in (opus, vpx):
        run("make", "-j4", "install", cwd=project, env=env)
    if args.target != "macos-arm64":
        # Opus uses libm. FFmpeg 8.1.4 OpenSSL and Schannel reference UDP helpers
        # even in TLS-only builds. The application keeps its narrower URL allowlist.
        flags.extend(["--pkg-config-flags=--static", "--enable-protocol=udp"])
    run("./configure", "--disable-autodetect", "--disable-everything", "--disable-debug",
        "--disable-doc", "--disable-ffprobe", "--disable-ffplay", "--disable-avdevice",
        "--pkg-config=pkg-config", "--enable-libvpx", "--enable-libopus", "--enable-network",
        "--enable-protocol=file,pipe,http,https,tcp,tls,crypto",
        "--enable-demuxer=hls,mpegts,mov,aac,matroska", "--enable-muxer=mp4,webm,null",
        "--enable-bsf=aac_adtstoasc,h264_mp4toannexb,extract_extradata",
        "--enable-decoder=h264,hevc,aac,aac_latm,mp2,mp3,ac3,eac3,opus,vp8",
        "--enable-parser=h264,hevc,aac,aac_latm,mpegaudio,ac3,opus,vp8",
        "--enable-encoder=aac,libvpx_vp8,libopus,wrapped_avframe,pcm_s16le",
        "--enable-filter=scale,format,aformat,aresample,anull,null,fps,trim,atrim",
        *flags, cwd=ffmpeg, env=env)
    config = (ffmpeg / "ffbuild/config.mak").read_text()
    for name in ("HLS_DEMUXER", "HTTPS_PROTOCOL", "LIBVPX_VP8_ENCODER", "LIBOPUS_ENCODER",
                 "H264_DECODER", "AAC_ENCODER", "MP4_MUXER", "WEBM_MUXER"):
        if f"CONFIG_{name}=yes" not in config.splitlines():
            raise ValueError("Missing FFmpeg capability " + name)
    run("make", "-j4", exe, cwd=ffmpeg, env=env)
    if args.target == "macos-arm64":
        run("codesign", "--force", "--sign", "-", ffmpeg / exe)
    dest = args.out / args.target
    dest.mkdir(parents=True)
    shutil.copy2(ffmpeg / exe, dest / exe)
    for name, path in LICENSES.items():
        shutil.copyfile(work / path, dest / name)
    print(args.target, exe, hashlib.sha256((dest / exe).read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["macos-arm64", "windows-x64", "linux-x64"])
    parser.add_argument("--sources", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing sources over HTTPS")
    parser.add_argument("--out", type=Path, required=True, help="Parent for a new platform directory")
    with TemporaryDirectory(prefix="spark-live-") as tmp:
        build(parser.parse_args(), Path(tmp).resolve())
