"""Run the household TV suite, or audit an existing capture entirely offline."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from copy import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from tv_demo.evaluation.tv_commands import Catalog, HOME, MODEL, STATIONS
from tv_demo.television.agent import PURE
from tv_demo.television.observation import HISTORY, VIEWS
from .capture import arms, collect
from .inference import endpoint
from .metrics import summarize
from .replay import prepare, recordings, score
from .report import write_comparison, write_report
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
    if args.cases:
        from .held_out import load_held_out
        episodes = load_held_out(args.cases)
    else:
        episodes = load(args.part, args.only, massive=args.massive)
    base = args.replay or args.out_dir
    raw = recordings(episodes, base) if args.replay else {}
    report_dir = "report"
    if raw:
        first = next(iter(raw.values()))
        saved = first.get("scope", "tv")
        if any(isinstance(r.get(field), dict) and r[field].keys() - {PURE}
               for r in raw.values() for field in arms(saved).values()):
            print("旧多模式轨迹仅读取纯模型记录，其余记录不参与统计。")
            report_dir = "report_pure"
        if args.scope and args.scope != saved:
            raise ValueError(f"采集入口为 {saved}，回放请省略 --scope 或使用原入口")
        args.scope = saved
        if not args.media and (first.get("experiment") or {}).get("sample_catalog"):
            args.sample_catalog = True
    with catalog_for(args.media or HOME / "media", args.sample_catalog) as catalog:
        refs = prepare(episodes, catalog)
        if args.validate_only:
            steps = sum(len(t["device"]) for scene in refs.values() for t in scene)
            print(f"校验通过，{len(refs)} 个场景，{sum(map(len, refs.values()))} 轮，"
                  f"{steps} 个参考步骤，未调用模型。")
            return
        added = Counter()
        if not args.replay and not args.device_only:
            for part in args.part:
                subset = [e for e in episodes if e["part"] == part]
                if subset:
                    options = copy(args)
                    options.out_dir = base / part
                    collect(subset, catalog, options, added=added)
            raw = recordings(episodes, base)
        output = (args.out_dir if args.replay else None) or base / report_dir
        results = {}
        scopes = arms(args.scope) if raw else ("device",)
        for scope in scopes:
            rows, model = score(episodes, catalog, refs, raw=raw, scope=scope, verify_device=args.verify_device)
            meta = summarize(rows, model, catalog)
            meta.update(sample_catalog=args.sample_catalog, replay=bool(args.replay), scope=scope,
                        split="held_out" if args.cases else "development",
                        subset=bool(args.only), new_calls=added[scope])
            if raw:
                meta["experiment"] = next(iter(raw.values())).get("experiment")
                meta["captured_calls"] = meta["overall"][PURE]["calls"]
            if args.verify_device:
                meta["verified_device_turns"] = len(rows)
            results[scope] = (meta, rows)
        for scope, (meta, rows) in results.items():
            write_report(output / scope if len(scopes) > 1 else output, meta, rows, catalog)
        if len(results) == 2:
            return write_comparison(output, results)
        return meta


def main(argv=None):
    p = argparse.ArgumentParser(description="SparkLabTV 家庭电视指令评测，开发回归与独立留出输入分开运行")
    p.add_argument("--cases", type=Path, help="只加载独立的 24 工具电视留出 JSON，与开发分区隔离")
    p.add_argument("--part", nargs="+", choices=PARTS + ("massive",), help="选择一个或多个分区")
    p.add_argument("--massive", type=Path, help="额外加入 MASSIVE 1.1 的 zh-CN.jsonl，本地读取")
    p.add_argument("--only", nargs="+", default=[], help="题号，例如 GEN001 PAIR001 DIA001。会覆盖该题全部初态")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--validate-only", action="store_true", help="只校验文件、初态及参考步骤，不生成逐题报告")
    mode.add_argument("--device-only", action="store_true", help="只跑设备直调，不启动模型")
    mode.add_argument("--replay", type=Path, help="从采集根目录读原始记录，离线重判，不发模型请求")
    mode.add_argument("--resume", action="store_true", help="复用指定输出目录，跳过已完整记录的场景")
    p.add_argument("--verify-device", action="store_true", help="回放已执行动作并逐轮核对设备状态，配合 --replay")
    p.add_argument("--scope", choices=("tv", "auto", "both"),
                   help="tv 仅控屏（默认），auto 执行 App 默认分流，both 对同一场景配对。回放自动识别")
    p.add_argument("--adapter", help="本地可信的 模块:工厂函数，给每段会话注入 assistant 或 adapters")
    p.add_argument("--observation", choices=VIEWS, default="legacy", help="采集时的助手观测方式")
    p.add_argument("--history", choices=HISTORY, default="clarify", help="采集时的助手历史设置")
    catalog = p.add_mutually_exclusive_group()
    catalog.add_argument("--media", type=Path, help="本机媒体目录，默认使用应用片库")
    catalog.add_argument("--sample-catalog", action="store_true", help="临时使用内置节目元数据，无需媒体文件")
    p.add_argument("--out-dir", type=Path, help="采集根目录。--replay 时为报告输出目录")
    backend = p.add_mutually_exclusive_group()
    backend.add_argument("--connect-port", type=int, help="复用已有本机 llama-server")
    backend.add_argument("--api-base", "--api_base", help="仅本次采集，显式使用兼容 Chat Completions 的服务 /v1 地址")
    p.add_argument("--api-key-env", help="仅指定凭据环境变量名，默认读取 SPARKLABTV_API_KEY（可空）")
    p.add_argument("--weights", type=Path, default=HOME / "models" / (MODEL + ".gguf"))
    p.add_argument("--engine", type=Path)
    p.add_argument("--model", default=MODEL)
    args = p.parse_args(argv)
    if not args.replay:
        args.scope = args.scope or "tv"
    if args.connect_port is not None and not 1 <= args.connect_port <= 65535:
        p.error("端口号无效")
    if args.api_key_env and (not args.api_base or not args.api_key_env.isidentifier()):
        p.error("--api-key-env 只接受环境变量名，并需指定 --api-base")
    if args.api_base is not None:
        try:
            url = endpoint(args.api_base)
        except ValueError as exc:
            p.error(str(exc))
        remote = url.hostname not in ("localhost", "127.0.0.1", "::1")
        if remote and not (args.replay or args.device_only or args.validate_only):
            if args.media:
                p.error("远端实验仅使用公开节目元数据，请去掉 --media")
            args.sample_catalog = True
    if args.verify_device and not args.replay:
        p.error("--verify-device 需要提供 --replay 目录")
    if args.cases:
        if args.massive or args.part or args.only:
            p.error("--cases 不与开发集分区或选题参数混用")
        args.part = ("held_out",)
    if (args.validate_only or args.cases) and not args.media:
        args.sample_catalog = True
    if not args.part:
        args.part = PARTS + (("massive",) if args.massive else ())
    if args.massive and "massive" not in args.part:
        p.error("--massive 需要在 --part 中保留 massive 分区")
    if args.resume and not args.out_dir:
        p.error("断点继续需要 --out-dir 指定原采集目录")
    if not args.replay and not args.out_dir and not args.validate_only:
        args.out_dir = HOME / "household" / time.strftime("%Y%m%d_%H%M%S")
    try:
        return run(args)
    except (ValueError, OSError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
