"""用 python3 -m tv_demo 启动指定入口，保留各模块原有的参数和退出码。"""

import argparse
import sys
from importlib import import_module
from pathlib import Path

# The Windows embeddable runtime deliberately ignores the current directory.
# Running this file by path also works from a relocated, isolated distribution.
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

COMMANDS = {
    "tv": ("tv_demo.television.server", "打开交互电视，使用本机模型和真实媒体"),
    "commands": ("tv_demo.evaluation.tv_commands", "评测电视机指令，比较设备直调和两种本机助手模式"),
    "household": ("tv_demo.evaluation.household.cli", "家庭电视指令扩展评测，支持连续对话、目录检查与离线复核"),
    "web": ("tv_demo.apps.web_app", "启动旧版评测台"),
    "demo": ("tv_demo.apps.demo", "运行命令行演示"),
    "semantic": ("tv_demo.evaluation.semantic_eval", "三路语义评测与计划回放"),
    "eval": ("tv_demo.evaluation.eval_runner", "运行原 32 题功能回归"),
    "report": ("tv_demo.evaluation.make_report", "从评测记录生成报告"),
    "smoke": ("tv_demo.runtime.agent_runtime", "检查运行时与工具调用"),
}

# A portable TV carries the same runtime, without research data or evaluation entry points.
if not Path(__file__).with_name("evaluation").is_dir():
    COMMANDS = {"tv": COMMANDS["tv"]}


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python3 -m tv_demo",
        description="智能电视 Demo。运行 python3 -m tv_demo <子命令> --help 查看参数。",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "command",
        choices=COMMANDS,
        metavar="子命令",
        help="\n".join(f"{name:10}{label}" for name, (_, label) in COMMANDS.items()),
    )
    # 只解析命令名。子命令的 --help 和其他选项由原来的解析器处理。
    command = parser.parse_args(sys.argv[1:2] or ["tv"]).command
    module, _ = COMMANDS[command]
    sys.argv[:2] = [f"{parser.prog} {command}"]
    import_module(module).main()


if __name__ == "__main__":
    main()
