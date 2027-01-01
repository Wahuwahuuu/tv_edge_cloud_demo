"""Read-only, user-selected city weather. No location detection or general URL tool."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import http.client
import json
import math
from threading import Lock
import time
from urllib.parse import urlencode

from .tools import BadArguments, Unavailable

DAYS = ("今天", "明天", "后天")
CONDITIONS = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "有雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "较强毛毛雨", 56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨", 71: "小雪",
    73: "中雪", 75: "大雪", 77: "米雪", 80: "小阵雨", 81: "阵雨", 82: "强阵雨",
    85: "阵雪", 86: "强阵雪", 95: "雷暴", 96: "雷暴伴冰雹", 99: "强雷暴伴冰雹",
}


class WeatherError(Unavailable):
    code = "weather_unavailable"


class Offline(WeatherError):
    code = "network_offline"


def city_text(value):
    """Only the dedicated, visible city form can initiate geocoding."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not (2 <= len(value) <= 40 and any(ch.isalpha() for ch in value)):
        return ""
    return value if all(ch.isalpha() or ch in " .·-'’" for ch in value) else ""


def _get(host, path, params):
    conn = http.client.HTTPSConnection(host, timeout=5)
    try:
        conn.request("GET", path + "?" + urlencode(params), headers={"Accept": "application/json"})
        res = conn.getresponse()
        if res.status == 429:
            raise WeatherError("天气查询较频繁，请稍后再试")
        if res.status != 200:
            raise WeatherError("天气服务暂时不可用，请稍后重试")
        raw = res.read(65537)
        if len(raw) > 65536:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("error"):
            raise ValueError
        return data
    except WeatherError:
        raise
    except (OSError, http.client.HTTPException) as exc:
        raise WeatherError("暂时连不上天气服务，请检查网络后重试") from exc
    except (ValueError, RecursionError) as exc:
        raise WeatherError("天气服务返回的数据不完整，请稍后重试") from exc
    finally:
        conn.close()


def _number(n, low, high):
    if type(n) not in (int, float) or not low <= n <= high or not math.isfinite(n):
        raise ValueError
    return n


def city_record(data):
    """Keep only city-level coordinates and labels from a selected result."""
    try:
        key, name = data["id"], data["name"]
        if type(key) is not int or key <= 0 or not isinstance(name, str) or not 0 < len(name) <= 64:
            return None
        fields = [data.get(k) for k in ("region", "admin2", "admin1", "country")]
        region = " · ".join(dict.fromkeys(v for v in fields if isinstance(v, str) and v and v != name))
        return dict(id=key, name=name, region=region[:120], latitude=round(_number(data["latitude"], -90, 90), 2),
                    longitude=round(_number(data["longitude"], -180, 180), 2))
    except (KeyError, TypeError, ValueError):
        return None


def _forecast(data, now):
    offset = _number(data["utc_offset_seconds"], -12 * 3600, 14 * 3600)
    local = datetime.fromtimestamp(now, timezone(timedelta(seconds=offset))).replace(tzinfo=None)
    current, daily = data["current"], data["daily"]
    at = datetime.fromisoformat(current["time"])
    if abs((local - at).total_seconds()) > 5400 or at.date() != local.date():
        raise WeatherError("还没有查到当地最新天气，请稍后重试")
    days = []
    for i, label in enumerate(DAYS):
        when = date.fromisoformat(daily["time"][i])
        if when != local.date() + timedelta(days=i):
            raise ValueError
        low = _number(daily["temperature_2m_min"][i], -100, 80)
        high = _number(daily["temperature_2m_max"][i], low, 80)
        chance = daily["precipitation_probability_max"][i]
        days.append(dict(day=label, date=when.isoformat(), condition=CONDITIONS[daily["weather_code"][i]],
                         low=round(low), high=round(high),
                         rain=None if chance is None else round(_number(chance, 0, 100))))
    return dict(time=current["time"], offset=offset, condition=CONDITIONS[current["weather_code"]],
                temperature=round(_number(current["temperature_2m"], -100, 80), 1),
                days=days, source="Open-Meteo")


class Weather:
    def __init__(self, get=_get, clock=time.time):
        self._get, self._clock = get, clock
        self._lock = Lock()
        self._choices = {}
        self._last = None

    def cities(self, name):
        name = city_text(name)
        if not name:
            raise BadArguments("请输入城市名，支持中文或英文")
        data = self._get("geocoding-api.open-meteo.com", "/v1/search",
                         dict(name=name, count=6, language="zh", format="json"))
        rows = data.get("results", [])
        if not isinstance(rows, list):
            raise WeatherError("暂时无法查找城市，请稍后重试")
        places = {}
        for row in rows:
            place = city_record(row)
            if place:
                places[place["id"]] = place
        with self._lock:
            self._choices = places
        return [{k: p[k] for k in ("id", "name", "region")} for p in places.values()]

    def select(self, key):
        with self._lock:
            if type(key) is not int or key not in self._choices:
                raise BadArguments("请重新搜索并选择天气城市")
            return self._choices[key].copy()

    def recent(self, city_id, online):
        """A follow-up can reuse this card, never silently refresh a one-off city."""
        now = self._clock()
        with self._lock:
            if self._last:
                key, at, reading = self._last
                local = datetime.fromtimestamp(now, timezone(timedelta(seconds=reading["offset"])))
                if (key == city_id and 0 <= now - at < 600
                        and local.date().isoformat() == reading["days"][0]["date"]):
                    return dict(reading, cached=True, offline=not online)
        return None

    def forecast(self, place, online):
        cached = self.recent(place["id"], online)
        if cached:
            return cached
        if not online:
            raise Offline("电视网络已关闭，联网后才能查询天气")
        raw = self._get("api.open-meteo.com", "/v1/forecast", dict(
            latitude=place["latitude"], longitude=place["longitude"], timezone="auto", forecast_days=3,
            current="temperature_2m,weather_code",
            daily="temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max"))
        try:
            reading = _forecast(raw, self._clock())
        except WeatherError:
            raise
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
            raise WeatherError("暂时没有完整的三日天气，请稍后重试") from exc
        with self._lock:
            self._last = (place["id"], self._clock(), reading)
        return dict(reading, cached=False, offline=False)
