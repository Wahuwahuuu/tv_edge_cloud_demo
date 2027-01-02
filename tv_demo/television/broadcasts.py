"""Internet tuning table for SparkLabTV. Only the viewer opens a broadcast.

These are provider URLs, not a streaming proxy. No cookies, request headers,
paid subscriptions or model-supplied URLs. Only channels with a stream playable inside
the TV belong in this table.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
import unicodedata
from urllib.parse import urlsplit


def compact(label: str) -> str:
    """Normalise a catalogue label or dial entry for an exact lookup."""
    return "".join(unicodedata.normalize("NFKC", label).split()).lower()


@dataclass(frozen=True)
class Station:
    id: str
    number: str
    name: str
    group: str
    provider: str
    streams: tuple
    aliases: tuple = ()
    limited: bool = False
    manual_only: bool = False

    @property
    def surfable(self):
        return bool(self.streams) and not (self.limited or self.manual_only)

    def matches(self, value):
        # This operates on an already selected tool argument, never on speech.
        if not isinstance(value, str) or not value.strip():
            return False
        key = compact(value).replace("-", "")
        if self.name.split(" ")[0] == "CCTV-" + self.number and key == self.number + "套":
            return True
        return value in (self.id, self.number) or any(
            key == compact(label).replace("-", "") for label in (self.name, *self.aliases))

    def public(self):
        return dict(channel_id=self.id, number=self.number, name=self.name, group=self.group,
                    provider=self.provider, streams=list(self.streams),
                    aliases=list(self.aliases), limited=self.limited, surfable=self.surfable)


STATIONS = (
    Station("cctv4", "4", "CCTV-4 中文国际", "央视与卫视", "WCETV · 美洲版",
            ("https://h5cul1yar48um3t.wcetv.com/hls/cctv4.m3u8",),
            ("CCTV-4", "央视四套", "中央四套", "央视4套", "中文国际", "央视中文国际", "CCTV-4 中文国际美洲")),
    Station("gstv", "25", "甘肃卫视", "央视与卫视", "甘肃广电",
            ("https://live.gstv.com.cn/live/oxfhvoy.m3u8",), ("甘肃台",)),
    Station("cgtn", "18", "CGTN 新闻", "央视与卫视", "中国国际电视台",
            ("https://english-livetx.cgtn.com/hls/yypdyyctzb_hd.m3u8",
             "https://english-livebkali.cgtn.com/live/encgtn.m3u8"),
            ("CGTN", "CGTN英语", "CGTN英语新闻", "中国国际电视台英语频道")),
    Station("cgdoc", "19", "CGTN 纪录", "央视与卫视", "中国国际电视台",
            ("https://english-livebkali.cgtn.com/live/doccgtn.m3u8",),
            ("CGTN纪录片", "CGTN Documentary", "英语纪录频道")),
    # Intermittent buffering on the browser player, keep for explicit tuning.
    Station("jiangning", "27", "江宁新闻综合", "地方台", "江苏广电 · 江宁融媒",
            ("https://jiangning-tv-playing-t.cm.jstv.com/jiangning-tv/jnxwzh.m3u8",),
            ("江宁台", "江宁新闻", "江宁综合"), manual_only=True),
    # These live feeds can carry a station-supplied rights slate. Offer them
    # for deliberate selection only, never as a random result or a fallback.
    Station("tdm", "41", "澳视澳门", "分时播出", "澳门广播电视",
            ("https://live5.tdm.com.mo/ch1/ch1.live/playlist.m3u8",), ("澳视", "澳門台", "澳視澳門"), limited=True),
    Station("tdmsport", "43", "澳门体育", "分时播出", "澳门广播电视",
            ("https://live5.tdm.com.mo/ch4/sport_ch4.live/playlist.m3u8",), ("澳門體育",), limited=True),
    Station("tdmshow", "44", "澳门综艺", "分时播出", "澳门广播电视",
            ("https://live5.tdm.com.mo/ch6/hd_ch6.live/playlist.m3u8",), ("澳門綜藝",), limited=True),
)


def with_local_stations(path: Path, *, reserved=()):
    """Optional, locally maintained HTTPS HLS sources. No network discovery."""
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("频道表应为 JSON 数组")
    channels = list(STATIONS)
    for index, row in enumerate(rows, 1):
        error = f"频道表第 {index} 行无效"
        if not isinstance(row, dict):
            raise ValueError(error)
        name, provider, url = (row.get(field) for field in ("name", "provider", "url"))
        if not all(isinstance(x, str) and x.strip() for x in (name, provider, url)):
            raise ValueError(error + "，需要频道名、来源和直播地址")
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.query or parts.fragment or not parts.path.lower().endswith(".m3u8")):
            raise ValueError(error + "，请使用无凭据的 HTTPS m3u8 地址")
        existing = next((ch for ch in channels if ch.matches(name)), None)
        if existing:
            if name != existing.name:
                raise ValueError(error + "，请使用频道表中的完整台名")
            # Preserve the channel ID for favourites, channel numbers and history.
            channels[channels.index(existing)] = replace(
                existing, group="自选频道", provider=provider, streams=(url,),
                limited=False, manual_only=False)
        else:
            number = row.get("number")
            if name in reserved or name.isdecimal():
                raise ValueError(error + "，台名不能与本地轮播或台号重复")
            if type(number) is not int or not 80 <= number <= 99 or any(
                    station.number == str(number) for station in channels):
                raise ValueError(error + "，新增频道请使用 80 至 99 之间的空闲台号")
            channels.append(Station(f"custom_{number}", str(number), name, "自选频道", provider, (url,)))
    return tuple(channels)
