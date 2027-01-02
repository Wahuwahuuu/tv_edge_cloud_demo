"""Build a local desktop launcher in outputs/television without installing it."""
import platform
import plistlib
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tv_demo" / "television"
NAME = "SparkLabTV"
APP = ROOT / "outputs" / "television" / f"{NAME}.app"


def run(*argv):
    subprocess.run([str(a) for a in argv], check=True, stdout=subprocess.DEVNULL)


def icon(target):
    mark = (SOURCE / "web/logo.svg").read_text(encoding="utf-8")
    # Keep the mark's viewBox and let SVG center it on the square app tile.
    mark = mark.replace("<svg ", '<svg x="14" y="14" width="44" height="44" ', 1)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "icon.svg"
        iconset = Path(tmp) / "Television.iconset"
        iconset.mkdir()
        src.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 72 72" '
                       'width="1024" height="1024"><rect x="5" y="5" width="62" height="62" '
                       'rx="14" fill="#181818"/>' + mark + '</svg>', encoding="utf-8")
        for base in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                name = f"icon_{base}x{base}" + ("@2x" if scale == 2 else "") + ".png"
                run("sips", "-s", "format", "png", "-z", base*scale, base*scale, src,
                    "--out", iconset / name)
        run("iconutil", "-c", "icns", iconset, "-o", target)


def main():
    if platform.system() in ("Windows", "Linux"):
        APP.parent.mkdir(parents=True, exist_ok=True)
        if platform.system() == "Windows":
            launcher = APP.parent / "SparkLabTV.cmd"
            launcher.write_bytes(b'@"%~dp0..\\..\\scripts\\start-tv.cmd" %*\r\n')
        else:
            launcher = APP.parent / "SparkLabTV.desktop"
            script = str(ROOT / "scripts/start-tv.sh")
            for char in ('\\', '"', '$', chr(96)):
                script = script.replace(char, '\\' + char)
            script = script.replace('%', '%%').replace('\\', '\\\\')
            launcher.write_text(
                "[Desktop Entry]\nType=Application\nName=SparkLabTV\nTerminal=false\n"
                f'Exec=/bin/sh "{script}"\nIcon={SOURCE / "web/logo.svg"}\nCategories=AudioVideo;Video;\n',
                encoding="utf-8")
            launcher.chmod(0o755)
        print(launcher)
        return
    if platform.system() != "Darwin":
        raise SystemExit("请运行 python3 -m tv_demo tv --open")
    build_macos(APP, platform.machine())
    print(APP)


def build_macos(app, arch, version="0.2.0", *, local_revision=None):
    """Build into a caller-owned directory so a release never replaces the user's application."""
    bin_dir = app / "Contents/MacOS"
    resources = app / "Contents/Resources"
    for d in (bin_dir, resources):
        d.mkdir(parents=True, exist_ok=True)
    local = local_revision is not None
    minimum = "13.3" if local else "13.0"
    flags = ("-D", "SPARKLABTV_LOCAL") if local else ()
    run("xcrun", "swiftc", "-swift-version", "5", *flags, "-target", arch+"-apple-macosx"+minimum,
        "-O", SOURCE / "macos/main.swift", SOURCE / "macos/LocalSpeech.swift", SOURCE / "macos/ProviderView.swift",
        "-o", bin_dir / NAME)
    info = {
        "CFBundleName": NAME, "CFBundleDisplayName": NAME,
        "CFBundleIdentifier": "local.tv-edge-cloud-demo.television",
        "CFBundlePackageType": "APPL", "CFBundleExecutable": NAME,
        "CFBundleIconFile": "Television.icns", "CFBundleShortVersionString": version,
        "CFBundleVersion": "1", "LSMinimumSystemVersion": minimum,
        "NSHighResolutionCapable": True,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "NSMicrophoneUsageDescription": "按下语音键后，用麦克风接收电视指令。",
        "NSSpeechRecognitionUsageDescription": "仅用本机中文识别将语音转换为电视指令。",
    }
    if local:
        info.update(CFBundleIdentifier="local.sparklabtv.interaction", CFBundleVersion="10",
                    SparkLabTVRevision=local_revision)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    icon(resources / "Television.icns")
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)


if __name__ == "__main__":
    main()
