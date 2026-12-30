"""Local film library and time-based, simulated broadcast schedules."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Optional

from tv_demo.runtime.tv_policy import channel_id, compact
from tv_demo.simulator.tv_state import OFFLINE_EPG


# id: localised title, category, search terms, synopsis, credit
PROGRAMMES = {
    "spring": ("春之谷", "电影", "Spring 动画 奇幻 牧羊女 春天 2019",
               "牧羊女孩和小狗走进山谷，唤醒藏在云雾深处的春天。",
               "Spring · Blender Animation Studio · 2019 · CC BY 4.0"),
    "charge": ("最后的能量", "电影", "CHARGE 科幻 动画 机器人 未来 2022",
               "在能源枯竭的未来，一位父亲潜入工厂，寻找最后的电力。",
               "CHARGE · Blender Studio · 2022 · CC BY 4.0"),
    "bunny": ("大雄兔", "动画", "Big Buck Bunny 大兔子 兔子 喜剧 少儿 电影 2008",
              "一只温柔的大兔子决定反击，让捣蛋的小家伙们长点记性。",
              "Big Buck Bunny · Blender Foundation · 2008 · CC BY 3.0"),
    "coast": ("浪尖之上", "运动", "冲浪 体育 海浪 海边 大海 海洋", "跟随冲浪者，从海面一直滑向岸边。"),
    "tokyo": ("东京夜行", "旅行", "日本 东京 城市 街头 夜景 霓虹", "穿过街角的灯笼、车流与人群，走进东京的夜。"),
    "hoops": ("篮下时刻", "运动", "篮球 球赛 体育 球场 训练", "运球、转身、起跳，一镜走进球场。"),
    "earth": ("星河之下", "纪实", "纪录片 太空 银河 极光 宇宙 星空 天文 科学", "从山间的极光到漫天繁星，在夜色中仰望银河。"),
    "alps": ("云上阿尔卑斯", "纪实", "纪录片 自然 风光 雪山 山脉 航拍 旅行", "从积雪覆盖的山脊，飞向被森林包围的山谷。"),
    "stage": ("午夜现场", "音乐", "乐队 吉他 演出 音乐会 演唱会 摇滚 听歌", "一把吉他，一套鼓，灯光亮起时的现场。"),
    "reef": ("珊瑚海", "纪实", "纪录片 海洋 鱼 潜水 自然 海底 大海 海边", "跟着蓝色小鱼，穿行在荧光闪烁的珊瑚礁之间。"),
    "snow": ("雪线", "运动", "滑雪 雪山 体育 冬季", "在雪道与林间穿行，追赶冬日最后一束光。"),
    "pitch": ("绿茵节拍", "运动", "足球 比赛 球赛 体育 绿茵", "球场边的每一次传球、变向和射门。"),
    "night": ("城市脉搏", "旅行", "城市 航拍 夜景 天际线", "从高空看车流汇入城市的灯海。"),
    "pets": ("毛茸茸的朋友", "少儿", "小猫 小狗 宠物 萌宠 动物 猫咪", "看看小猫的一天，再跟着小狗到户外走走。"),
    "keys": ("黑白之间", "音乐", "钢琴 琴键 现场 乐器 演奏 听歌", "跟随琴键上的双手，感受指尖流动的节拍。"),
    "falls": ("林间飞瀑", "旅行", "森林 瀑布 绿树 风光 徒步 自然", "飞越茂密的森林，沿着水声寻找山间的瀑布。"),
}

# The simulator uses known channel names, never a broadcaster's stream or real schedule.
LINEUP = {
    "ch_01": ("night", "tokyo"),
    "ch_05": ("hoops", "pitch"),
    "ch_06": ("spring", "charge"),
    "ch_doc": ("earth", "reef"),
    "ch_14": ("bunny", "pets"),
    "ch_05p": ("coast", "snow"),
    "ch_hn": ("stage", "keys"),
    "ch_zj": ("alps", "falls"),
}
NUMBERS = {"ch_01": "1", "ch_05": "5", "ch_06": "6", "ch_doc": "9",
           "ch_14": "14", "ch_05p": "5+", "ch_hn": "21", "ch_zj": "22"}


@dataclass(frozen=True)
class Programme:
    id: str
    title: str
    genre: str
    tags: str
    synopsis: str
    credit: str
    seconds: float
    video: str
    cover: str


@dataclass(frozen=True)
class Channel:
    id: str
    name: str
    number: str
    lineup: tuple

    def airing(self, at, items):
        """A channel's clock advances even while another channel is playing."""
        cycle = sum(items[k].seconds for k in self.lineup)
        cursor = (at + int(self.number.rstrip("+")) * 37) % cycle
        for index, key in enumerate(self.lineup):
            duration = items[key].seconds
            if cursor < duration:
                return {"id": key, "next": self.lineup[(index + 1) % len(self.lineup)],
                        "position": round(cursor, 3), "start": at - cursor}
            cursor -= duration
        raise ValueError("节目时长无效")


class Catalog:
    def __init__(self, directory: Path):
        self.directory = directory
        self.files = {}
        self.items = {}
        self.channels = {}
        directory.mkdir(exist_ok=True, parents=True)
        self.discover()

    def discover(self):
        """Add newly dropped movies. Keep current media URLs and broadcast clocks stable."""
        before = len(self.items)
        paths = [p for p in self.directory.iterdir() if p.suffix.lower() in (".mp4", ".webm", ".m4v", ".mov")]
        priority = {k: i for i, k in enumerate(PROGRAMMES)}
        for path in sorted(paths, key=lambda p: (priority.get(p.stem, 999), p.name)):
            self.add_file(path)
        epg = {c["channel_id"]: c["channel_name"] for c in OFFLINE_EPG}
        for cid, keys in LINEUP.items():
            if cid in self.channels:
                continue
            valid = tuple(k for k in keys if k in self.items and self.items[k].seconds)
            if cid == "ch_01" and not valid:
                valid = tuple(p.id for p in self.items.values() if p.seconds)
            if valid:
                self.channels[cid] = Channel(cid, epg[cid], NUMBERS[cid], valid)
        return len(self.items) - before

    def add_file(self, path):
        if not path.is_file() or path.is_symlink() or path.name.startswith("."):
            return
        key = path.stem
        if key in self.items:
            return
        info = path.with_suffix(".json")
        try:
            meta = json.loads(info.read_text(encoding="utf-8")) if info.is_file() and not info.is_symlink() else {}
            if not isinstance(meta, dict):
                meta = {}
            seconds = float(meta.get("seconds", 0))
        except (OSError, ValueError, TypeError):
            meta, seconds = {}, 0
        if not math.isfinite(seconds) or seconds < 0:
            seconds = 0
        defaults = PROGRAMMES.get(key, (key, "本地", "", "本地媒体", "本地文件"))
        fields = ("title", "genre", "tags", "synopsis", "credit")
        data = dict(zip(fields, defaults))
        data.setdefault("credit", "Mixkit · 影像选辑 · 原创配乐")
        data.update({k: str(meta[k]) for k in fields if meta.get(k)})
        code = f"{len(self.items)}-{path.stat().st_mtime_ns}"
        video = "/media/" + code + path.suffix.lower()
        self.files[video] = path
        cover = ""
        for ext in (".jpg", ".webp", ".png"):
            poster = path.with_suffix(ext)
            if poster.is_file() and not poster.is_symlink():
                cover = f"/media/{code}-{poster.stat().st_mtime_ns}{ext}"
                self.files[cover] = poster
                break
        self.items[key] = Programme(key, seconds=seconds, video=video, cover=cover, **data)

    def channel(self, value: str) -> Optional[Channel]:
        for ch in self.channels.values():
            if value in (ch.id, ch.number) or channel_id(value) == ch.name:
                return ch
        return None

    def matches(self, keyword):
        q = compact(keyword)
        titles = [item for item in self.items.values() if q == compact(item.title)]
        if titles:
            return titles
        return [item for item in self.items.values()
                if q in compact(" ".join([item.title, item.genre, item.tags, item.synopsis]))]

    def guide(self, at):
        return [{"channel_id": ch.id, "name": ch.name, "number": ch.number,
                 **ch.airing(at, self.items)} for ch in self.channels.values()]

    def public(self):
        return [asdict(item) for item in self.items.values()]
