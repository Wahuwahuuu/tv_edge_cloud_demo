"""Views of one TV snapshot. No task labels, query inspection or state of their own."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math

from .tools import BadArguments

VIEWS = ("legacy", "compact", "full")
HISTORY = ("clarify", "user", "none")


def observe(tv, state, view="full"):
    """Build JSON data from the very same snapshot used for action binding."""
    if view not in VIEWS:
        raise BadArguments("未知观测方式")
    playing = state["playing"]
    screen = state["current_app"] if state["power"] == "ON" else "未开机"
    if view == "legacy":
        return {"screen": screen, "paused": bool(playing.get("id") and playing["paused"]),
                "muted": state["muted"]}

    def film(key):
        item = tv.catalog.items.get(key)
        return {"id": item.id, "title": item.title, "genre": item.genre} if item else None

    focus = tv.focus_id(state)
    current = film(playing.get("id"))
    now = {"mode": playing["mode"], "paused": playing["paused"], "film": current}
    if playing["mode"] in ("live", "broadcast"):
        now["channel"] = state["channel"]
    if playing["mode"]:
        now["signal"] = "paused" if playing["paused"] else playing.get("signal") or "pending"
    data = {"page": state["page"], "screen": screen, "power": state["power"],
            "focus": film(focus), "playing": now, "muted": state["muted"]}
    if view == "full":
        now.update(playing)
        if current:
            now["duration"] = tv.catalog.items[current["id"]].seconds
            now.setdefault("resolution", "")
        data.update({key: state[key] for key in (
            "time", "rev", "volume", "brightness", "wifi_enabled", "channel", "sleep_at",
            "picture_mode", "picture_fit", "browse_page", "keyword")})
        remaining = state["sleep_at"]
        data["sleep_remaining_seconds"] = (None if remaining is None else
                                           max(0, math.ceil(remaining - state["time"])))
    return data


def render(view, data):
    """Project a configured observation into the existing model's user message.

    All labels describe actual device fields, never inferred intent.
    """
    text = "当前屏幕：" + data["screen"]
    if view == "legacy":
        return text + ("（暂停中）" if data["paused"] else "") + ("，电视静音中" if data["muted"] else "")
    p = data["playing"]
    fields = [("焦点影片", (data["focus"] or {}).get("title")),
              ("在播影片", (p["film"] or {}).get("title")),
              ("播放状态", p.get("signal")), ("在播频道", p.get("channel"))]
    if view == "compact" and data["muted"]:
        fields.append(("静音", True))
    if view == "full":
        fields += [("电源", data["power"]), ("音量", data["volume"]), ("亮度", data["brightness"]),
                   ("静音", data["muted"]), ("Wi-Fi", data["wifi_enabled"]), ("频道", data["channel"]),
                   ("进度秒", int(p["position"]) if "position" in p else None),
                   ("总时长秒", p.get("duration")), ("节目分类", (p["film"] or {}).get("genre")),
                   ("定时剩余秒", data["sleep_remaining_seconds"]),
                   ("画面模式", data["picture_mode"]), ("画面比例", data["picture_fit"])]
    return "\n".join([text] + [k + "=" + json.dumps(v, ensure_ascii=False) for k, v in fields
                               if v is not None or view == "full"])


@dataclass(frozen=True)
class InputProfile:
    observation: str = "legacy"
    history: str = "clarify"

    def __post_init__(self):
        if self.observation not in VIEWS or self.history not in HISTORY:
            raise BadArguments("观测或历史设置无效")

    def context(self, last, mode):
        """Read one adjacent turn for the adapter. Exclude all device replies."""
        if self.history == "none" or not last or last.get("mode") != mode or last.get("source") != "model":
            return []
        if last.get("info") or last["result"] in ("stale", "offline"):
            return []
        user = {"role": "user", "content": last["query"]}
        if self.history == "clarify" and last["result"] == "ask":
            # Only a real ask tool opens clarification. Do not infer it from punctuation.
            return [user, {"role": "assistant", "content": last["reply"]}]
        return [user]

    def messages(self, context):
        """The default model sees only a real clarification exchange.

        The rule adapter can still check a follow-up against the previous user
        request without sending an old number to the model.
        """
        return context if self.history == "user" or len(context) == 2 else []
