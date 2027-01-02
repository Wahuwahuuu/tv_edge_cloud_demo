"""Internet tuning table for SparkLabTV. Only the viewer opens a broadcast.

These are provider URLs, not a streaming proxy. No cookies, request headers,
paid subscriptions or model-supplied URLs. Entries with only a web page require
a separate, explicit user action and never participate in channel surfing.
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
    portal: str = ""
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
                    provider=self.provider, streams=list(self.streams), portal=self.portal,
                    aliases=list(self.aliases), limited=self.limited, surfable=self.surfable)


def yangshipin(number, label, pid, *aliases):
    """A public channel page, never an inferred or extracted media URL."""
    category = "卫视" if label.endswith("卫视") else "央视频道" if label.startswith("CCTV") else "教育频道"
    return Station("ysp_" + number, number, label, category, "央视频", (), aliases,
                   "https://www.yangshipin.cn/tv/home?pid=" + str(pid))


STATIONS = (
    Station("cctv4", "4", "CCTV-4 中文国际", "央视与卫视", "WCETV · 美洲版",
            ("https://h5cul1yar48um3t.wcetv.com/hls/cctv4.m3u8",),
            ("CCTV-4", "央视四套", "中央四套", "央视4套", "中文国际", "央视中文国际", "CCTV-4 中文国际美洲")),
    Station("gstv", "25", "甘肃卫视", "央视与卫视", "甘肃广电",
            ("https://live.gstv.com.cn/live/oxfhvoy.m3u8",), ("甘肃台",)),
    Station("vtibet", "26", "西藏藏语卫视", "央视与卫视", "西藏广电",
            ("https://live.vtibet.cn/live/ZYWS20261016.stream.m3u8",), ("藏语卫视", "西藏藏语")),
    Station("cgtn", "18", "CGTN 新闻", "央视与卫视", "中国国际电视台",
            ("https://english-livetx.cgtn.com/hls/yypdyyctzb_hd.m3u8",
             "https://english-livebkali.cgtn.com/live/encgtn.m3u8"),
            ("CGTN", "CGTN英语", "CGTN英语新闻", "中国国际电视台英语频道")),
    Station("cgdoc", "19", "CGTN 纪录", "央视与卫视", "中国国际电视台",
            ("https://english-livebkali.cgtn.com/live/doccgtn.m3u8",),
            ("CGTN纪录片", "CGTN Documentary", "英语纪录频道")),
    Station("tdmnews", "42", "澳门资讯", "地方台", "澳门广播电视",
            ("https://live5.tdm.com.mo/ch5/info_ch5.live/playlist.m3u8",), ("澳門資訊",)),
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
    yangshipin("1", "CCTV-1 综合", 600001859, "CCTV-1", "央视一套", "中央一套", "央视综合"),
    yangshipin("2", "CCTV-2 财经", 600001800, "CCTV-2", "中央二套", "央视二套", "央视财经"),
    yangshipin("3", "CCTV-3 综艺", 600001801, "CCTV-3", "中央三套", "央视三套", "央视综艺"),
    yangshipin("20", "CCTV-4 央视频", 600001814, "央视频中文国际"),
    yangshipin("5", "CCTV-5 体育", 600001818, "CCTV-5", "中央五套", "央视五套", "央视体育"),
    yangshipin("5+", "CCTV-5+ 体育赛事", 600001817, "CCTV-5+", "体育赛事"),
    yangshipin("6", "CCTV-6 电影", 600001802, "CCTV-6", "中央六套", "央视六套", "电影频道"),
    yangshipin("7", "CCTV-7 国防军事", 600004092, "CCTV-7", "中央七套", "央视七套", "央视军事"),
    yangshipin("8", "CCTV-8 电视剧", 600001803, "CCTV-8", "中央八套", "央视八套", "电视剧频道"),
    yangshipin("9", "CCTV-9 纪录", 600004078, "CCTV-9", "中央九套", "央视九套", "央视纪录"),
    yangshipin("10", "CCTV-10 科教", 600001805, "CCTV-10", "中央十套", "央视十套", "央视科教"),
    yangshipin("11", "CCTV-11 戏曲", 600001806, "CCTV-11", "中央十一套", "央视戏曲"),
    yangshipin("12", "CCTV-12 社会与法", 600001807, "CCTV-12", "中央十二套", "社会与法"),
    yangshipin("13", "CCTV-13 新闻", 600001811, "CCTV-13", "中央十三套", "央视新闻", "央视新闻频道", "新闻频道", "新闻台"),
    yangshipin("14", "CCTV-14 少儿", 600001809, "CCTV-14", "中央十四套", "央视少儿"),
    yangshipin("15", "CCTV-15 音乐", 600001815, "CCTV-15", "中央十五套", "央视音乐"),
    yangshipin("16", "CCTV-16 奥林匹克", 600098637, "CCTV-16", "中央十六套", "奥林匹克频道"),
    yangshipin("17", "CCTV-17 农业农村", 600001810, "CCTV-17", "中央十七套", "农业农村频道"),
    yangshipin("79", "中国教育电视台1频道", 600171827, "CETV-1", "中国教育一台"),
    yangshipin("21", "湖南卫视", 600002475, "湖南台"),
    yangshipin("22", "浙江卫视", 600002520, "浙江台"),
    yangshipin("23", "江苏卫视", 600002521, "江苏台"),
    yangshipin("24", "东方卫视", 600002483, "上海东方卫视"),
    yangshipin("28", "北京卫视", 600002309, "北京台"),
    yangshipin("29", "湖北卫视", 600002508, "湖北台"),
    yangshipin("60", "广东卫视", 600002485),
    yangshipin("61", "广西卫视", 600002509),
    yangshipin("62", "吉林卫视", 610007058),
    yangshipin("63", "黑龙江卫视", 600002498),
    yangshipin("64", "海南卫视", 600002506),
    yangshipin("65", "重庆卫视", 600002531),
    yangshipin("66", "深圳卫视", 600002481),
    yangshipin("67", "四川卫视", 600002516),
    yangshipin("68", "河南卫视", 600002525),
    yangshipin("69", "福建东南卫视", 600002484, "东南卫视", "福建卫视"),
    yangshipin("70", "云南卫视", 600190402),
    yangshipin("71", "贵州卫视", 600002490),
    yangshipin("72", "江西卫视", 600002503),
    yangshipin("73", "辽宁卫视", 600002505),
    yangshipin("74", "安徽卫视", 600002532),
    yangshipin("75", "河北卫视", 600002493),
    yangshipin("76", "山东卫视", 600002513),
    yangshipin("77", "天津卫视", 600152137),
    yangshipin("78", "新疆卫视", 600152138),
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
                portal="", limited=False, manual_only=False)
        else:
            number = row.get("number")
            if name in reserved or name.isdecimal():
                raise ValueError(error + "，台名不能与本地轮播或台号重复")
            if type(number) is not int or not 80 <= number <= 99 or any(
                    station.number == str(number) for station in channels):
                raise ValueError(error + "，新增频道请使用 80 至 99 之间的空闲台号")
            channels.append(Station(f"custom_{number}", str(number), name, "自选频道", provider, (url,)))
    return tuple(channels)
