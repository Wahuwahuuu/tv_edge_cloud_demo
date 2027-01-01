"""Feed plain, same-origin live MPEG-TS to the local remuxer over one TLS session."""
from __future__ import annotations

import http.client
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit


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

    def run(self, pipe):
        sequence = None
        try:
            with pipe:
                while not self.stopped.is_set():
                    started = time.monotonic()
                    start, urls, delay = self._playlist()
                    if sequence is None:
                        # Start on a complete segment, with one more already
                        # available while the broadcaster publishes the next.
                        sequence = start + max(0, len(urls) - 2)
                    if not start <= sequence <= start + len(urls):
                        return
                    for url in urls[sequence - start:]:
                        with self._get(url) as segment:
                            first = True
                            while chunk := segment.read1(65536):
                                if first and chunk[0] != 0x47:
                                    raise ValueError("Expected MPEG-TS")
                                first = False
                                pending = memoryview(chunk)
                                while pending:
                                    if self.stopped.is_set():
                                        return
                                    sent = pipe.write(pending)
                                    if not sent:
                                        return
                                    pending = pending[sent:]
                            if first or segment.length:
                                return
                        sequence += 1
                    # A slow transfer already consumed part of the refresh
                    # interval. Don't add a full extra wait behind it.
                    self.stopped.wait(max(.25, delay - (time.monotonic() - started)))
        except (OSError, http.client.HTTPException, ValueError):
            # EOF tells the viewer to retry this same station via native HLS.
            pass
        finally:
            self.connection.close()
