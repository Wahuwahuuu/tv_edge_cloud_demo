"""Exercise a real FFmpeg and browser-compatible formats against a local test HLS feed."""
import argparse
from functools import partial
from http.client import HTTPConnection
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tv_demo.television import desktop, server
from tv_demo.television.agent import LocalAgent
from tv_demo.television.broadcasts import Station
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television
from tv_demo.television.live_stream import stream_command
from tv_demo.television.session import TVEnvironment


class Feed(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def exercise(binary, root, runtime=None):
    cmd = [str(binary), "-nostdin", "-hide_banner", "-loglevel", "error"]
    playlist = root / "signal.m3u8"
    subprocess.run(cmd + [
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12", "-f", "lavfi", "-i", "sine=frequency=440",
        "-t", "3", "-c:v", "libx264", "-preset", "ultrafast", "-g", "12", "-c:a", "aac",
        "-f", "hls", "-hls_time", "1", "-hls_list_size", "0", str(playlist)
    ], timeout=25, check=True)
    with ThreadingHTTPServer((server.HOST, 0), partial(Feed, directory=str(root))) as feed:
        Thread(target=feed.serve_forever, daemon=True).start()
        channel = Station("sample", "81", "测试信号", "本机", "验收",
                          (f"http://127.0.0.1:{feed.server_port}/signal.m3u8",))
        tv = Television(Catalog(root / "测试片库", stations=[channel]))
        with server.new_server(0, TVEnvironment(tv, LocalAgent(None)), ffmpeg=runtime or binary) as app:
            Thread(target=app.serve_forever, daemon=True).start()
            try:
                for kind in ("mp4", "webm", "fmp4"):
                    if kind == "fmp4":
                        segments = b"".join((root / name).read_bytes()
                                            for name in playlist.read_text().splitlines()
                                            if name.endswith(".ts"))
                        video = subprocess.run(stream_command(runtime or binary, "", "mp4", piped=True),
                                               input=segments, stdout=subprocess.PIPE,
                                               timeout=20, check=True).stdout
                    else:
                        video = read_stream(app, kind)
                    # Count actual decoded frames, not HTTP status or a metadata header.
                    decoded = subprocess.run(cmd + [
                        "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
                        "-progress", "pipe:1"
                    ], input=video, stdout=subprocess.PIPE, timeout=20, check=True)
                    frames = [int(s.split("=")[1]) for s in decoded.stdout.decode().splitlines()
                              if s.startswith("frame=")]
                    assert frames and frames[-1] >= 30, frames
                    print(kind, frames[-1], "frames + audio")
            finally:
                app.shutdown()
                feed.shutdown()


def read_stream(app, kind):
    conn = HTTPConnection(server.HOST, app.server_port, timeout=30)
    try:
        conn.request("GET", f"/live/sample/0.{kind}")
        response = conn.getresponse()
        assert response.status == 200 and response.getheader("Content-Type") == "video/" + kind
        return response.read()
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, help="Test this live binary using a full FFmpeg for test media")
    args = parser.parse_args()
    ffmpeg = desktop.executable("ffmpeg", desktop.data_home(), os.getenv("FFMPEG"))
    if ffmpeg is None:
        raise SystemExit("本机未配置 FFmpeg")
    with TemporaryDirectory(prefix="tv-hls-") as tmp:
        exercise(ffmpeg, Path(tmp), args.runtime.resolve() if args.runtime else None)
