"""Optional on-device HLS playback for browsers without native HLS support."""
from __future__ import annotations

from contextlib import contextmanager
import select
import socket
import subprocess
import threading
import time

from .broadcasts import STATIONS
from .desktop import child_options
from .quick_hls import SegmentFeed, StationBuffer


WARM_SECONDS = 20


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
        # Only the built-in primary feeds are warmed. Manual tuning and random
        # selection eligibility are independent of how a station is buffered.
        self.fast_channels = [s.id for s in stations if binary and s in STATIONS]
        self._primary = {}
        for station in stations:
            if station.id in self.fast_channels:
                self._primary[f"/live/{station.id}/0.fmp4"] = station.streams[0]
                for index, url in enumerate(station.streams):
                    self.sources[f"/live/{station.id}/{index}.fmp4"] = (url, "mp4")
        self._lock = threading.Lock()
        self._active = {}
        self._closed = False
        self._buffers = {}
        self._viewers = 0
        self._expires = None

    def _subscribe(self, path):
        # The first real playback request starts all receivers, selected one
        # first. Listing channels, HEAD and offline evaluation never reach here.
        if not self._buffers:
            self._buffers = {key: StationBuffer(url) for key, url in self._primary.items()}
            self._buffers[path].start()
            for key, channel in self._buffers.items():
                if key != path:
                    channel.start()
        self._viewers += 1
        self._expires = None
        return self._buffers[path].reader()

    @contextmanager
    def connect(self, path, connection):
        url, fmt = self.sources[path]
        piped = path.endswith(".fmp4")
        feed = None
        with self._lock:
            if self._closed or len(self._active) >= 4:
                raise OSError("No available decoder")
            child = subprocess.Popen(stream_command(self.binary, url, fmt, piped=piped),
                                     stdin=subprocess.PIPE if piped else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                                     **child_options())
            if piped:
                feed = self._subscribe(path) if path in self._primary else SegmentFeed(url)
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
                if path in self._primary:
                    self._viewers -= 1
                    if not self._viewers and self._buffers:
                        self._expires = time.monotonic() + WARM_SECONDS
            child.stdout.close()
            stop_process(child)

    def reap(self, *, offline=False, close=False):
        # A station can stall while probing. Stop it even if the handler is
        # still blocked reading its first frame when a user changes channel.
        with self._lock:
            if close:
                self._closed = True
            expired = self._expires is not None and time.monotonic() >= self._expires
            if offline or close or expired:
                for channel in self._buffers.values():
                    channel.stop()
                self._buffers.clear()
                self._expires = None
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
