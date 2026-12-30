#!/usr/bin/env python3
"""
模拟智能电视状态机、离线确定性节目单/实时赛事库与全量设备快照（T01）。

职责：
1. 维护模拟电视核心状态（power / channel / volume / brightness / wifi_enabled / current_app）
   以及写操作审计日志 `mutation_log`。
2. 提供离线确定性 EPG 节目单（12 个频道）与实时赛事库（8 场篮/足/排球赛，含直播中与已结束状态），
   确保无外部网络依赖即可稳定复现“只查防误换台”“先查比分差再换台”“超时保原状”等场景。
3. 构造约 4.5 KB 的全量屏幕与全屋设备状态 JSON（对齐 Week02 HomeBench 4,837 B 中位量级），
   用于端云上下文压缩（raw vs compressed）对比测试。
"""

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# 1. 离线确定性频道与 EPG 节目单（12 个频道）
# ---------------------------------------------------------------------------
OFFLINE_EPG: List[Dict[str, Any]] = [
    {
        "channel_id": "ch_01",
        "channel_name": "CCTV-1 综合",
        "aliases": ["CCTV-1", "CCTV1", "央视一套", "一套", "综合频道"],
        "category": "综合",
        "hd": True,
        "slots": {
            "morning": {"program": "朝闻天下", "time": "06:00-08:30", "status": "finished"},
            "afternoon": {"program": "今日说法", "time": "12:38-13:10", "status": "finished"},
            "now": {"program": "焦点访谈（重播）", "time": "19:38-20:00", "status": "live"},
            "evening": {"program": "黄金档剧场：《繁花》第12集", "time": "20:05-21:45", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_05",
        "channel_name": "CCTV-5 体育",
        "aliases": ["CCTV-5", "CCTV5", "央视体育", "五套", "体育频道"],
        "category": "体育",
        "hd": True,
        "slots": {
            "morning": {"program": "体育晨报", "time": "07:00-08:00", "status": "finished"},
            "afternoon": {"program": "CBA 常规赛：辽宁本钢 vs 广东宏远（已完赛）", "time": "15:00-17:15", "status": "finished"},
            "now": {"program": "中超焦点战直播：上海海港 vs 山东泰山", "time": "19:35-21:30", "status": "live"},
            "evening": {"program": "欧冠焦点战前瞻与 CBA 辽宁 vs 广东全场集锦", "time": "21:35-23:00", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_05p",
        "channel_name": "CCTV-5+ 体育赛事",
        "aliases": ["CCTV-5+", "CCTV5+", "五加", "赛事频道"],
        "category": "体育",
        "hd": True,
        "slots": {
            "morning": {"program": "网球大师赛精选", "time": "09:00-11:00", "status": "finished"},
            "afternoon": {"program": "世界斯诺克锦标赛", "time": "14:00-17:00", "status": "finished"},
            "now": {"program": "世界女排联赛直播：中国女排 vs 巴西女排", "time": "19:30-21:30", "status": "live"},
            "evening": {"program": "F1 排位赛精华", "time": "22:00-23:30", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_06",
        "channel_name": "CCTV-6 电影",
        "aliases": ["CCTV-6", "CCTV6", "电影频道", "六套"],
        "category": "电影",
        "hd": True,
        "slots": {
            "morning": {"program": "佳片有约：《楚门的世界》", "time": "09:15-11:10", "status": "finished"},
            "afternoon": {"program": "国风动画：《长安三万里》", "time": "14:20-17:05", "status": "finished"},
            "now": {"program": "科幻大片：《流浪地球2》（4K修复版）", "time": "19:30-22:20", "status": "live"},
            "evening": {"program": "《流浪地球2》（4K修复版）及幕后纪录片", "time": "20:00-23:00", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_13",
        "channel_name": "CCTV-13 新闻",
        "aliases": ["CCTV-13", "CCTV13", "新闻频道", "新闻台", "央视新闻"],
        "category": "新闻",
        "hd": True,
        "slots": {
            "morning": {"program": "新闻直播间", "time": "08:00-12:00", "status": "finished"},
            "afternoon": {"program": "新闻30分", "time": "12:00-12:30", "status": "finished"},
            "now": {"program": "共同关注（直播中）", "time": "18:00-20:00", "status": "live"},
            "evening": {"program": "东方时空与国际时讯", "time": "20:00-22:30", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_14",
        "channel_name": "CCTV-14 少儿",
        "aliases": ["CCTV-14", "CCTV14", "少儿频道", "儿童频道", "动画频道"],
        "category": "少儿",
        "hd": True,
        "slots": {
            "morning": {"program": "智慧树", "time": "08:30-09:30", "status": "finished"},
            "afternoon": {"program": "大头儿子和小头爸爸", "time": "16:00-17:30", "status": "finished"},
            "now": {"program": "动画大放映：《熊出没·伴我熊芯》", "time": "19:00-20:30", "status": "live"},
            "evening": {"program": "睡前绘本故事会", "time": "20:30-21:30", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_sp1",
        "channel_name": "体育一台",
        "aliases": ["体育1台", "Sports-1", "体一"],
        "category": "体育",
        "hd": True,
        "slots": {
            "morning": {"program": "体育健身课", "time": "08:00-09:30", "status": "finished"},
            "afternoon": {"program": "CBA 常规赛：北京北汽 vs 上海久事（已完赛）", "time": "15:30-17:30", "status": "finished"},
            "now": {"program": "CBA 常规赛直播：浙江广厦 vs 新疆飞虎", "time": "19:35-21:40", "status": "live"},
            "evening": {"program": "篮球战术复盘夜话", "time": "21:45-22:45", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_sp2",
        "channel_name": "体育二台",
        "aliases": ["体育2台", "Sports-2", "体二"],
        "category": "体育",
        "hd": True,
        "slots": {
            "morning": {"program": "NBA 五佳球合集", "time": "08:30-10:00", "status": "finished"},
            "afternoon": {"program": "经典总决赛回放", "time": "14:00-16:30", "status": "finished"},
            "now": {"program": "NBA 焦点战直播：洛杉矶湖人 vs 波士顿凯尔特人", "time": "19:30-22:00", "status": "live"},
            "evening": {"program": "NBA 赛后新闻发布会", "time": "22:00-22:50", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_sp3",
        "channel_name": "体育三台",
        "aliases": ["体育3台", "Sports-3", "体三"],
        "category": "体育",
        "hd": True,
        "slots": {
            "morning": {"program": "西甲国家德比：皇家马德里 vs 巴塞罗那（已完赛）", "time": "04:00-06:00", "status": "finished"},
            "afternoon": {"program": "绿茵战术解析", "time": "15:00-16:30", "status": "finished"},
            "now": {"program": "英超焦点战直播：阿森纳 vs 曼城", "time": "19:30-21:30", "status": "live"},
            "evening": {"program": "英超全场集锦", "time": "21:40-23:00", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_hn",
        "channel_name": "湖南卫视",
        "aliases": ["芒果台", "湖南台"],
        "category": "卫视",
        "hd": True,
        "slots": {
            "morning": {"program": "快乐生活指南", "time": "09:00-11:00", "status": "finished"},
            "afternoon": {"program": "青春剧场", "time": "14:00-17:30", "status": "finished"},
            "now": {"program": "金鹰独播剧场：《去有风的地方》", "time": "19:30-21:10", "status": "live"},
            "evening": {"program": "《歌手》特别企划音乐现场", "time": "21:15-23:00", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_zj",
        "channel_name": "浙江卫视",
        "aliases": ["蓝台", "浙江台"],
        "category": "卫视",
        "hd": True,
        "slots": {
            "morning": {"program": "新闻深一度", "time": "08:00-09:00", "status": "finished"},
            "afternoon": {"program": "经典剧场", "time": "13:30-17:00", "status": "finished"},
            "now": {"program": "中国蓝剧场：《大江大河》", "time": "19:30-21:15", "status": "live"},
            "evening": {"program": "《奔跑吧》生态篇特别节目", "time": "21:20-22:50", "status": "upcoming"},
        },
    },
    {
        "channel_id": "ch_doc",
        "channel_name": "探索纪实",
        "aliases": ["纪实频道", "纪录片频道", "CCTV-9", "CCTV9"],
        "category": "纪实",
        "hd": True,
        "slots": {
            "morning": {"program": "《航拍中国》江苏篇", "time": "09:00-10:30", "status": "finished"},
            "afternoon": {"program": "《舌尖上的中国》精选", "time": "15:00-16:30", "status": "finished"},
            "now": {"program": "《宇宙时空之旅》第3集（4K）", "time": "19:30-20:30", "status": "live"},
            "evening": {"program": "《蓝色星球》深海探秘", "time": "20:35-22:00", "status": "upcoming"},
        },
    },
]


# ---------------------------------------------------------------------------
# 2. 离线确定性实时赛事库（含“直播中”与“已结束”对照，复现比分差场景）
# ---------------------------------------------------------------------------
OFFLINE_LIVE_SPORTS: List[Dict[str, Any]] = [
    {
        "match_id": "BBL-01",
        "sport": "basketball",
        "sport_zh": "篮球",
        "league": "CBA",
        "home": "浙江广厦",
        "away": "新疆飞虎",
        "score_home": 92,
        "score_away": 78,
        "score_diff": 14,
        "status": "live",
        "clock": "第4节 05:12",
        "channel": "体育一台",
    },
    {
        "match_id": "BBL-02",
        "sport": "basketball",
        "sport_zh": "篮球",
        "league": "NBA",
        "home": "洛杉矶湖人",
        "away": "波士顿凯尔特人",
        "score_home": 104,
        "score_away": 102,
        "score_diff": 2,
        "status": "live",
        "clock": "第4节 01:48",
        "channel": "体育二台",
    },
    {
        "match_id": "BBL-03",
        "sport": "basketball",
        "sport_zh": "篮球",
        "league": "CBA",
        "home": "辽宁本钢",
        "away": "广东宏远",
        "score_home": 99,
        "score_away": 98,
        "score_diff": 1,
        "status": "finished",
        "clock": "已完赛",
        "channel": "CCTV-5 体育",
    },
    {
        "match_id": "BBL-04",
        "sport": "basketball",
        "sport_zh": "篮球",
        "league": "CBA",
        "home": "北京北汽",
        "away": "上海久事",
        "score_home": 88,
        "score_away": 80,
        "score_diff": 8,
        "status": "finished",
        "clock": "已完赛",
        "channel": "体育一台",
    },
    {
        "match_id": "FTB-01",
        "sport": "football",
        "sport_zh": "足球",
        "league": "英超",
        "home": "阿森纳",
        "away": "曼城",
        "score_home": 2,
        "score_away": 1,
        "score_diff": 1,
        "status": "live",
        "clock": "下半场 78'",
        "channel": "体育三台",
    },
    {
        "match_id": "FTB-02",
        "sport": "football",
        "sport_zh": "足球",
        "league": "中超",
        "home": "上海海港",
        "away": "山东泰山",
        "score_home": 3,
        "score_away": 0,
        "score_diff": 3,
        "status": "live",
        "clock": "下半场 65'",
        "channel": "CCTV-5 体育",
    },
    {
        "match_id": "FTB-03",
        "sport": "football",
        "sport_zh": "足球",
        "league": "西甲",
        "home": "皇家马德里",
        "away": "巴塞罗那",
        "score_home": 2,
        "score_away": 2,
        "score_diff": 0,
        "status": "finished",
        "clock": "已完赛",
        "channel": "体育三台",
    },
    {
        "match_id": "VBL-01",
        "sport": "volleyball",
        "sport_zh": "排球",
        "league": "世界女排联赛",
        "home": "中国女排",
        "away": "巴西女排",
        "score_home": 2,
        "score_away": 1,
        "score_diff": 1,
        "status": "live",
        "clock": "第4局 18:16",
        "channel": "CCTV-5+ 体育赛事",
    },
]


# 构建频道别名映射表
_CHANNEL_ALIAS_MAP: Dict[str, str] = {}
for _ch in OFFLINE_EPG:
    _canon = _ch["channel_name"]
    _CHANNEL_ALIAS_MAP[_canon.lower()] = _canon
    _CHANNEL_ALIAS_MAP[_canon.replace(" ", "").lower()] = _canon
    for _alias in _ch.get("aliases", []):
        _CHANNEL_ALIAS_MAP[_alias.lower()] = _canon
        _CHANNEL_ALIAS_MAP[_alias.replace(" ", "").lower()] = _canon


def normalize_channel_name(raw_channel: str) -> str:
    """将口语/简称频道名规范化为 EPG 统一频道名称；未知频道原样保留。"""
    cleaned = str(raw_channel or "").strip()
    if not cleaned:
        return ""
    key = cleaned.lower()
    if key in _CHANNEL_ALIAS_MAP:
        return _CHANNEL_ALIAS_MAP[key]
    compact = cleaned.replace(" ", "").lower()
    if compact in _CHANNEL_ALIAS_MAP:
        return _CHANNEL_ALIAS_MAP[compact]
    for alias_key, canon in _CHANNEL_ALIAS_MAP.items():
        if alias_key and alias_key in compact:
            return canon
    return cleaned


def get_epg_entry(channel: str) -> Optional[Dict[str, Any]]:
    canon = normalize_channel_name(channel)
    for item in OFFLINE_EPG:
        if item["channel_name"] == canon:
            return copy.deepcopy(item)
    return None


def list_all_channels() -> List[str]:
    return [item["channel_name"] for item in OFFLINE_EPG]


# ---------------------------------------------------------------------------
# 3. 模拟电视状态机 + 写操作审计日志
# ---------------------------------------------------------------------------
STATE_FIELDS = ("power", "channel", "volume", "brightness", "wifi_enabled", "current_app")


@dataclass
class MockTVState:
    power: str = "ON"
    channel: str = "CCTV-1 综合"
    volume: int = 20
    brightness: int = 50
    wifi_enabled: bool = True
    current_app: str = "桌面 Launcher"
    mutation_log: List[Dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> Dict[str, Any]:
        return {
            "power": self.power,
            "channel": self.channel,
            "volume": self.volume,
            "brightness": self.brightness,
            "wifi_enabled": self.wifi_enabled,
            "current_app": self.current_app,
        }

    def reset_from_snapshot(self, snap: Optional[Dict[str, Any]] = None) -> None:
        base = {
            "power": "ON",
            "channel": "CCTV-1 综合",
            "volume": 20,
            "brightness": 50,
            "wifi_enabled": True,
            "current_app": "桌面 Launcher",
        }
        if snap:
            for k in STATE_FIELDS:
                if k in snap:
                    base[k] = snap[k]
        self.power = str(base["power"])
        self.channel = normalize_channel_name(str(base["channel"])) or "CCTV-1 综合"
        self.volume = max(0, min(100, int(base["volume"])))
        self.brightness = max(0, min(100, int(base["brightness"])))
        self.wifi_enabled = bool(base["wifi_enabled"])
        self.current_app = str(base["current_app"])
        self.mutation_log.clear()

    @classmethod
    def from_snapshot(cls, snap: Optional[Dict[str, Any]] = None) -> "MockTVState":
        st = cls()
        st.reset_from_snapshot(snap)
        return st

    def apply_changes(self, tool_name: str, updates: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """应用状态变更并向 `mutation_log` 写入字段级审计记录，返回本次实际改变的差分。"""
        diff: Dict[str, Dict[str, Any]] = {}
        ts_ms = round(time.time() * 1000.0, 2)
        for field_name, new_val in updates.items():
            if field_name not in STATE_FIELDS:
                continue
            old_val = getattr(self, field_name)
            if old_val != new_val:
                setattr(self, field_name, new_val)
                diff[field_name] = {"old": old_val, "new": new_val}
                self.mutation_log.append(
                    {
                        "seq": len(self.mutation_log) + 1,
                        "ts_ms": ts_ms,
                        "tool": tool_name,
                        "field": field_name,
                        "old_value": old_val,
                        "new_value": new_val,
                    }
                )
        return diff

    def diff_from(self, baseline_snapshot: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """对比当前状态与基准快照的字段级差分。"""
        curr = self.snapshot()
        diffs: Dict[str, Dict[str, Any]] = {}
        for k in STATE_FIELDS:
            if baseline_snapshot.get(k) != curr.get(k):
                diffs[k] = {"before": baseline_snapshot.get(k), "after": curr.get(k)}
        return diffs

    def has_changed_since(self, baseline_snapshot: Dict[str, Any]) -> bool:
        return bool(self.diff_from(baseline_snapshot))

    def get_previous_channel(self) -> Optional[str]:
        """从已执行的写操作审计日志中找回上一次换台前的原频道（避免返回当前频道自身）。"""
        for entry in reversed(self.mutation_log):
            if entry.get("field") == "channel":
                old_ch = str(entry.get("old_value") or "").strip()
                if old_ch and old_ch != self.channel:
                    return old_ch
        return None


# ---------------------------------------------------------------------------
# 4. 约 4.5 KB 全量屏幕与全屋设备状态 JSON（对齐 Week02 HomeBench 4,837 B 量级）
# ---------------------------------------------------------------------------
def build_full_screen_context(tv_state: Dict[str, Any]) -> Dict[str, Any]:
    """
    构造一份与智能电视 Launcher / 鸿蒙软总线家庭中枢对应的全量屏幕与设备状态快照。
    UTF-8 紧凑 JSON 体积约 4.5–4.9 KB，用于评测 raw 与 compressed 上下文模式。
    """
    return {
        "schema_version": "hisilicon-tv-home-ctx-v1",
        "device_profile": {
            "device_id": "STB-SIM-LIVING-ROOM-1",
            "chipset_ref": "Generic-Edge-TV-Reference-Simulator(offline)",
            "os": "HarmonyOS-TV-Sim",
            "resolution": "3840x2160@60Hz",
            "hdr_mode": "HDR10_VIVID",
            "audio_output": "HDMI_eARC_Soundbar",
            "network_ssid": "SEU-Lab-5G",
            "network_rssi_dbm": -52,
            "hdmi_ports": [
                {"port": "HDMI-1", "label": "机顶盒主输入", "active": True},
                {"port": "HDMI-2", "label": "游戏主机", "active": False},
                {"port": "HDMI-3", "label": "回音壁 eARC", "active": True},
            ],
            "installed_apps": [
                "电视直播", "桌面 Launcher", "央视频TV", "云视听极光",
                "银河奇异果", "酷喵影视", "哔哩哔哩云视听", "健身镜", "家庭相册",
            ],
        },
        "active_tv_state": copy.deepcopy(tv_state),
        "launcher_cards": [
            {"slot": 1, "title": "英超焦点战：阿森纳 vs 曼城", "channel": "体育三台", "tag": "直播中"},
            {"slot": 2, "title": "NBA：湖人 vs 凯尔特人", "channel": "体育二台", "tag": "直播中"},
            {"slot": 3, "title": "《流浪地球2》4K 修复版", "channel": "CCTV-6 电影", "tag": "热播"},
            {"slot": 4, "title": "共同关注晚间直播", "channel": "CCTV-13 新闻", "tag": "新闻"},
            {"slot": 5, "title": "《熊出没·伴我熊芯》", "channel": "CCTV-14 少儿", "tag": "少儿"},
            {"slot": 6, "title": "《宇宙时空之旅》4K", "channel": "探索纪实", "tag": "纪录片"},
        ],
        "epg_full_banner": [
            {
                "channel": ch["channel_name"],
                "category": ch["category"],
                "now": ch["slots"]["now"]["program"],
                "evening": ch["slots"]["evening"]["program"],
                "status": ch["slots"]["now"]["status"],
            }
            for ch in OFFLINE_EPG
        ],
        "softbus_home_devices": {
            "living_room": {
                "media_player": {
                    "state": tv_state.get("power", "ON"),
                    "volume": tv_state.get("volume", 20),
                    "brightness": tv_state.get("brightness", 50),
                    "channel": tv_state.get("channel", "CCTV-1 综合"),
                    "supported_methods": [
                        "switch_channel", "set_volume", "set_brightness", "toggle_wifi", "power_control"
                    ],
                },
                "air_conditioner": {"state": "ON", "mode": "heat", "target_temp": 24, "fan_speed": "auto"},
                "main_light": {"state": "ON", "brightness": 75, "color_temp": 4000},
                "curtain": {"state": "CLOSED", "degree": 0},
                "air_purifier": {"state": "ON", "pm25": 18, "mode": "silent"},
                "smart_speaker": {"state": "IDLE", "volume": 35, "muted": False},
            },
            "master_bedroom": {
                "media_player": {"state": "OFF", "volume": 15, "channel": "CCTV-1 综合"},
                "air_conditioner": {"state": "OFF", "mode": "heat", "target_temp": 23, "fan_speed": "low"},
                "bedside_lamp": {"state": "ON", "brightness": 30, "color_temp": 2700},
                "curtain": {"state": "CLOSED", "degree": 0},
                "humidifier": {"state": "ON", "humidity": 52, "water_level": "normal"},
            },
            "study_room": {
                "desk_lamp": {"state": "ON", "brightness": 85, "color_temp": 5000},
                "air_conditioner": {"state": "OFF", "mode": "auto", "target_temp": 22},
                "smart_plug_pc": {"state": "ON", "power_watt": 112.4},
                "router_mesh_node": {"state": "ONLINE", "clients": 9, "throughput_mbps": 420},
            },
            "kitchen": {
                "ceiling_light": {"state": "OFF", "brightness": 0},
                "water_heater": {"state": "ON", "target_temp": 45, "eco_mode": True},
                "fridge": {"state": "ON", "fridge_temp": 4, "freezer_temp": -18},
            },
            "balcony": {
                "balcony_light": {"state": "OFF", "brightness": 0},
                "washing_machine": {"state": "IDLE", "remaining_min": 0, "cycle": "cotton"},
            },
        },
    }


def _self_test() -> None:
    st = MockTVState()
    base = st.snapshot()
    assert base["brightness"] == 50
    assert len(st.mutation_log) == 0

    diff = st.apply_changes("set_volume", {"volume": 35})
    assert diff == {"volume": {"old": 20, "new": 35}}
    assert len(st.mutation_log) == 1
    assert st.has_changed_since(base)

    # 幂等写入不产生新变更
    diff_noop = st.apply_changes("set_volume", {"volume": 35})
    assert diff_noop == {}
    assert len(st.mutation_log) == 1

    # 数据集规模与快照字节体积检查
    assert len(OFFLINE_EPG) >= 10, f"EPG channel count {len(OFFLINE_EPG)} < 10"
    assert len(OFFLINE_LIVE_SPORTS) >= 6, f"Sports count {len(OFFLINE_LIVE_SPORTS)} < 6"
    ctx = build_full_screen_context(st.snapshot())
    ctx_bytes = len(json.dumps(ctx, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    assert 4000 <= ctx_bytes <= 5600, f"Expected ~4.5 KB screen context, got {ctx_bytes} B"
    print(f"[tv_state.py self-test OK] channels={len(OFFLINE_EPG)}, matches={len(OFFLINE_LIVE_SPORTS)}, full_ctx={ctx_bytes} B")


if __name__ == "__main__":
    _self_test()
