"""Local media layout and cached, offline inspection. No dialogue parsing here."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import blake2s
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata

from .desktop import child_options

VIDEO = (".mp4", ".m4v", ".mov", ".webm")
COVERS = (".jpg", ".png", ".webp")
NUMERAL = r"[0-9零〇一二两三四五六七八九十百千]+"
SEASON = re.compile(rf"^(?:第\s*({NUMERAL})\s*季|(?:season|s)[ ._-]*(\d+))", re.I)
SEASON_EP = re.compile(r"s(\d+)[ ._-]*e(\d+)", re.I)
EPISODE = re.compile(rf"第\s*({NUMERAL})\s*[集话回]|(?:ep?|episode)[ ._-]*(\d+)|^(\d+)(?!\d)", re.I)


def number(text):
    """Numbers in folder/file labels and typed catalogue arguments only."""
    if text.isdecimal():
        return int(text) if len(text) <= 8 else 0
    digits = "零一二三四五六七八九"
    result = current = 0
    for char in text.replace("两", "二").replace("〇", "零"):
        if char in digits:
            current = current * 10 + digits.index(char)
        elif char in "十百千":
            result += (current or 1) * 10 ** ("十百千".index(char) + 1)
            current = 0
        else:
            return 0
    return result + current


def natural(text):
    return tuple(int(x) if i % 2 else x.casefold()
                 for i, x in enumerate(re.split(r"(\d+)", text)))


def walk_media(root, extensions=VIDEO):
    """Never follow links into another library or expose hidden staging files."""
    if root.is_symlink():
        return
    for base, dirs, files in os.walk(root, followlinks=False):
        directory = Path(base)
        dirs[:] = sorted((d for d in dirs if not d.startswith(".") and
                          not (directory / d).is_symlink() and
                          not getattr(directory / d, "is_junction", lambda: False)()), key=natural)
        for name in sorted(files, key=natural):
            p = directory / name
            if (not name.startswith(".") and p.suffix.lower() in extensions
                    and not p.is_symlink() and p.is_file()):
                yield p


def cover(base):
    for ext in COVERS:
        candidate = base.parent / (base.name + ext)
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def token(value):
    # Keep native paths out of HTTP media URLs and persisted episode IDs.
    return blake2s(os.fsencode(value), digest_size=12).hexdigest()


@dataclass(frozen=True)
class Layout:
    key: str
    category: str = ""
    show: str = ""
    series: str = ""
    season: int = 0
    episode: int = 0
    season_name: str = ""


def layout(relative, *, personal=False):
    parts = relative.parts
    if len(parts) == 1 and not personal:
        return Layout(relative.stem)
    key = "file-" + token(relative.as_posix())
    if len(parts) == 1:
        return Layout(key)
    if len(parts) == 2:
        return Layout(key, parts[0])
    directory = unicodedata.normalize("NFKC", parts[2]) if len(parts) > 3 else ""
    folder = SEASON.match(directory)
    # Named folders without numbers get a free season in catalogue order.
    season = (number(folder[1] or folder[2]) or 1) if folder else (0 if directory else 1)
    name = directory[folder.end():].strip(" ._-:·—") if folder else directory
    label = unicodedata.normalize("NFKC", relative.stem)
    pair = SEASON_EP.search(label)
    if pair:
        if not directory:
            season = number(pair[1]) or 1
        episode = number(pair[2])
    else:
        match = EPISODE.search(label)
        episode = number(next(filter(None, match.groups()))) if match else 0
    return Layout(key, parts[0], "series-" + token("/".join(parts[:2])), parts[1], season, episode, name)


def season_names(directory):
    """Optional display names for flat or numbered libraries; never rename episode files."""
    path = directory / "seasons.json"
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: name.strip() for key, name in data.items() if isinstance(name, str) and name.strip()}


class Inspector:
    """Probe each changed file once. Cache only timings and cover frames outside the library."""
    def __init__(self, binary, cache):
        self.binary = binary
        self.cache = cache

    def inspect(self, path, want_cover):
        stat = path.stat()
        key = token(f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}")
        self.cache.mkdir(parents=True, exist_ok=True)
        info, jpg = self.cache / (key + ".json"), self.cache / (key + ".jpg")
        try:
            cached = json.loads(info.read_text(encoding="utf-8"))
            if not want_cover or (jpg.is_file() and jpg.stat().st_size):
                return float(cached["seconds"]), jpg if want_cover else None
        except (OSError, ValueError, TypeError, KeyError):
            pass
        # FFmpeg prints container duration even when no frames are requested.
        cmd = [str(self.binary), "-nostdin", "-hide_banner", "-loglevel", "info",
               "-protocol_whitelist", "file", "-threads", "2", "-i", str(path)]
        if want_cover:
            cmd += ["-map", "0:V:0", "-frames:v", "1", "-an", "-vf",
                    "scale='min(iw,640)':-2,thumbnail=24", "-threads", "1",
                    "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "pipe:1"]
        result = subprocess.run(cmd, capture_output=True, timeout=18, **child_options())
        match = re.search(rb"Duration:\s*(\d+):(\d+):([0-9.]+)", result.stderr)
        seconds = (int(match[1])*3600 + int(match[2])*60 + float(match[3])) if match else 0
        if not math.isfinite(seconds):
            seconds = 0
        found = want_cover and result.returncode == 0 and result.stdout.startswith(b"\xff\xd8")
        if found:
            atomic_write(jpg, result.stdout)
        if seconds:
            atomic_write(info, json.dumps({"seconds": seconds}).encode())
        return seconds, jpg if found else None


def atomic_write(path, data):
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with f:
            f.write(data)
        Path(f.name).replace(path)
    finally:
        Path(f.name).unlink(missing_ok=True)
