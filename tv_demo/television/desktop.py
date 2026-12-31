"""Desktop integration shared by the portable launcher and the command line."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import webbrowser

from tv_demo import PROJECT_ROOT


def system_name():
    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)


def target():
    arch = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(arch, arch)
    return f"{system_name()}-{arch}"


def user_home():
    """Writable fallback for read-only deployments."""
    if system_name() == "windows":
        return Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData/Local") / "SparkLabTV"
    if system_name() == "macos":
        return Path.home() / "Library/Application Support/SparkLabTV"
    return Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "sparklabtv"


def data_home():
    if os.getenv("SPARKLABTV_HOME"):
        return Path(os.environ["SPARKLABTV_HOME"]).expanduser().resolve()
    portable = PROJECT_ROOT / "outputs" / "television"
    parent = next(p for p in (portable, *portable.parents) if p.exists())
    return portable if os.access(parent, os.W_OK) else user_home()


def executable(name, home, explicit=None):
    """Prefer the correct platform build over the legacy single-machine path."""
    windows = system_name() == "windows"
    filename = name + (".exe" if windows else "")
    if explicit:
        candidates = [Path(explicit).expanduser()]
        if candidates[0].parent == Path("."):
            found = shutil.which(str(explicit))
            if found:
                candidates.append(Path(found))
    else:
        folder = home / "bin"
        candidates = [folder / target() / filename,
                      folder / ("llama" if name == "llama-server" else name) / filename,
                      folder / filename]
        found = shutil.which(filename)
        if found:
            candidates.append(Path(found))
    return next((p.resolve() for p in candidates if p.is_file() and
                 (windows or os.access(p, os.X_OK))), None)


def child_options():
    # On Windows keep console applications such as ffmpeg out of the foreground.
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def has_display():
    return system_name() != "linux" or bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))


def app_browser():
    """Find a browser that can present the TV as a standalone window."""
    if system_name() == "windows":
        for relative in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                if os.getenv(key):
                    path = Path(os.environ[key]) / relative
                    if path.is_file():
                        return str(path)
        names = ("msedge.exe", "chrome.exe")
    elif system_name() == "linux":
        names = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")
    else:
        return None  # The Mac command prefers the native application or the default browser.
    return next((path for name in names if (path := shutil.which(name))), None)


def open_tv(url, desktop):
    if not has_display():
        return False
    browser = app_browser() if desktop else None
    if browser:
        try:
            subprocess.Popen([browser, "--app=" + url, "--window-size=1280,800"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            pass
    try:
        return webbrowser.open(url)
    except (OSError, webbrowser.Error):
        return False


def open_media(directory):
    """Open only the TV's configured local media folder, with no caller-supplied paths."""
    folder = str(directory.resolve())
    if not has_display():
        raise OSError("No desktop session")
    if system_name() == "windows":
        os.startfile(folder)
    else:
        opener = "open" if system_name() == "macos" else "xdg-open"
        subprocess.Popen([opener, folder], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def probe_program(binary, option):
    """Load the actual executable and libraries, without loading a model."""
    try:
        result = subprocess.run([str(binary), option], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, timeout=12, **child_options())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    output = result.stdout.decode("utf-8", errors="replace").splitlines()
    if result.returncode:
        if system_name() == "windows" and result.returncode & 0xffffffff == 0xc0000135:
            return False, "缺少 DLL，请核对同目录依赖和 Microsoft Visual C++ x64 运行库"
        return False, (output or [f"退出码 {result.returncode}"])[-1]
    return True, next((s for s in output if s.startswith(("version:", "ffmpeg version"))), "已就绪")


def describe(args):
    model = executable("llama-server", args.home, args.engine)
    ffmpeg = executable("ffmpeg", args.home, args.ffmpeg)
    files = (p for p in args.media.iterdir() if p.is_file()) if args.media.is_dir() else ()
    count = sum(p.suffix.lower() in (".m4v", ".mp4", ".mov", ".webm") for p in files)
    print("SparkLabTV ·", target(), "· Python", platform.python_version())
    print("数据目录", args.home)
    print("片库", args.media, f"（{count} 个视频文件）")
    print("窗口", (app_browser() or "系统浏览器") if has_display() else "无图形桌面，可仅启动服务")
    if args.live_format == "hls":
        print("直播只使用原生 HLS")
    elif ffmpeg:
        ok, info = probe_program(ffmpeg, "-version")
        print("直播", ffmpeg, "·" if ok else "无法启动", info)
    else:
        print("直播　只有支持 HLS 的窗口能直放网络台，其他浏览器可配置 FFmpeg")
    if args.connect_port:
        print("助手将复用本机端口", args.connect_port, args.model)
    elif args.no_model:
        print("已指定只用遥控器")
    else:
        if model:
            ok, info = probe_program(model, "--version")
            print("推理引擎", model, "·" if ok else "无法启动", info)
            if not ok:
                model = None
        else:
            print("未找到 llama-server")
        print("模型权重", args.weights if args.weights.is_file() else f"缺少 {args.weights}")
        if not model or not args.weights.is_file():
            print("助手暂不可用，仍可用遥控器操作。")
    print("仅检查本地配置和程序版本，未启动服务、加载权重或下载资源。")
