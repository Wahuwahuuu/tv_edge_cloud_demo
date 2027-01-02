"""Shared programme metadata for offline and local TV experiments."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from tv_demo import PROJECT_ROOT
from tv_demo.television.broadcasts import STATIONS
from tv_demo.television.catalog import Catalog, GENRE_ALIASES, PROGRAMMES
from tv_demo.television.desktop import data_home

DURATIONS = PROJECT_ROOT / "cases" / "tv_household" / "durations.json"


def durations():
    data = json.loads(DURATIONS.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.keys() != PROGRAMMES.keys():
        raise ValueError("评测时长表与标准节目目录不一致")
    for key, value in data.items():
        if type(value) not in (float, int) or not 0 < value <= 180 or round(value, 2) != value:
            raise ValueError(f"评测节目时长无效 {key}")
    return data


def catalog_id(catalog):
    """Fingerprint what the simulated TV can select, independent of files and paths."""
    programmes = [(p.id, p.title, p.genre, p.tags, round(p.seconds, 2), p.show, p.season,
                   p.season_name, p.episode) for p in catalog.items.values()]
    channels = [(c.id, c.name, c.number, c.lineup) for c in catalog.channels.values()]
    stations = [(s.id, s.name, s.number, s.aliases, s.surfable) for s in catalog.stations]
    data = json.dumps([programmes, channels, stations], separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()[:16]


def check_standard(catalog):
    lengths = durations()
    if catalog.items.keys() != PROGRAMMES.keys():
        raise ValueError("默认评测需要完整标准片库。无视频请用 --sample-catalog，自定义片库请显式传 --media")
    for key, (title, genre, tags, *_) in PROGRAMMES.items():
        item = catalog.items[key]
        expected = (title, GENRE_ALIASES.get(genre, genre), tags, lengths[key])
        if (item.title, item.genre, item.tags, round(item.seconds, 2)) != expected:
            raise ValueError(f"本机节目 {key} 与评测元数据不一致，请核对片库或使用 --sample-catalog")


@contextmanager
def catalog_for(media, sample):
    if not sample:
        directory = media or data_home() / "media"
        if not directory.is_dir():
            raise ValueError("找不到评测片库目录，请核对路径或使用 --sample-catalog")
        catalog = Catalog(directory, stations=STATIONS)
        if media is None:
            check_standard(catalog)
        yield catalog
        return
    # Use the same discovery, search and schedule code, without reading local media.
    with TemporaryDirectory(prefix="sparklabtv-catalog-") as tmp:
        for key, seconds in durations().items():
            (Path(tmp) / (key + ".mp4")).touch()
            (Path(tmp) / (key + ".json")).write_text(json.dumps({"seconds": seconds}), encoding="utf-8")
        yield Catalog(Path(tmp), stations=STATIONS)
