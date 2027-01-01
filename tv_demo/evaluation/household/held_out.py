"""Validate private household annotations using only the standard library and TV tools."""
from __future__ import annotations

import json

from tv_demo.television.catalog import LOCAL_CHANNELS, PLAYLISTS
from tv_demo.television.tools import Command, validate

FIELDS = ("音量", "亮度", "静音", "WiFi", "电源", "频道", "节目", "电视", "定时关机",
          "剩余", "暂停", "下档", "页面")
EPG = (*LOCAL_CHANNELS.values(), *(name for _, name in PLAYLISTS.values()))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "JSON 含重复字段")
    return obj


def fields(obj, required=(), optional=()):
    require(isinstance(obj, dict) and set(required) <= obj.keys() <= set(required) | set(optional),
            "字段缺失或存在额外字段")


def label(value):
    require(isinstance(value, str) and value and value == value.strip(), "需要非空字符串，首尾无空白")


def check_goal(goal, *, nested=False):
    require(isinstance(goal, dict) and len(goal) == 1, "每轮需要一个目标")
    name, args = next(iter(goal.items()))
    if name in ("hold", "unsupported", "ask"):
        require(not nested, "多动作不能包含保持、能力缺口或追问")
        label(args)
    elif name == "steps":
        require(not nested and isinstance(args, list) and len(args) >= 2, "多动作须有至少两个单项目标")
        for step in args:
            check_goal(step, nested=True)
    elif name == "small_step":
        fields(args, ("field", "direction"))
        require(args["field"] in ("volume", "brightness") and type(args["direction"]) is int
                and args["direction"] in (-1, 1), "隐含微调的对象或方向不合法")
    elif name == "status":
        require(isinstance(args, dict) and len(args) == 1 and (
            args.get("field") in FIELDS or args.get("channel") in EPG), "请选择可核对的状态字段或本地轮播节目单")
    else:
        validate(Command(name, args))
        if name == "watch":
            require("start_over" not in args, "请用 restart 对当前影片标注从头播放")
        if name == "favorite" and "id" in args:
            label(args["id"])


def check_scene(scene):
    fields(scene, optional=("setup", "focus"))
    if "focus" in scene:
        label(scene["focus"])
    setup = scene.get("setup", [])
    require(isinstance(setup, list), "setup 必须为数组")
    for command in setup:
        if command == ["signal"]:
            continue
        require(isinstance(command, list) and len(command) in (1, 2), "初态步骤须包含工具名和可选参数")
        tool = validate(Command(command[0], command[1] if len(command) == 2 else {}))
        require(tool.effect == "write", "只有设备写操作可用于准备初态")


def check_case(case):
    common = ("id", "group", "source", "style")
    multi = isinstance(case, dict) and "turns" in case
    content = ("turns",) if multi else ("text", "goal")
    fields(case, (*common, "starts", *content), ("pair",) if multi else ("pair", "wait"))
    for key in common:
        label(case[key])
    if "pair" in case:
        label(case["pair"])
    starts = case["starts"]
    require(isinstance(starts, list) and starts, "至少指定一个初态")
    for start in starts:
        label(start)
    require(len(set(starts)) == len(starts), "初态名重复")
    script = case["turns"] if multi else [case]
    require(isinstance(script, list) and (not multi or len(script) >= 2), "连续对话至少两轮")
    for turn in script:
        if multi:
            fields(turn, ("text", "goal"), ("wait",))
        label(turn["text"])
        require(len(turn["text"]) <= 500, "原话超过 500 字")
        wait = turn.get("wait", 0)
        require(type(wait) is int and 0 <= wait <= 86400, "每轮等待时间须为 0–86400 整秒")
        check_goal(turn["goal"])


def load_held_out(path):
    """Produce the same episodes as scenarios.load, isolated from all development parts."""
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
    fields(data, ("schema_version", "split", "scenes", "cases"))
    require(type(data["schema_version"]) is int and data["schema_version"] == 1
            and data["split"] == "held_out", "需要版本 1 的 held_out 文件")
    scenes, cases = data["scenes"], data["cases"]
    require(isinstance(scenes, dict) and scenes and isinstance(cases, list) and cases, "初态和题目均不能为空")
    for i, (key, scene) in enumerate(scenes.items(), 1):
        try:
            label(key)
            check_scene(scene)
        except ValueError as exc:
            raise ValueError(f"第 {i} 个初态无效，{exc}") from exc
    episodes, ids = [], set()
    for i, case in enumerate(cases, 1):
        try:
            check_case(case)
            require(case["id"] not in ids, "题号重复")
            ids.add(case["id"])
            for start in case["starts"]:
                require(start in scenes, "引用了未声明初态")
                episodes.append(dict(part="held_out", case=case, start=start, scene=scenes[start]))
        except ValueError as exc:
            raise ValueError(f"第 {i} 题无效，{exc}") from exc
    return episodes
