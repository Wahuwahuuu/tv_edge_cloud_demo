"""Local TV app with seekable media, device API and a managed llama.cpp process."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from functools import partial
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlsplit

from . import desktop
from .agent import LocalAgent
from .artwork_sync import ArtworkSync
from .broadcasts import STATIONS, with_local_stations
from .catalog import PLAYLIST_KEYS, Catalog
from .device import Television, Unavailable
from .live_stream import LiveStreams, stop_process
from .observation import HISTORY, VIEWS, InputProfile
from .policies import add_policy_args, factory
from .session import TVEnvironment

HOME = desktop.data_home()
WEB = Path(__file__).with_name("web")
# Only these assets are served and included in portable builds.
WEB_ASSETS = (
    "index.html", "logo.svg", "tv.css", "television.css", "collections.css", "series.css", "series.js",
    "tv.js", "api.js", "ui.js", "artwork.js", "drawer.js", "navigation.js", "browse.js", "player.js", "assistant.js",
    "remote.js", "settings.js", "broadcast.js", "channel_picker.js", "library_picker.js", "collections.js",
    "guide.js", "icons.js", "programmes.js", "timer.js", "weather.js",
    "billboard.js", "up_next.js", "frames.js", "player.css",
)
WEB_PATHS = {"/" + name for name in WEB_ASSETS}
MODEL = "Qwen3-0.6B-Q8_0"
HOST = "127.0.0.1"
# Windows may map .js to text/plain in the registry. Browsers require an
# explicit JavaScript MIME type for ES modules, regardless of OS associations.
TYPES = {".js": "text/javascript; charset=utf-8", ".html": "text/html; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".mp4": "video/mp4",
         ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


def byte_range(header, size):
    if not header:
        return 0, size
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError
    a, b = match.groups()
    start = int(a) if a else max(0, size - int(b))
    stop = min(size, int(b) + 1) if a and b else size
    if start >= stop:
        raise ValueError
    return start, stop


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, session, **kwargs):
        self.session = session
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def _json(self, data, code=200):
        payload = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _file(self, file, cache=False):
        if not file or file.is_symlink() or not file.is_file():
            return self.send_error(404)
        size = file.stat().st_size
        request_range = self.headers.get("Range")
        try:
            start, stop = byte_range(request_range, size)
        except ValueError:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */" + str(size))
            self.end_headers()
            return
        self.send_response(206 if request_range else 200)
        self.send_header("Content-Type", TYPES.get(file.suffix.lower())
                         or mimetypes.guess_type(str(file))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(stop - start))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=3600" if cache else "no-cache")
        if request_range:
            self.send_header("Content-Range", f"bytes {start}-{stop-1}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with file.open("rb") as reader:
            reader.seek(start)
            remaining = stop - start
            try:
                while remaining:
                    chunk = reader.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # Player switched streams or sought elsewhere.

    def _local_request(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        allowed = {f"{name}:{self.server.server_port}" for name in (HOST, "localhost")}
        return (host in allowed and (not origin or origin == "http://" + host)
                and self.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site"))

    def _library(self, discover=False):
        payload = self.session.library(discover)
        payload["platform"] = {"os": desktop.system_name(), "managed_window": self.server.desktop,
                               "personal_import": self.server.personal_import is not None,
                               "artwork": self.server.artwork is not None,
                               "fast_channels": self.server.streams.fast_channels,
                               "ffmpeg": bool(self.server.streams.binary), "live_format": self.server.live_format}
        return self._json(payload)

    def _live(self):
        streams = self.server.streams
        if not self._local_request():
            return self.send_error(403)
        if self.path not in streams.sources:
            return self.send_error(404)
        state = self.session.state()
        if not state["wifi_enabled"] or state["power"] != "ON":
            return self.send_error(409)
        fmt = streams.sources[self.path][1]

        def headers():
            self.send_response(200)
            self.send_header("Content-Type", "video/" + fmt)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Accept-Ranges", "none")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Connection", "close")
            self.end_headers()

        if self.command == "HEAD":
            return headers()
        started = False
        try:
            with streams.connect(self.path, self.connection) as video:
                started = True
                headers()
                while chunk := video.read(65536):
                    self.wfile.write(chunk)
        except OSError:
            if not started:
                self.send_error(503)

    def _window(self):
        if not self.server.desktop or not self._local_request() or self.command != "GET":
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with self.server.window():
            try:
                while not self.server.closing.is_set():
                    self.wfile.write(b": connected\n\n")
                    self.server.closing.wait(1)
            except OSError:
                pass

    def do_GET(self):
        path = urlsplit(self.path).path
        session = self.session
        catalog = session.tv.catalog
        if path.startswith("/live/"):
            return self._live()
        if path == "/api/window":
            return self._window()
        if path == "/api/state":
            return self._json(session.state(guide=True))
        if path == "/api/artwork" and self.server.artwork:
            return self._json(self.server.artwork.status())
        if path == "/api/observation":
            view = parse_qs(urlsplit(self.path).query).get("view", ["full"])[0]
            try:
                return self._json(session.observe(view))
            except Unavailable as exc:
                return self._json({"error": str(exc)}, 400)
        if path == "/api/tools":
            return self._json(session.tools())
        if path == "/api/library":
            # The launchers only need to identify this service. Large libraries
            # can otherwise exceed the launch probe's 1 MiB response limit.
            if urlsplit(self.path).query == "ping=1":
                return self._json({"app": "tv-local"})
            return self._library()
        if path == "/api/model":
            return self._json({"model": session.agent.model, "online": session.agent.online(),
                               "loading": session.agent.loading})
        if path == "/api/events":
            with session.lock:
                events = list(session.events)[:20]
            return self._json(events)
        if path.startswith("/media/"):
            return self._file(catalog.files.get(path), cache=True)
        if path == "/" or path in WEB_PATHS:
            return self._file(WEB / (path[1:] or "index.html"))
        self.send_error(404)

    do_HEAD = do_GET

    def do_POST(self):
        if not self._local_request():
            return self._json({"error": "仅接受本机电视操作"}, 403)
        if self.headers.get_content_type() != "application/json":
            return self._json({"error": "请使用 JSON 请求"}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                return self._json({"error": "无效的请求长度"}, 400)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
            if self.path == "/api/agent":
                return self._json(self.session.converse(body))
            if self.path == "/api/weather":
                return self._json(self.session.weather(body))
            if self.path == "/api/profile":
                return self._json(self.session.configure(body))
            if self.path == "/api/focus":
                return self._json(self.session.focus(body))
            if self.path == "/api/discover":
                return self._library(discover=True)
            if self.path == "/api/artwork" and self.server.artwork:
                try:
                    return self._json(self.server.artwork.configure(body))
                except OSError:
                    return self._json({"error": "无法保存片库设置，请检查本机存储空间"}, 503)
            if self.path == "/api/folder":
                # The native window and the browser share one import destination.
                folder = self.server.personal_import or self.session.tv.catalog.directory
                if body and not (body == {"source": "personal"} and self.server.personal_import):
                    return self._json({"error": "只能打开电视片库目录"}, 400)
                try:
                    if folder.is_symlink():
                        return self._json({"error": "片库目录不能是符号链接"}, 400)
                    folder.mkdir(exist_ok=True, parents=True)
                    desktop.open_media(folder)
                except OSError:
                    return self._json({"error": "请手动打开 " + str(folder)}, 503)
                return self._json({"ok": True})
            if self.path == "/api/remote":
                return self._json(self.session.remote(body))
            if self.path == "/api/position":
                return self._json({"ok": self.session.checkpoint(body)})
            if self.path == "/api/signal":
                return self._json(self.session.signal(body))
            self.send_error(404)
        except Unavailable as exc:
            self._json({"error": str(exc), "receipt": {
                "code": exc.code, "executed": False, "completed": False}}, 400)
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            self._json({"error": "无法识别这个操作", "receipt": {
                "code": "invalid_format", "executed": False, "completed": False}}, 400)


class TVServer(ThreadingHTTPServer):
    request_queue_size = 64
    # Never let a second server steal an occupied port on Windows.
    allow_reuse_address = os.name != "nt"

    def __init__(self, port, session, *, ffmpeg=None, managed_window=False, live_format="auto"):
        self.session = session
        self.personal_import = session.tv.catalog.personal_directory
        self.live_format = live_format
        self.streams = LiveStreams(None if live_format == "hls" else ffmpeg, session.tv.catalog.stations)
        self.desktop = managed_window
        self.closing = threading.Event()
        self.artwork = ArtworkSync(session, self.closing) if session.tv.catalog.artwork_dir else None
        self._windows = 0
        self._window_lock = threading.Lock()
        self._exit_at = None
        super().__init__((HOST, port), partial(Handler, session=session))
        if self.artwork:
            threading.Thread(target=self.artwork.watch, name="TV-import", daemon=True).start()
            threading.Thread(target=self.artwork.run, name="TV-artwork", daemon=True).start()
        if session.tv.catalog.background and session.tv.catalog.inspector:
            threading.Thread(target=self._inspect_media, daemon=True).start()

    def _inspect_media(self):
        """Reading large videos must not delay opening the TV or remote commands."""
        catalog = self.session.tv.catalog
        while not self.closing.is_set():
            with self.session.lock:
                key = catalog.pending.popleft() if catalog.pending else None
            if key is None:
                self.closing.wait(.5)
                continue
            result = catalog.probe(key)
            with self.session.lock:
                catalog.apply_probe(*result)

    @contextmanager
    def window(self):
        # A short grace period lets users reload the last window. Unlike a
        # JavaScript timer this works with background tab throttling.
        with self._window_lock:
            self._windows += 1
            self._exit_at = None
        try:
            yield
        finally:
            with self._window_lock:
                self._windows -= 1
                if not self._windows:
                    self._exit_at = time.monotonic() + 4

    def service_actions(self):
        self.session.tick()
        tv = self.session.tv
        self.streams.reap(offline=not tv.wifi_enabled or tv.power != "ON")
        with self._window_lock:
            if self._exit_at and time.monotonic() >= self._exit_at:
                self._exit_at = None
                # shutdown must run off the serve_forever thread.
                threading.Thread(target=self.shutdown, daemon=True).start()

    def server_close(self):
        self.closing.set()
        self.streams.reap(close=True)
        super().server_close()


def new_server(port, session, **options):
    return TVServer(port, session, **options)


def model_process(args, port, log_name="llama.log"):
    if args.connect_port or getattr(args, "no_model", False):
        return None
    home = getattr(args, "home", HOME)
    binary = desktop.executable("llama-server", home, args.engine)
    if not binary or not args.weights.is_file():
        print("本机模型未就绪，遥控器可用。用 tv --doctor 查看缺少的文件。", flush=True)
        return None
    logs = home / "logs"
    try:
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / log_name).open("wb") as out:
            return subprocess.Popen([
                str(binary), "--offline", "--host", HOST, "--port", str(port), "--no-ui",
                "-m", str(args.weights.resolve()), "--alias", args.model, "-c", "4096", "-np", "1",
                "-b", "512", "-ub", "256", "--reasoning", "off", "-ngl", str(getattr(args, "gpu_layers", 99)),
            ], stdin=subprocess.DEVNULL, stdout=out, stderr=out, **desktop.child_options())
    except OSError as exc:
        print("本地推理引擎未启动，仍可使用遥控器。", exc, flush=True)
        return None


@contextmanager
def running_model(args, log_name="llama.log"):
    """The app and the command suite share the engine options and lifetime."""
    port = args.connect_port
    if not port and not getattr(args, "no_model", False):
        with socket.socket() as probe:
            probe.bind((HOST, 0))
            port = probe.getsockname()[1]
    process = model_process(args, port, log_name)
    try:
        yield LocalAgent(port if args.connect_port or process else None, args.model, process=process)
    finally:
        stop_process(process)


def media_source(home, explicit):
    """Only interactive TV combines both folders. An explicit --media stands alone."""
    if explicit is not None:
        return explicit.expanduser().resolve(), None
    # A local standalone .app has a private code bundle and a separate writable
    # profile. Its local pointer is outside the package and is never distributed.
    pointer = home / "runtime" / "personal_library.txt"
    project = desktop.PROJECT_ROOT
    personal = (project if home == (project / "outputs/television").resolve() else home) / "media_sensitive"
    try:
        path = Path(pointer.read_text(encoding="utf-8").strip()).expanduser()
        if path.is_absolute() and path.name == "media_sensitive":
            personal = path
    except (OSError, UnicodeError, RuntimeError):
        pass
    return (home / "media").resolve(), personal


def options(argv=None):
    parser = argparse.ArgumentParser(description="SparkLabTV 本机电视与本地智能体")
    parser.add_argument("--port", type=int, default=8767, help="本机服务端口，0 表示自动选择")
    parser.add_argument("--home", type=Path, default=HOME, help="片库、模型、工具及设置所在的目录")
    parser.add_argument("--media", type=Path, help="只读取指定目录，默认合并自用影片和内置影片")
    parser.add_argument("--preferences", type=Path, help="指定单独的收藏、进度与设置文件")
    parser.add_argument("--stations", type=Path, help="本机授权直播源 JSON 频道表")
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--model", default=MODEL)
    add_policy_args(parser, "app")
    parser.add_argument("--observation", choices=VIEWS, default="legacy", help="助手观测，默认沿用原屏幕提示")
    parser.add_argument("--history", choices=HISTORY, default="clarify", help="上下文，默认仅续接真实追问")
    parser.add_argument("--engine", type=Path, help="本机 llama-server 可执行文件")
    parser.add_argument("--gpu-layers", type=int, default=99, help="卸载至 GPU 的模型层数，0 表示 CPU")
    parser.add_argument("--ffmpeg", type=Path, default=os.getenv("FFMPEG") or None,
                        help="为不支持原生 HLS 的浏览器指定已有 FFmpeg")
    parser.add_argument("--live-format", choices=("auto", "hls", "mp4", "webm"), default="auto",
                        help="直播播放方式，自动模式对兼容的直连台优先尝试快速起播，MP4 和 WebM 需本机 FFmpeg")
    model = parser.add_mutually_exclusive_group()
    model.add_argument("--connect-port", type=int, help="使用已有的本机 llama-server")
    model.add_argument("--no-model", action="store_true", help="只用遥控器，不启动本机模型")
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--open", action="store_true", help="在浏览器打开，服务持续运行到 Ctrl+C")
    window.add_argument("--desktop", action="store_true", help="打开电视窗口，最后一个窗口关闭后退出")
    window.add_argument("--no-open", action="store_true", help="只启动本地服务")
    parser.add_argument("--doctor", action="store_true", help="输出本机配置检查并退出，不下载任何资源")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535 or (args.connect_port is not None and not 1 <= args.connect_port <= 65535):
        parser.error("端口号无效")
    if args.gpu_layers < 0:
        parser.error("--gpu-layers 不能小于 0")
    args.home = args.home.expanduser().resolve()
    args.media, args.personal_import = media_source(args.home, args.media)
    args.weights = (args.weights or args.home / "models" / (MODEL + ".gguf")).expanduser().resolve()
    runtime = args.home / "runtime"
    args.previous_preferences = ()
    if args.preferences is None and args.personal_import:
        args.preferences = runtime / "library_preferences.json"
        args.previous_preferences = (runtime / "preferences.json", runtime / "personal_preferences.json")
    elif args.preferences is None and args.media == (args.home / "media").resolve():
        args.preferences = runtime / "preferences.json"
    elif args.preferences is None and args.media.name == "media_sensitive":
        args.preferences = runtime / "personal_preferences.json"
    return args


def already_running(port):
    conn = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        conn.request("GET", "/api/library?ping=1")
        response = conn.getresponse()
        return response.status == 200 and json.loads(response.read(1024 * 1024)).get("app") == "tv-local"
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False
    finally:
        conn.close()


def main(argv=None):
    args = options(argv)
    if args.doctor:
        desktop.describe(args)
        return
    source_file = args.stations or args.home / "runtime" / "stations.json"
    stations = STATIONS
    if args.stations or source_file.exists():
        try:
            stations = with_local_stations(source_file, reserved=PLAYLIST_KEYS)
        except (ValueError, OSError) as exc:
            if args.stations:
                raise SystemExit(str(exc)) from exc
            print("自选频道表未加载，使用内置频道。", exc, flush=True)
    ffmpeg = desktop.executable("ffmpeg", args.home, args.ffmpeg)
    try:
        catalog = Catalog(args.media, stations=stations, personal_directory=args.personal_import, ffmpeg=ffmpeg,
                          cache=args.home / "runtime" / "media-cache", background=True,
                          artwork_dir=args.home / "runtime" / "artwork")
        tv = Television(catalog, args.preferences, previous_preferences=args.previous_preferences)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"片库或设置无法读取，请检查 --home 和 --media。{exc}") from exc
    try:
        policy = factory(args.strategy, args.adapter)()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    session = TVEnvironment(tv, profile=InputProfile(args.observation, args.history),
                            policy=policy, event_limit=256)
    try:
        server = new_server(args.port, session, ffmpeg=ffmpeg, managed_window=args.desktop,
                            live_format=args.live_format)
    except OSError as exc:
        if (args.open or args.desktop) and already_running(args.port):
            url = f"http://{HOST}:{args.port}/"
            print("打开已经启动的 SparkLabTV", url, flush=True)
            desktop.open_tv(url, args.desktop)
            return
        raise SystemExit(f"无法监听本机端口 {args.port}，可用 --port 0 自动选取空闲端口。{exc}") from exc
    with server, running_model(args) as agent:
        session.agent = agent
        url = f"http://{HOST}:{server.server_port}/"
        try:
            print("电视主页", url, "　按 Ctrl+C 退出服务", flush=True)
            if args.open or args.desktop:
                if not desktop.open_tv(url, args.desktop):
                    print("未自动打开窗口，请在本机浏览器访问上面的地址。", flush=True)
            signal.signal(signal.SIGTERM, exit_server)
            if hasattr(signal, "SIGBREAK"):
                signal.signal(signal.SIGBREAK, exit_server)
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def exit_server(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    main()
