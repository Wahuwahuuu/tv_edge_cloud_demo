"""按需在 outputs/legacy_cli/ 中生成旧命令入口，不改动源码和历史实验。"""

from pathlib import Path


# 只兼容迁移前存在的模块，后续新增文件不自动暴露为旧版顶层模块。
MODULES = {
    "tv_demo.apps": ("demo", "web_app"),
    "tv_demo.runtime": ("agent_runtime", "tv_policy"),
    "tv_demo.simulator": ("tv_state", "tools"),
    "tv_demo.context": ("context_adapter",),
    "tv_demo.evaluation": ("eval_runner", "semantic_eval", "semantic_contract", "make_report"),
    "tests": ("context_check", "test_semantic"),
}

REVIEWS = (
    "feedback_20261230/paired_review.py",
    "discussion_20261230/probe.py",
    "review_03bdb47/replay.py",
)

# 导入时复用原模块对象，以保证测试替身、Web 会话和压缩插件共用同一份状态。
ENTRY = '''"""旧版入口，由 scripts/prepare_legacy.py 生成。"""
import importlib
from pathlib import Path
import runpy
import sys

root = str(Path(__file__).resolve().parents[2])
if root not in sys.path:
    sys.path.insert(0, root)
if __name__ == "__main__":
    runpy.run_module("{module}", run_name="__main__", alter_sys=True)
else:
    sys.modules[__name__] = importlib.import_module("{module}")
'''


def prepare(root: Path) -> Path:
    target = root / "outputs" / "legacy_cli"
    files = {
        Path(name + ".py"): ENTRY.format(module=f"{pkg}.{name}").encode("utf-8")
        for pkg, names in MODULES.items()
        for name in names
    }
    # 老脚本根据 __file__ 定位旧仓库根目录，其中一项会再启动 agent_runtime.py。
    # 只复制本机已有的三个校验脚本，不复制数据集、密钥或任何实验结果。
    for review in REVIEWS:
        rel = Path("outputs") / review
        if (root / rel).is_file():
            files[rel] = (root / rel).read_bytes()
    for rel, content in files.items():
        path = target / rel
        if root not in path.resolve().parents or target not in path.resolve().parents:
            raise ValueError(f"兼容文件路径越界 {path}")
        if path.exists() and path.read_bytes() != content:
            raise FileExistsError(f"保留已有文件，请先检查 {path}")
    for rel, content in files.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open("xb") as handle:
                handle.write(content)
    return target


if __name__ == "__main__":
    print(prepare(Path(__file__).resolve().parents[1]))
