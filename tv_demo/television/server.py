"""Local TV app with seekable media, device API and a managed llama.cpp process."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
from urllib.parse import urlsplit
import webbrowser

from tv_demo import PROJECT_ROOT
from .agent import LocalAgent
from .broadcasts import STATIONS, with_local_stations
from .catalog import PLAYLIST_KEYS, Catalog
from .device import Television, Unavailable
from .session import Session

HOME = PROJECT_ROOT / "outputs" / "television"
WEB = Path(__file__).with_name("web")
MODEL = "Qwen3-0.6B-Q8_0"
HOST = "127.0.0.1"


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
        if not file or not file.is_file():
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
        self.send_header("Content-Type", mimetypes.guess_type(str(file))[0] or "application/octet-stream")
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

    def do_GET(self):
        path = urlsplit(self.path).path
        session = self.session
        catalog = session.tv.catalog
        if path == "/api/state":
            return self._json(session.state(guide=True))
        if path == "/api/library":
            return self._json(session.library())
        if path == "/api/model":
            return self._json({"model": session.agent.model, "online": session.agent.online()})
        if path == "/api/events":
            with session.lock:
                events = list(session.events)
            return self._json(events)
        if path.startswith("/media/"):
            return self._file(catalog.files.get(path), cache=True)
        if path in ("/", "/index.html", "/tv.css", "/tv.js", "/icons.js", "/logo.svg",
                    "/programmes.js", "/guide.js", "/timer.js", "/broadcast.js", "/television.css",
                    "/collections.js", "/collections.css", "/channel_picker.js"):
            return self._file(WEB / (path[1:] or "index.html"))
        self.send_error(404)

    do_HEAD = do_GET

    def do_POST(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        allowed = {f"{name}:{self.server.server_port}" for name in (HOST, "localhost")}
        if host not in allowed or (origin and origin != "http://" + host):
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
            if self.path == "/api/compare":
                return self._json(self.session.compare(body))
            if self.path == "/api/discover":
                return self._json(self.session.library(discover=True))
            if self.path == "/api/remote":
                return self._json(self.session.remote(body))
            if self.path == "/api/position":
                return self._json({"ok": self.session.checkpoint(body)})
            if self.path == "/api/signal":
                return self._json(self.session.signal(body))
            self.send_error(404)
        except Unavailable as exc:
            self._json({"error": str(exc)}, 400)
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            self._json({"error": "无法识别这个操作"}, 400)


class TVServer(ThreadingHTTPServer):
    def __init__(self, port, session):
        self.session = session
        super().__init__((HOST, port), partial(Handler, session=session))

    def service_actions(self):
        self.session.tick()


def new_server(port, session):
    return TVServer(port, session)


def model_process(args, port, log_name="llama.log"):
    if args.connect_port:
        return None
    local = HOME / "bin/llama/llama-server"
    binary = args.engine or (local if local.is_file() else shutil.which("llama-server") or local)
    if not Path(binary).is_file() or not args.weights.is_file():
        print("未找到本机模型或 llama-server，遥控器可用。启动说明见 README。", flush=True)
        return None
    logs = HOME / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / log_name).open("w") as out:
        return subprocess.Popen([
            str(binary), "--offline", "--host", HOST, "--port", str(port), "--no-ui",
            "-m", str(args.weights), "--alias", args.model, "-c", "4096", "-np", "1",
            "-b", "512", "-ub", "256", "--reasoning", "off", "-ngl", "99",
        ], stdin=subprocess.DEVNULL, stdout=out, stderr=out)


@contextmanager
def running_model(args, log_name="llama.log"):
    """The app and the command suite share the engine options and lifetime."""
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        port = args.connect_port or probe.getsockname()[1]
    process = model_process(args, port, log_name)
    try:
        yield LocalAgent(port, args.model)
    finally:
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    parser = argparse.ArgumentParser(description="本机电视与本地智能体")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--media", type=Path, default=HOME / "media")
    parser.add_argument("--preferences", type=Path, help="指定单独的收藏、进度与设置文件")
    parser.add_argument("--stations", type=Path, help="本机授权直播源 JSON 频道表")
    parser.add_argument("--weights", type=Path, default=HOME / "models" / (MODEL + ".gguf"))
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--connect-port", type=int, help="使用已有的本机 llama-server")
    parser.add_argument("--open", action="store_true", help="打开电视主页")
    args = parser.parse_args()
    url = f"http://{HOST}:{args.port}/"
    preferences = args.preferences
    if preferences is None and args.media.resolve() == (HOME / "media").resolve():
        preferences = HOME / "runtime" / "preferences.json"
    source_file = args.stations or HOME / "runtime" / "stations.json"
    stations = STATIONS
    if args.stations or source_file.exists():
        try:
            stations = with_local_stations(source_file, reserved=PLAYLIST_KEYS)
        except (ValueError, OSError) as exc:
            if args.stations:
                parser.error(str(exc))
            print("自选频道表未加载，使用内置频道。", exc, flush=True)
    tv = Television(Catalog(args.media, stations=stations), preferences)
    session = Session(tv, None)
    try:
        server = new_server(args.port, session)
    except OSError:
        if args.open:
            import http.client
            conn = http.client.HTTPConnection(HOST, args.port, timeout=2)
            conn.request("GET", "/api/library")
            if json.loads(conn.getresponse().read()).get("app") == "tv-local":
                webbrowser.open(url)
                return
        raise
    with server, running_model(args) as agent:
        session.agent = agent
        try:
            print("电视主页", url, flush=True)
            if args.open:
                webbrowser.open(url)
            signal.signal(signal.SIGTERM, lambda *_: exit_server())
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def exit_server():
    raise KeyboardInterrupt


if __name__ == "__main__":
    main()
