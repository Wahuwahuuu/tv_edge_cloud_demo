"""Build the installed Apple Silicon edition. Movies and model weights live outside the app."""
import argparse
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import package_tv
from scripts.build_tv_app import build_macos


def install_python(source, dest):
    """Ship just the isolated Python 3.12 interpreter and its standard library."""
    (dest / "bin").mkdir(parents=True)
    binary = dest / "bin/python3.12"
    shutil.copy2(source / "bin/python3.12", binary)
    ignore = shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "config-3.12-darwin",
                                    ".DS_Store", "test", "tests", "ensurepip", "tkinter",
                                    "idlelib", "turtledemo", "_tkinter.*")
    shutil.copytree(source / "lib/python3.12", dest / "lib/python3.12", ignore=ignore)
    subprocess.run([binary, "-I", "-S", "-B", "-c",
                    "import os,ssl,sys,sqlite3,urllib.request; assert os.path.samefile(sys.prefix,sys.argv[1])",
                    dest], check=True)


def populate(resources, assets, python):
    def include(source, rel):
        out = resources / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, out)

    include(ROOT / "tv_demo/television/macos/launch.py", "launch.py")
    for directory, modules in package_tv.MODULES.items():
        for name in modules.split():
            rel = Path(directory) / (name + ".py")
            include(ROOT / rel, rel)
    for name in package_tv.WEB_ASSETS:
        rel = Path("tv_demo/television/web") / name
        include(ROOT / rel, rel)
    for path, rel in package_tv.runtime_files(assets, "macos-arm64", include_app=False):
        include(path, rel)
    for name in ("节目来源.md", "助手联网.md"):
        include(ROOT / "docs" / name, name)
    install_python(python, resources / "python")


def main():
    parser = argparse.ArgumentParser(description="构建独立程序包，沿用本机片库、模型与设置")
    parser.add_argument("--app", type=Path, required=True, help="新的 .app 路径，不覆盖已有应用")
    parser.add_argument("--assets", type=Path, default=ROOT / "outputs/television", help="运行文件目录")
    parser.add_argument("--python", type=Path,
                        default=Path.home() / ".local/share/uv/python/cpython-3.12-macos-aarch64-none")
    args = parser.parse_args()
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        parser.error("请在 Apple 芯片的 Mac 上构建")
    dst = args.app.expanduser().absolute()
    if dst.suffix != ".app" or dst.exists() or dst.is_symlink():
        parser.error("请指定尚不存在的 .app 路径")
    revision = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    dst.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dst.parent, prefix=".Spark-build-") as work:
        app = Path(work) / "SparkLabTV.app"
        populate(app / "Contents/Resources/TV", args.assets.resolve(), args.python.resolve())
        build_macos(app, "arm64", "1.6.0", local_revision=revision)
        app.rename(dst)
    print(dst)


if __name__ == "__main__":
    main()
