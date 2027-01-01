"""Run the household TV suite, or audit an existing capture entirely offline."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from tv_demo.evaluation.tv_commands import Catalog, HOME, MODEL, STATIONS
from tv_demo.television.observation import HISTORY, VIEWS
from .capture import collect
from .metrics import summarize
from .replay import prepare, score
from .report import write_report
from .scenarios import DATA, PARTS, load


@contextmanager
def catalog_for(media, sample):
    if not sample:
        yield Catalog(media, stations=STATIONS)
        return
    # Exercise the same catalogue discovery code on metadata only. No downloads.
    durations = json.loads((DATA / "durations.json").read_text(encoding="utf-8"))
    with TemporaryDirectory(prefix="sparklabtv-catalog-") as tmp:
        for key, seconds in durations.items():
            (Path(tmp) / (key + ".mp4")).touch()
            (Path(tmp) / (key + ".json")).write_text(json.dumps({"seconds": seconds}), encoding="utf-8")
        yield Catalog(Path(tmp), stations=STATIONS)


def run(args):
    episodes = load(args.part, args.only, massive=args.massive)
    base = args.replay or args.out_dir
    output = (args.out_dir or args.replay / "report") if args.replay else base / "report"
    with catalog_for(args.media or HOME / "media", args.sample_catalog) as catalog:
        refs = prepare(episodes, catalog)
        new_calls = 0
        if not args.replay and not args.device_only:
            for part in args.part:
                subset = [e for e in episodes if e["part"] == part]
                if subset:
                    options = copy(args)
                    options.out_dir = base / part
                    new_calls += collect(subset, catalog, options)
        rows, model = score(episodes, catalog, refs, None if args.device_only else base,
                            verify_device=args.verify_device)
        meta = summarize(rows, model, catalog)
        meta.update(sample_catalog=args.sample_catalog, replay=bool(args.replay),
                    subset=bool(args.only), new_calls=new_calls)
        if args.verify_device:
            meta["verified_device_turns"] = sum(len(row["modes"]) for row in rows)
        write_report(output, meta, rows, catalog)
        return meta


def main(argv=None):
    p = argparse.ArgumentParser(description="SparkLabTV 家庭电视指令公开开发回归，独立电视状态")
    p.add_argument("--part", nargs="+", choices=PARTS + ("massive",), help="选择一个或多个分区")
    p.add_argument("--massive", type=Path, help="额外加入 MASSIVE 1.1 的 zh-CN.jsonl，本地读取")
    p.add_argument("--only", nargs="+", default=[], help="题号，例如 GEN001 PAIR001 DIA001。会覆盖该题全部初态")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--device-only", action="store_true", help="只跑设备直调，不启动模型")
    mode.add_argument("--replay", type=Path, help="从采集根目录读原始记录，离线重判，不发模型请求")
    mode.add_argument("--resume", action="store_true", help="复用指定输出目录，跳过已完整记录的场景")
    p.add_argument("--verify-device", action="store_true", help="回放已执行动作并逐轮核对设备状态，配合 --replay")
    p.add_argument("--observation", choices=VIEWS, default="legacy", help="采集时的助手观测方式")
    p.add_argument("--history", choices=HISTORY, default="clarify", help="采集时的助手历史设置")
    catalog = p.add_mutually_exclusive_group()
    catalog.add_argument("--media", type=Path, help="本机媒体目录，默认使用应用片库")
    catalog.add_argument("--sample-catalog", action="store_true", help="临时使用内置节目元数据，无需媒体文件")
    p.add_argument("--out-dir", type=Path, help="采集根目录。--replay 时为报告输出目录")
    p.add_argument("--connect-port", type=int, help="复用已有本机 llama-server")
    p.add_argument("--weights", type=Path, default=HOME / "models" / (MODEL + ".gguf"))
    p.add_argument("--engine", type=Path)
    p.add_argument("--model", default=MODEL)
    args = p.parse_args(argv)
    if args.verify_device and not args.replay:
        p.error("--verify-device 需要提供 --replay 目录")
    if not args.part:
        args.part = PARTS + (("massive",) if args.massive else ())
    if args.massive and "massive" not in args.part:
        p.error("--massive 需要在 --part 中保留 massive 分区")
    if args.resume and not args.out_dir:
        p.error("断点继续需要 --out-dir 指定原采集目录")
    if not args.replay and not args.out_dir:
        args.out_dir = HOME / "household" / time.strftime("%Y%m%d_%H%M%S")
    try:
        run(args)
    except (ValueError, OSError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
