"""Background artwork for the interactive personal library, never for evaluations."""
from __future__ import annotations

import http.client
import json
import time

from . import artwork
from .media import COVERS, VIDEO, atomic_write, walk_media


def _load(path):
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(value, ensure_ascii=False).encode())


# Bad provider responses are recoverable. Keep the local frame available.
LOOKUP_ERRORS = (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError)


class ArtworkSync:
    """One bounded worker. No network or video decoding under the device lock."""
    def __init__(self, session, closing):
        self.session = session
        self.catalog = session.tv.catalog
        self.closing = closing
        self.root = self.catalog.artwork_dir
        self.config = self.root / "settings.json"
        self.enabled = _load(self.config).get("enabled") is True
        self.generation = 0
        self.current = None
        self.matches = {}
        self.previous = self.stable = None

    def _online(self):
        device = self.session.tv.tv
        return self.enabled and not self.closing.is_set() and device.wifi_enabled and device.power == "ON"

    def _record(self, query):
        if query not in self.matches:
            self.matches[query] = _load(self.root / query.key / "match.json")
        return self.matches[query]

    def status(self):
        with self.session.lock:
            pending, choices, failed, partial, unmatched = 0, [], 0, 0, 0
            for query in self.catalog.art_requests:
                record = self._record(query)
                if record.get("choices"):
                    choices.append({"key": query.key, "title": query.title, "items": record["choices"]})
                elif record.get("retry", 0) <= time.time():
                    pending += 1
                elif record.get("reason") == "partial":
                    partial += 1
                elif record.get("reason") == "unmatched":
                    unmatched += 1
                else:
                    failed += 1
            return {"enabled": self.enabled, "online": self._online(), "pending": pending,
                    "current": self.current.title if self.current and self.enabled else "",
                    "choices": choices if self.enabled else [], "failed": failed, "partial": partial,
                    "unmatched": unmatched, "cached": self.catalog.cached_art}

    def configure(self, body):
        with self.session.lock:
            if set(body) == {"enabled"} and type(body["enabled"]) is bool:
                _save(self.config, body)
                self.enabled = body["enabled"]
                self.generation += 1
            elif self.enabled and set(body) == {"key", "id"}:
                query = next((q for q in self.catalog.art_requests if q.key == body["key"]), None)
                if not query or body["id"] not in [x["id"] for x in self._record(query).get("choices", [])]:
                    raise ValueError("请从当前候选中选择")
                self._remember(query, {"id": body["id"]})
            elif self.enabled and body == {"retry": True} and body["retry"] is True:
                for query in self.catalog.art_requests:
                    record = self._record(query)
                    if record.get("retry") and not record.get("choices"):
                        self._remember(query, {"id": record.get("id", "")})
            else:
                raise ValueError("未知片库操作")
            return self.status()

    def _remember(self, query, record):
        _save(self.root / query.key / "match.json", record)
        self.matches[query] = record

    def _watch(self):
        """Wait for two equal snapshots so a file being copied isn't probed immediately."""
        root = self.catalog.personal_directory
        if root.is_symlink():
            return
        files = []
        for path in walk_media(root, VIDEO + COVERS):
            stat = path.stat()
            files.append((path, stat.st_size, stat.st_mtime_ns))
        if files != self.previous:
            self.previous = files
            return
        if files != self.stable:
            self.session.library(discover=True)
            self.stable = files

    def _work(self, query, missing, generation):
        # A reply returning after opt-out must not enqueue more requests or update the cache.
        def allowed():
            return generation == self.generation and self._online()

        def remember(record):
            with self.session.lock:
                if not allowed():
                    raise artwork.Paused
                self._remember(query, record)

        record = self._record(query)
        ident = record.get("id", "")

        def retry_later():
            delays = (20, 120, 900, 10800)
            attempts = min(record.get("attempts", 0), len(delays) - 1)
            remember({"id": ident, "reason": "failed", "attempts": attempts + 1,
                      "retry": time.time() + delays[attempts]})

        try:
            if not ident:
                ident, choices = artwork.candidates(query, allowed)
                if not ident:
                    remember({"choices": choices, "reason": "unmatched", "retry": time.time() + 7 * 86400})
                    return
                remember({"id": ident})
            unavailable = failed = False
            for field in artwork.IMAGES:
                if not allowed():
                    raise artwork.Paused
                if field not in missing or field not in self.catalog.art_requests.get(query, ()):
                    continue
                try:
                    suffix, raw = artwork.download(ident, field, allowed)
                    if not allowed():
                        raise artwork.Paused
                    atomic_write(self.root / query.key / (field + suffix), raw)
                except artwork.NotFound:
                    unavailable = True
                except LOOKUP_ERRORS:
                    failed = True
            if failed:
                retry_later()
            elif unavailable:
                remember({"id": ident, "reason": "partial", "retry": time.time() + 7 * 86400})
        except (artwork.NotFound, *LOOKUP_ERRORS):
            retry_later()

    def process_one(self):
        with self.session.lock:
            if not self._online():
                return
            for query, missing in self.catalog.art_requests.items():
                record = self._record(query)
                if not record.get("choices") and record.get("retry", 0) <= time.time():
                    break
            else:
                return
            self.current = query
            generation = self.generation
        try:
            self._work(query, missing, generation)
        except artwork.Paused:
            pass
        finally:
            with self.session.lock:
                self.current = None
                self.catalog.refresh_art(only=query)

    def watch(self):
        """Discover new videos independently of slow network requests."""
        while not self.closing.is_set():
            try:
                if self.session.tv.tv.power == "ON":
                    self._watch()
            except OSError:
                # A file may be renamed between discovery and stat.
                self.previous = None
            self.closing.wait(3)

    def run(self):
        while not self.closing.is_set():
            try:
                self.process_one()
            except OSError:
                # A drive can disappear while copying. Leave playback and the UI running.
                self.closing.wait(10)
            self.closing.wait(1)
