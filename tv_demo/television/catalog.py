"""Local film schedules and the independent, optional network tuner."""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import asdict, dataclass, replace
import json
import math
import subprocess
from pathlib import Path
from typing import Optional, Union

from .artwork import IMAGES, query_for
from .broadcasts import Station, compact
from .media import Inspector, cover, layout, natural, season_names, token, walk_media


# Alternate catalogue labels, shared by search, the remote and the model binder.
# Only complete media labels are looked up, never sentences or substrings.
GENRE_ALIASES = {"动画片": "动画", "动漫": "动画", "纪录片": "纪实", "纪实片": "纪实",
                 "电视剧集": "电视剧", "连续剧": "电视剧", "剧集": "电视剧", "电视连续剧": "电视剧",
                 "卡通": "动画", "卡通片": "动画", "儿童片": "少儿", "体育": "运动", "旅游": "旅行"}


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
    "sintel": ("辛特尔", "电影", "Sintel 寻龙 少女 奇幻 冒险 动画 2010",
               "少女救下一只受伤的幼龙。为了找回失散的伙伴，她独自穿过荒漠与雪山。",
               "Sintel · Blender Foundation · durian.blender.org · CC BY 3.0"),
    "steel": ("钢铁之泪", "电影", "Tears of Steel 科幻 真人 机器人 阿姆斯特丹 2012",
              "阿姆斯特丹的钟楼上，一群人试图重演一段记忆，阻止机器人的进攻。",
              "Tears of Steel · Blender Foundation · mango.blender.org · CC BY 3.0"),
    "cosmos": ("宇宙洗衣机", "电影", "Cosmos Laundromat First Cycle 奇幻 动画 岛屿 绵羊 2015",
               "困在荒岛上的绵羊得到一枚神秘计时器。倒数结束时，它将以另一种生命醒来。",
               "Cosmos Laundromat · Blender Foundation · studio.blender.org · CC BY-SA 3.0"),
    "dream": ("大象之梦", "电影", "Elephants Dream 科幻 冒险 动画 蒸汽 机械 2006",
              "两个旅人在无边的机械世界里穿行。面对同一扇门，他们看见了不同的出口。",
              "Elephants Dream · Orange Open Movie Team · orange.blender.org · CC BY 2.5"),
    "coffee": ("咖啡快跑", "动画", "Coffee Run 城市 跑酷 爱情 2020",
               "一杯咖啡把女孩带回旧日恋情，她一路跑过记忆里的街道。",
               "Coffee Run · Blender Foundation · studio.blender.org · CC BY 4.0"),
    "glass": ("半杯之争", "动画", "Glass Half 画廊 艺术 喜剧 美术馆 2015",
              "两位艺术评论家走进画廊，面对一幅画，谁也说服不了谁。",
              "Glass Half · Blender Foundation · studio.blender.org · CC BY 4.0"),
    "wing": ("飞船大乱斗", "动画", "WING IT! 太空 猫 狗 搞笑 少儿 喜剧 2023",
             "一只猫、一条狗和一艘失控的飞船。在太空里，当个好搭档可不容易。",
             "Wing It! · Blender Foundation · studio.blender.org · CC BY 4.0"),
    "lama": ("羊驼奇遇记 01", "少儿", "Caminandes Llama Drama 羊驼 动画 过马路 2013",
             "羊驼想过马路，来往的汽车却一辆也不肯停。",
             "Caminandes · Pablo Vazquez, Beorn Leonard, Francesco Siddi · CC BY 3.0"),
    "lama2": ("羊驼奇遇记 02", "少儿", "Caminandes Gran Dillama 羊驼 动画 围栏 2013",
              "美味的青草就在眼前，羊驼能越过那道围栏吗？",
              "Caminandes 2 · Blender Foundation · caminandes.com · CC BY-SA 3.0"),
    "lama3": ("羊驼奇遇记 03", "少儿", "Caminandes Llamigos 羊驼 企鹅 动画 冬天 2016",
              "冰天雪地里，羊驼和小企鹅同时盯上了最后一颗红果。",
              "Caminandes 3 · Blender Foundation · caminandes.com · CC BY 3.0"),
    "luna": ("环月之旅", "纪实", "Tour of the Moon 月亮 月球 科普 宇宙 太空 天文 NASA 2011",
             "跟随月球勘测轨道器的数据，越过环形山，飞向从地球上看不见的月背。",
             "Tour of the Moon · Ernie Wright · NASA Goddard / SVS 3874 · 另配音乐"),
    "shanghai": ("上海的一天", "旅行", "中国 上海 延时 陆家嘴 黄浦江 夜景 城市",
                 "从早高峰的路口到黄浦江畔，等浦东的天际线一盏盏亮起来。"),
    "china": ("南北街巷", "旅行", "中国 北京 前门 深圳 街头 夜景", "从前门大街的人潮，走到深圳的夜色里。"),
    "paris": ("巴黎入夜", "旅行", "法国 巴黎 铁塔 塞纳河 欧洲 夜景", "白天走过街巷，入夜后从空中俯瞰塞纳河。"),
    "london": ("泰晤士河畔", "旅行", "英国 伦敦 大本钟 塔桥 摩天轮 欧洲", "穿过伦敦街头，在傍晚的塔桥边停留。"),
    "iceland": ("冰岛尽头", "旅行", "冰川 冰岛 瀑布 航拍 公路 北欧 风光", "沿着海岸公路，经过瀑布、冰川和黑色岩滩。"),
    "italy": ("意大利假日", "旅行", "罗马 威尼斯 意大利 欧洲 城市 水城", "渔港的清晨、古城的黄昏和水巷的灯影。"),
    "elephants": ("象群过河", "纪实", "纪录片 非洲 大象 动物 草原", "在草原上跟随象群，走向它们共同的水源。"),
    "wild": ("大猫家族", "纪实", "纪录片 动物 狮子 猎豹 老虎 白虎", "从水边的猎豹到嬉闹的白虎幼崽，近看大型猫科动物。"),
    "birds": ("飞羽", "纪实", "纪录片 自然 海鸥 候鸟 动物 天空", "海鸟在栈桥上落脚，又成群飞向远处的海平线。"),
    "shore": ("潮汐之间", "纪实", "纪录片 海洋 浪花 夕阳 海岸", "潮水推过浅滩，阳光慢慢落入海面。"),
    "rain": ("雨落森林", "纪实", "纪录片 雨林 下雨 热带 森林 树木", "慢镜头下，看雨滴穿过枝叶，落在林地上。"),
    "lava": ("熔岩之河", "纪实", "纪录片 火山 熔岩 岩浆 喷发 地球 航拍", "从火山口上空俯瞰，灼热的岩浆正沿山坡分流。"),
    "dunes": ("沙海星辰", "纪实", "纪录片 撒哈拉 沙漠 骆驼 星空 自然", "翻过起伏的沙丘，跟随驼队等到夜幕降临。"),
    "sharks": ("与鲨同行", "纪实", "纪录片 自然 海洋 鲨鱼 鳐鱼 潜水 动物", "从浅水游向沉没的机身，看看鲨鱼和鳐鱼的水下世界。"),
    "wok": ("一锅烟火", "美食", "中国 蔬菜 炒菜 烹饪 厨师 中餐", "切配、下锅、翻炒，看一盘蔬菜如何遇见大火。"),
    "barista": ("咖啡手记", "美食", "咖啡 咖啡豆 早餐 奶泡 生活", "从咖啡豆到杯里的奶泡，记录一杯咖啡的诞生。"),
    "sushi": ("一口寿司", "美食", "日本 寿司 三文鱼 日料 海鲜", "卷起竹帘，搭配当季鱼鲜，看看寿司师傅手上的功夫。"),
    "baking": ("面包出炉", "美食", "面包 蛋糕 甜品 烘焙 法式", "从称量和搅拌开始，一路等到糕点出炉。"),
    "brunch": ("周末早午餐", "美食", "早餐 水果 煎蛋 酸奶 生活", "洗净的水果、酸奶和一份热煎蛋，周末慢慢来。"),
    "tea": ("一盏茶的时间", "美食", "日本 茶道 生活 饮茶 清晨", "温壶、倒茶，在一个清冷的早晨捧起茶杯。"),
    "tennis": ("赛点", "运动", "体育 网球 球场 训练 发球", "从场边到球场上空，换个角度看每一次发球。"),
    "skate": ("街头滑板", "运动", "体育 滑板 极限 街头 青春", "落板前的一瞬间，看看滑手如何掌握平衡。"),
    "bike": ("骑行日记", "运动", "体育 公路 自行车 骑车 训练", "戴上风镜，蹬动脚踏，跟随车手穿过树林。"),
    "dance": ("街舞时刻", "音乐", "街舞 舞蹈 霹雳舞 节奏", "从独舞到街头齐舞，感受节奏的变化。"),
    "ballet": ("足尖的光", "音乐", "芭蕾 舞蹈 艺术 剪影", "侧光勾勒出舞者的身形，一次次踮起、旋转、落地。"),
    "hike": ("向山野去", "旅行", "森林 徒步 河流 瀑布 丛林 户外", "穿过密林，沿河寻找山谷里的瀑布。"),
    "sunny": ("追着落日走", "旅行", "夏天 海边 海岛 沙滩 夕阳 日落", "从棕榈树下望向海面，看最后一线阳光慢慢消失。"),
}

# The original offline fixture uses known station identifiers. In the app all
# local playlists get their own names and channel numbers, including offline.
LINEUP = {
    "ch_01": ("night", "shanghai", "tokyo", "china"),
    "ch_05": ("hoops", "tennis", "pitch"),
    "ch_06": ("spring", "sintel", "charge"),
    "ch_doc": ("earth", "reef", "lava", "dunes", "luna"),
    "ch_14": ("bunny", "lama", "pets", "lama2", "lama3"),
    "ch_05p": ("coast", "skate", "snow", "bike"),
    "ch_hn": ("stage", "dance", "keys", "ballet"),
    "ch_zj": ("alps", "falls", "iceland", "hike"),
    "world": ("paris", "italy", "london"),
    "habitat": ("wild", "elephants", "rain"),
    "taste": ("brunch", "barista", "wok", "sushi", "baking", "tea"),
    "future": ("steel", "dream", "cosmos"),
    "toons": ("wing", "glass", "coffee"),
    "blue": ("shore", "sharks", "sunny", "birds"),
}
# When no network stations are configured, these eight playlists use the
# original offline dial. Titles and times always come from actual local files.
OFFLINE_DIAL = {
    "ch_01": ("1", "CCTV-1 综合", "CCTV-1", "CCTV1", "央视一套", "一套", "综合频道"),
    "ch_05": ("5", "CCTV-5 体育", "CCTV-5", "CCTV5", "央视体育", "五套", "体育频道"),
    "ch_05p": ("5+", "CCTV-5+ 体育赛事", "CCTV-5+", "CCTV5+", "五加", "赛事频道"),
    "ch_06": ("6", "CCTV-6 电影", "CCTV-6", "CCTV6", "电影频道", "六套"),
    "ch_14": ("14", "CCTV-14 少儿", "CCTV-14", "CCTV14", "少儿频道", "儿童频道", "动画频道"),
    "ch_hn": ("21", "湖南卫视", "芒果台", "湖南台"),
    "ch_zj": ("22", "浙江卫视", "蓝台", "浙江台"),
    "ch_doc": ("9", "探索纪实", "纪实频道", "纪录片频道", "CCTV-9", "CCTV9"),
}
DIAL_LABELS = {compact(label): name for _, name, *aliases in OFFLINE_DIAL.values()
               for label in (name, *aliases)}
PLAYLISTS = {
    "world": ("31", "环球旅行"), "habitat": ("32", "动物世界"), "taste": ("33", "风味厨房"),
    "future": ("34", "科幻影院"), "toons": ("35", "动画剧场"), "blue": ("36", "蓝色星球"),
    "ch_01": ("51", "城市漫游"), "ch_05": ("52", "运动时刻"), "ch_06": ("53", "动画电影"),
    "ch_doc": ("54", "探索自然"), "ch_14": ("55", "少儿乐园"), "ch_05p": ("56", "极限运动"),
    "ch_hn": ("57", "音乐现场"), "ch_zj": ("58", "山野旅行"),
}
PLAYLIST_KEYS = set(LINEUP) | {label for _, label in PLAYLISTS.values()}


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
    show: str = ""
    series: str = ""
    season: int = 0
    episode: int = 0
    personal: bool = False
    title_art: str = ""
    backdrop: str = ""
    poster: str = ""
    auto_title: bool = False
    art_label: str = ""
    art_year: str = ""
    season_name: str = ""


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
    def __init__(self, directory: Path, *, stations=(), ffmpeg=None, cache=None,
                 background=False, personal=False, personal_directory=None, artwork_dir=None):
        self.directory = directory
        # Only the interactive app passes a second root. A standalone catalogue
        # (including evaluations) always sees just the directory it was given.
        self.personal_directory = personal_directory
        self.artwork_dir = artwork_dir if personal_directory else None
        self.art_requests = {}
        self._art_groups = defaultdict(list)
        self._cached_art = set()
        self.personal_only = personal or directory.name == "media_sensitive"
        self.series = {}
        self.pending = deque()
        self.version = 0
        self.inspector = Inspector(ffmpeg, cache) if ffmpeg and cache else None
        self.background = background
        self.stations = tuple(stations)
        self.direct = tuple(ch for ch in self.stations if ch.surfable)
        self.files = {}
        self.items = {}
        self.genre_labels = {}
        self.channels = {}
        self.channel_aliases = {}
        directory.mkdir(exist_ok=True, parents=True)
        self.discover()

    @property
    def personal(self):
        return self.personal_only or any(p.personal for p in self.items.values())

    def discover(self):
        """Add newly dropped movies. Keep current media URLs and broadcast clocks stable."""
        before = len(self.items)
        previous_channels = len(self.channels)
        if self.personal_directory:
            self._scan(self.personal_directory, personal=True)
        self._scan(self.directory, personal=self.personal_only)
        self.refresh_art()
        if self.personal_directory and len(self.items) != before:
            # A rescan can append personal items after already loaded stock.
            self.items = dict(sorted(self.items.items(), key=lambda row: not row[1].personal))
        groups = defaultdict(list)
        for item in self.items.values():
            if item.show:
                groups[item.show].append(item)
        self.series = {k: tuple(i.id for i in sorted(items, key=lambda i: (i.season, i.episode)))
                       for k, items in groups.items()}
        if not self.background:
            while self.pending:
                self.apply_probe(*self.probe(self.pending.popleft()))
        if not self.personal_only:
            self._channels()
        if not self.channel_aliases or len(self.channels) != previous_channels:
            self.channel_aliases = self._aliases()
        return len(self.items) - before

    @property
    def cached_art(self):
        return len(self._cached_art)

    def refresh_art(self, only=None):
        """Rescan sidecars once per film/show or publish just one completed lookup."""
        local = self.directory if self.personal_only else self.personal_directory
        if only is None:
            self.art_requests.clear()
            self._art_groups.clear()
            self._cached_art.clear()
        else:
            self.art_requests.pop(only, None)
            self._cached_art.discard(only)
        if not local or local.is_symlink():
            return
        folder = local / ".titles"
        available = folder.is_dir() and not folder.is_symlink()
        if only is None:
            groups = defaultdict(list)
            for item in self.items.values():
                groups[item.show or item.id].append(item.id)
            batches = groups.values()
        else:
            batches = self._art_groups.get(only, ())
        for ids in batches:
            item = self.items[ids[0]]
            name = item.show or item.id
            art = {"title_art": cover(folder / name) if available and item.personal else None,
                   "backdrop": cover(folder / (name + ".backdrop")) if available else None,
                   "poster": None}
            fields = {}
            if item.personal:
                video = self.files[item.video]
                base = local.joinpath(*video.relative_to(local).parts[:2]) if item.show else video.parent
                prefix = "" if item.show else video.stem + "-"
                printed = cover(base / "cover" if item.show else video.with_suffix(""))
                if printed:
                    fields["cover"] = self._url(printed)
                art["poster"] = cover(base / (prefix + "poster"))
                art["title_art"] = (art["title_art"] or cover(base / (prefix + "clearlogo"))
                                    or cover(base / (prefix + "logo")))
                art["backdrop"] = (cover(base / (prefix + "fanart")) or cover(base / (prefix + "backdrop"))
                                   or art["backdrop"])
                query = query_for(item) if self.artwork_dir and video.is_file() else None
                if query:
                    if only is None:
                        self._art_groups[query].append(ids)
                    fields.update(art_label=query.title, art_year=query.year)
                    fields["auto_title"] = self._cached_images(query, art, printed)
            fields.update({field: self._url(path) if path else "" for field, path in art.items()})
            for key in ids:
                row = self.items[key]
                if any(getattr(row, field) != value for field, value in fields.items()):
                    self.items[key] = replace(row, **fields)
                    self.version += 1

    def _cached_images(self, query, art, printed):
        """A user-supplied cover counts as a poster. A generated frame does not."""
        cache = self.artwork_dir / query.key
        if cache.is_symlink() or self.artwork_dir.is_symlink():
            return False
        auto_title = False
        for field in IMAGES:
            if art[field] or (field == "poster" and printed):
                continue
            art[field] = cover(cache / field)
            if art[field]:
                self._cached_art.add(query)
                if field == "title_art":
                    auto_title = True
            else:
                self.art_requests.setdefault(query, set()).add(field)
        return auto_title

    def _scan(self, root, *, personal):
        priority = {} if personal else {k: i for i, k in enumerate(PROGRAMMES)}
        paths = sorted(walk_media(root), key=lambda p: (
            priority.get(p.stem, 999) if p.parent == root else 1000,
            natural(p.relative_to(root).as_posix())))
        entries = []
        reserved = defaultdict(set)
        names = {}
        for path in paths:
            slot = layout(path.relative_to(root), personal=personal)
            # Preserve personal IDs and the built-in channel keys. An identical
            # subfolder under media/ is a different show, with its own progress.
            if self.personal_directory and not personal and slot.category:
                slot = replace(slot, key="media-" + slot.key,
                               show="media-" + slot.show if slot.show else "")
            entries.append((path, slot))
            if slot.show:
                if slot.season:
                    reserved[slot.show].add(slot.season)
                if slot.show not in names:
                    names[slot.show] = season_names(root / slot.category / slot.series)
        # Explicit Sxx/第n季 numbers take priority even if their folders sort last.
        named = defaultdict(dict)
        occupied = defaultdict(set)
        for index, (path, slot) in enumerate(entries):
            if not slot.show:
                continue
            if not slot.season:
                numbers = named[slot.show]
                if slot.season_name not in numbers:
                    n = 1
                    while n in reserved[slot.show]:
                        n += 1
                    reserved[slot.show].add(n)
                    numbers[slot.season_name] = n
                slot = replace(slot, season=numbers[slot.season_name])
            name = slot.season_name or names[slot.show].get(str(slot.season), "")
            entries[index] = path, replace(slot, season_name=name)
            if slot.episode:
                occupied[slot.show, slot.season].add(slot.episode)
        # Untitled extras get free numbers after explicit episode labels.
        for path, slot in entries:
            if slot.show and not slot.episode:
                numbers = occupied[slot.show, slot.season]
                n = max(numbers, default=0) + 1
                numbers.add(n)
                slot = replace(slot, episode=n)
            self.add_file(path, slot, root, personal)

    def _channels(self):
        for cid, keys in LINEUP.items():
            if cid in self.channels:
                continue
            valid = tuple(k for k in keys if k in self.items and not self.items[k].personal and self.items[k].seconds)
            if cid == "ch_01" and not valid:
                valid = tuple(p.id for p in self.items.values() if not p.personal and p.seconds)
            if valid:
                number, label = PLAYLISTS[cid]
                if not self.stations and cid in OFFLINE_DIAL:
                    number, label = OFFLINE_DIAL[cid][:2]
                self.channels[cid] = Channel(cid, label, number, valid)

    def _aliases(self):
        """Expose dial labels for the picker without interpreting an utterance."""
        channels = (*self.stations, *self.channels.values())
        aliases = {ch.id: list(getattr(ch, "aliases", ())) for ch in channels}
        known = {compact(label).replace("-", "") for ch in channels
                 for label in (ch.name, *aliases[ch.id])}
        for label in DIAL_LABELS:
            if label.replace("-", "") not in known:
                channel = self.channel(label)
                if channel:
                    aliases[channel.id].append(label)
                    known.add(label.replace("-", ""))
        return aliases

    def add_file(self, path, slot, root, personal):
        if not path.is_file() or path.is_symlink() or path.name.startswith("."):
            return
        key = slot.key
        existing = self.items.get(key)
        if existing and (not slot.show or (existing.season, existing.season_name, existing.episode)
                         == (slot.season, slot.season_name, slot.episode)):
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
        defaults = (path.stem, "本地", "", "", "")
        if not personal and path.parent == root:
            defaults = PROGRAMMES.get(key, defaults)
        fields = ("title", "genre", "tags", "synopsis", "credit")
        data = dict(zip(fields, defaults))
        data.setdefault("credit", "Mixkit · 影像选辑 · 原创配乐")
        data.update({k: str(meta[k]) for k in fields if meta.get(k)})
        genre = slot.category or data["genre"]
        data["genre"] = GENRE_ALIASES.get(genre, genre)
        if slot.show:
            season = slot.season_name or f"第{slot.season}季"
            title = f"{slot.series} · {season} 第{slot.episode}集"
            data["title"] = title + (" · " + data["title"] if meta.get("title") else "")
            data["tags"] += " " + path.stem
            if existing:
                # A new folder or changed season label can reorder the set on rescan.
                # Preserve stable file IDs, cached frames, durations and progress.
                self.items[key] = replace(existing, title=data["title"], season=slot.season,
                                          season_name=slot.season_name, episode=slot.episode)
                self.version += 1
                return
        video = self._url(path)
        parent = root / slot.category / slot.series
        poster = (cover(parent / "cover") if slot.show else None) or cover(path.with_suffix(""))
        self.items[key] = Programme(key, seconds=seconds, video=video,
                                    cover=self._url(poster) if poster else "",
                                    show=slot.show, series=slot.series, season=slot.season,
                                    episode=slot.episode, season_name=slot.season_name, personal=personal, **data)
        if self.inspector and (not seconds or not poster) and path.stat().st_size:
            self.pending.append(key)
        genre = data["genre"]
        # Build the device's vocabulary at import, including user-added genres.
        # Explicit genre names take priority over generated collection labels.
        self.genre_labels[genre] = genre
        labels = [genre] + [k for k, v in GENRE_ALIASES.items() if v == genre]
        for label in labels:
            for suffix in ("", "类", "节目", "视频", "片库"):
                self.genre_labels.setdefault(label + suffix, genre)

    def _url(self, path):
        stat = path.stat()
        name = token(f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}")
        url = "/media/" + name + path.suffix.lower()
        self.files[url] = path
        return url

    def probe(self, key):
        """Read media outside the TV lock. Publish only complete results."""
        item = self.items[key]
        try:
            duration, poster = self.inspector.inspect(self.files[item.video], not item.cover)
            return key, duration, poster
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return key, 0, None

    def apply_probe(self, key, duration, poster):
        item = self.items[key]
        if not duration and not poster:
            return
        # A sidecar may have appeared while FFmpeg was reading this file.
        url = item.cover or (self._url(poster) if poster else "")
        self.items[key] = replace(item, seconds=item.seconds or duration, cover=url)
        if item.show and poster:
            for other in self.series[item.show]:
                if not self.items[other].cover:
                    self.items[other] = replace(self.items[other], cover=url)
        self.version += 1

    def card_id(self, key):
        """The first episode represents the whole show in favourites."""
        item = self.items[key]
        return self.series[item.show][0] if item.show else key

    def neighbour(self, key, step):
        item = self.items.get(key)
        if item and item.show:
            keys = self.series[item.show]
            pos = keys.index(key) + step
            if 0 <= pos < len(keys):
                return keys[pos]
        return None

    def channel(self, value: str) -> Optional[Union[Channel, Station]]:
        if not isinstance(value, str) or not value.strip():
            return None
        # The TV displays zero-padded dial numbers. Normalise a complete dial
        # argument only, keeping the extension of a distinct channel like 5+.
        dial = compact(value)
        for suffix in ("号频道", "频道", "号台", "台"):
            if dial.endswith(suffix):
                dial = dial.removesuffix(suffix)
                break
        if dial.removesuffix("+").isdecimal():
            value = dial.lstrip("0") or "0"
        key = compact(value)
        exact = DIAL_LABELS.get(key, key)
        if self.stations:
            for station in self.stations:
                if station.matches(value) or exact == station.name:
                    return station
        for ch in self.channels.values():
            if value in (ch.id, ch.number, ch.name) or (not self.stations and exact == ch.name):
                return ch
        return None

    def genre(self, label):
        if not isinstance(label, str) or not label.strip():
            return None
        return self.genre_labels.get(label.strip())

    def works(self):
        """One catalogue entry per film or series, in the same order as the shelves."""
        for item in self.items.values():
            if not item.show or item.id == self.series[item.show][0]:
                yield item

    def title_matches(self, label, *, series_only=False, partial=False):
        """Match only the title argument supplied by a tool, never tags or user text."""
        key = compact(label)
        if not key:
            return []
        matches = []
        for item in self.works():
            if series_only and not item.show:
                continue
            name = compact(item.series or item.title)
            if (key in name if partial else key == name):
                matches.append(item)
        return matches

    def search_library(self, genre="", keyword=""):
        """Return public identifiers and display names, without paths or viewing data."""
        category = self.genre(genre)
        term = compact(keyword)
        results = []
        for item in self.works():
            if genre and item.genre != category:
                continue
            title = item.series or item.title
            if term and not any(term in compact(s) for s in (title, item.tags, item.synopsis)):
                continue
            row = {"id": item.id, "title": title, "genre": item.genre}
            if item.show:
                row.update(show=item.show, episodes=len(self.series[item.show]))
            results.append(row)
        return results

    def matches(self, keyword):
        q = compact(keyword)
        titles = [item for item in self.items.values() if q == compact(item.title)]
        if titles:
            return titles
        return [item for item in self.items.values()
                if q in compact(" ".join([item.title, item.genre, item.tags, item.synopsis]))]

    def guide(self, at):
        rows = []
        for ch in self.channels.values():
            current = ch.airing(at, self.items)
            cursor = current["start"] + self.items[current["id"]].seconds
            index = ch.lineup.index(current["id"])
            upcoming = []
            for step in range(1, min(len(ch.lineup), 4)):
                key = ch.lineup[(index + step) % len(ch.lineup)]
                upcoming.append({"id": key, "start": cursor})
                cursor += self.items[key].seconds
            rows.append({"channel_id": ch.id, "name": ch.name, "number": ch.number, "group": "本地轮播",
                         "aliases": self.channel_aliases[ch.id], "upcoming": upcoming, **current})
        return rows

    def public(self):
        return [asdict(item) for item in self.items.values()]
