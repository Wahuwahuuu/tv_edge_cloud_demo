"""SparkLabTV 交互电视与指令评测。"""

from pathlib import Path

# 默认数据和运行产物以仓库为基准，调用方显式传入的相对路径仍以工作目录为准。
PROJECT_ROOT = Path(__file__).resolve().parent.parent
