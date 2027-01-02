"""Feed plain, same-origin live MPEG-TS to the local remuxer over one TLS session."""
from __future__ import annotations

from collections import deque
import http.client
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit


# Bound in-flight data even if an origin stops delimiting its segments.
MAX_SEGMENT_BYTES = 8 * 1024 * 1024


def _write(pipe, chunk):
    pending = memoryview(chunk)
    while pending:
        sent = pipe.write(pending)
        if not sent:
            raise BrokenPipeError
        pending = pending[sent:]


class SegmentFeed:
    """Limited to built-in feeds. Other HLS features stay with the native player."""

    def __init__(self, url):
        self.url = url
        self.origin = urlsplit(url).netloc
        self.stopped = threading.Event()
        self.connection = http.client.HTTPSConnection(self.origin, timeout=8)

    def cancel(self):
        self.stopped.set()
        sock = self.connection.sock
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _get(self, url):
        part = urlsplit(url)
        if part.scheme != "https" or part.netloc != self.origin or part.username is not None:
            raise ValueError("Unsupported HLS origin")
        path = part.path + ("?" + part.query if part.query else "")
        # A CDN may retire a keep-alive between playlist updates. Only retry
        # before receiving a body, never duplicate a partially supplied segment.
        for attempt in range(2):
            if self.stopped.is_set():
                raise InterruptedError
            try:
                self.connection.request("GET", path)
                response = self.connection.getresponse()
                break
            except (OSError, http.client.HTTPException):
                self.connection.close()
                if attempt:
                    raise
        if response.status != 200:
            response.close()
            raise ValueError("Unavailable HLS resource")
        return response

    def _playlist(self):
        for _ in range(2):
            with self._get(self.url) as response:
                data = response.read(256 * 1024 + 1)
            if len(data) > 256 * 1024 or not data.startswith(b"#EXTM3U"):
                raise ValueError("Unsupported HLS playlist")
            lines = [s.strip() for s in data.decode("utf-8").splitlines() if s.strip()]
            if any(s.startswith(("#EXT-X-KEY:", "#EXT-X-MAP:", "#EXT-X-BYTERANGE:",
                                 "#EXT-X-ENDLIST", "#EXT-X-MEDIA:")) for s in lines):
                raise ValueError("Use native HLS")
            urls = [urljoin(self.url, s) for s in lines if not s.startswith("#")]
            if not urls:
                raise ValueError("Empty playlist")
            choices = [s for s in lines if s.startswith("#EXT-X-STREAM-INF:")]
            if not choices:
                start = next((int(s.split(":")[1]) for s in lines if s.startswith("#EXT-X-MEDIA-SEQUENCE:")), 0)
                duration = next((int(s.split(":")[1]) for s in lines if s.startswith("#EXT-X-TARGETDURATION:")), 4)
                return start, urls, max(1, min(4, duration / 2))
            self.url = next((u for u, info in zip(urls, choices) if "x720" in info), urls[0])
        raise ValueError("Nested master playlist")

    def chunks(self):
        """Yield transport packets immediately, and None at each complete segment."""
        sequence = None
        progress = time.monotonic()
        try:
            while not self.stopped.is_set():
                started = time.monotonic()
                start, urls, delay = self._playlist()
                if sequence is None:
                    sequence = start + max(0, len(urls) - 2)
                if not start <= sequence <= start + len(urls):
                    raise ValueError("Live playlist jumped")
                for url in urls[sequence - start:]:
                    with self._get(url) as segment:
                        size = 0
                        while chunk := segment.read1(65536):
                            if self.stopped.is_set():
                                return
                            if not size and chunk[0] != 0x47:
                                raise ValueError("Expected MPEG-TS")
                            size += len(chunk)
                            if size > MAX_SEGMENT_BYTES:
                                raise ValueError("Oversized segment")
                            yield chunk
                        if not size or segment.length:
                            raise ValueError("Incomplete segment")
                    yield None
                    progress = time.monotonic()
                    sequence += 1
                if time.monotonic() - progress > 22:
                    raise ValueError("Stalled playlist")
                self.stopped.wait(max(.25, delay - (time.monotonic() - started)))
        finally:
            self.connection.close()

    def run(self, pipe):
        """One-off alternate sources bypass the shared primary cache."""
        try:
            with pipe:
                for chunk in self.chunks():
                    if chunk:
                        _write(pipe, chunk)
        except (OSError, http.client.HTTPException, ValueError):
            pass  # EOF lets the player fall back to the same channel via native HLS.


class StationBuffer:
    """One downloader, two complete compressed segments and a partial live edge."""

    def __init__(self, url):
        self.url = url
        self._changed = threading.Condition()
        self._stopped = threading.Event()
        self._source = None
        self._ready = deque(maxlen=2)
        self._partial = []
        self._count = 0
        self._generation = 0

    def start(self):
        threading.Thread(target=self._receive, name="TV-HLS", daemon=True).start()

    def _receive(self):
        retry = 1
        while not self._stopped.is_set():
            source = SegmentFeed(self.url)
            with self._changed:
                if self._stopped.is_set():
                    return
                self._source = source
            try:
                for chunk in source.chunks():
                    with self._changed:
                        if self._stopped.is_set():
                            return
                        if chunk is None:
                            self._ready.append(self._partial)
                            self._partial = []
                            self._count += 1
                            retry = 1
                        else:
                            self._partial.append(chunk)
                        self._changed.notify_all()
            except (OSError, http.client.HTTPException, ValueError):
                pass
            finally:
                with self._changed:
                    self._source = None
                    self._reset()
            # A broken station must not make other channels wait or retry in a loop.
            self._stopped.wait(retry)
            retry = min(16, 2 * retry)

    def _reset(self):
        self._ready.clear()
        self._partial = []
        self._generation += 1
        self._changed.notify_all()

    def stop(self):
        with self._changed:
            self._stopped.set()
            source = self._source
            self._reset()
        if source:
            source.cancel()

    def reader(self):
        return BufferReader(self)


class BufferReader:
    """A foreground remuxer can disconnect without stopping its station."""

    def __init__(self, buffer):
        self.buffer = buffer
        self.cancelled = False

    def cancel(self):
        with self.buffer._changed:
            self.cancelled = True
            self.buffer._changed.notify_all()

    def run(self, pipe):
        buf = self.buffer
        try:
            with pipe:
                with buf._changed:
                    generation = buf._generation
                    sequence = buf._count - len(buf._ready)
                offset = 0
                while True:
                    with buf._changed:
                        if self.cancelled or buf._stopped.is_set() or generation != buf._generation:
                            return
                        index = sequence - buf._count
                        if index < -len(buf._ready):
                            return  # Slow reader fell behind. Never splice unrelated segments.
                        segment = buf._ready[index] if index < 0 else buf._partial
                        if offset == len(segment):
                            if index < 0:
                                sequence += 1
                                offset = 0
                            else:
                                buf._changed.wait()
                            continue
                        chunk = segment[offset]
                        offset += 1
                    # A slow decoder must never hold the producer lock.
                    _write(pipe, chunk)
        except OSError:
            pass
