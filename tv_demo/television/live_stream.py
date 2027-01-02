"""Optional on-device HLS playback for browsers without native HLS support."""
from __future__ import annotations

from contextlib import contextmanager
import select
import socket
import subprocess
import threading

from .broadcasts import STATIONS
from .desktop import child_options
from .quick_hls import SegmentFeed


def stream_command(binary, url, container, *, piped=False):
    # The URL comes only from the local station catalogue, never the HTTP request.
    # Give FFmpeg network input and a single stdout sink, with no local file input.
    command = [str(binary), "-nostdin", "-loglevel", "error"]
    if piped:
        command += ["-protocol_whitelist", "pipe", "-f", "mpegts", "-probesize", "384000",
                    "-analyzeduration", "300000", "-max_probe_packets", "128", "-i", "pipe:0"]
    else:
        command += ["-rw_timeout", "12000000", "-protocol_whitelist", "https,tls,tcp,http,crypto", "-i", url]
    command += ["-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", "-ac", "2"]
    if container == "mp4":
        # Retain the broadcaster's H.264 bitstream. Fragmentation permits playback
        # before the end of an unbounded stream and requires no seekable file.
        command += ["-c:v", "copy", "-c:a", "aac", "-movflags",
                    "frag_keyframe+empty_moov+default_base_moof", "-frag_duration", "350000" if piped else "1000000"]
        if piped:
            command += ["-max_interleave_delta", "350000", "-flush_packets", "1"]
    elif container == "webm":
        # Linux browser builds without H.264 need a different codec.
        command += ["-vf", "scale='min(960,iw)':-2", "-c:v", "libvpx", "-deadline", "realtime",
                    "-cpu-used", "8", "-threads", "3", "-b:v", "1600k", "-g", "48",
                    "-c:a", "libopus", "-cluster_time_limit", "1000", "-live", "1"]
    else:
        raise ValueError("Unsupported stream type")
    return command + ["-f", container, "pipe:1"]


def stop_process(process):
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    except ProcessLookupError:
        pass


class LiveStreams:
    """One short-lived process per active decoder, no recordings or public relay."""

    def __init__(self, binary, stations):
        self.binary = binary
        stations = tuple(stations)
        self.sources = {
            f"/live/{station.id}/{index}.{fmt}": (url, fmt)
            for station in stations for index, url in enumerate(station.streams)
            for fmt in ("mp4", "webm")
        } if binary else {}
        self.fast_channels = [s.id for s in stations if binary and s.surfable and s in STATIONS]
        for station in stations:
            if station.id in self.fast_channels:
                for index, url in enumerate(station.streams):
                    self.sources[f"/live/{station.id}/{index}.fmp4"] = (url, "mp4")
        self._lock = threading.Lock()
        self._active = {}
        self._closed = False

    @contextmanager
    def connect(self, path, connection):
        url, fmt = self.sources[path]
        feed = SegmentFeed(url) if path.endswith(".fmp4") else None
        with self._lock:
            if self._closed or len(self._active) >= 4:
                raise OSError("No available decoder")
            child = subprocess.Popen(stream_command(self.binary, url, fmt, piped=bool(feed)),
                                     stdin=subprocess.PIPE if feed else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                                     **child_options())
            self._active[child] = (connection, feed)
        try:
            if feed:
                threading.Thread(target=feed.run, args=(child.stdin,), daemon=True).start()
            yield child.stdout
        finally:
            if feed:
                feed.cancel()
            with self._lock:
                self._active.pop(child, None)
            child.stdout.close()
            stop_process(child)

    def reap(self, *, offline=False, close=False):
        # A station can stall while probing. Stop it even if the handler is
        # still blocked reading its first frame when a user changes channel.
        with self._lock:
            if close:
                self._closed = True
            active = list(self._active.items())
        for child, (connection, feed) in active:
            drop = offline or close
            if not drop:
                try:
                    if select.select([connection], [], [], 0)[0]:
                        drop = not connection.recv(1, socket.MSG_PEEK)
                except (OSError, ValueError):
                    drop = True
            if drop and feed:
                feed.cancel()
            if drop and child.poll() is None:
                if close:
                    stop_process(child)
                else:
                    try:
                        child.terminate()
                    except ProcessLookupError:
                        pass
