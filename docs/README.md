# 目录与旧命令指南

Windows、Linux、macOS 的启动入口、模型目录与迁移包见[跨平台运行指南](跨平台运行.md)。

[中文首页](../README.zh-CN.md) · [评测与回放](评测与回放.md) · [进度看板](../进度看板.md) · [项目计划书](../项目计划书.md) · [兼容旧命令](#兼容旧命令)

在仓库根目录用 `python3 -m tv_demo --help` 查看命令。用 `python3 -B -m tv_demo tv --open` 打开[交互电视](电视使用与开发.md)。交互电视和家庭指令评测共用电视环境。旧版语义评测的写前门控见[写入策略](评测与回放.md#写入策略)。

## 项目目录

| 目录 | 放什么 |
|---|---|
| [tv_demo/](../tv_demo/) | [交互电视](../tv_demo/television/)、[旧版演示](../tv_demo/apps/)、[运行与门控](../tv_demo/runtime/)、[模拟电视与工具](../tv_demo/simulator/)、[上下文](../tv_demo/context/)、[评测与报告](../tv_demo/evaluation/) |
| [cases/](../cases/) 与 [tests/](../tests/) | 前者是计分用例及留出规范，后者是自动化测试和合成样本 |
| [integrations/](../integrations/) | openJiuwen Rust 示例，预留 CANN 和实板接口 |
| [configs/](../configs/) 与 [experiments/](../experiments/) | 发布配置、模型配置与实验目录 |
| [scripts/](../scripts/) 与 [docs/](README.md) | 维护脚本、目录指南、技术决策和可共享的报告 |
| `outputs/` | 本地运行结果、原始计划和历史实测包，Git 忽略 |

## 原有文件去哪了

13 个 Python 文件保留了原文件名。下表按使用场景列出新位置和入口，命令都在仓库根目录执行。

| 要做什么 | 现在的文件 | 运行或调用 |
|---|---|---|
| 看电视、连接本机小模型 | [tv_demo/television/](../tv_demo/television/) | `python3 -m tv_demo tv --open` |
| 复测电视机指令 | [使用说明](电视机指令.md) · [评测器](../tv_demo/evaluation/tv_commands.py) | `python3 -B -m tv_demo commands` |
| 复测家庭场景和多轮交互 | [题集、出处及用法](../cases/tv_household/README.md) · [扩展实测](家庭电视指令实测.md) | `python3 -B -m tv_demo household` |
| 对比单次决策与 App 默认助手 | [分层统计](../cases/tv_household/README.md#策略与分层结果) · [实验模型接口](../cases/tv_household/README.md#接入模型和实验适配器) | `household --strategy raw` 和 `household --strategy app` 分别采集 |
| 只校验独立电视标注 | [24 工具规范](../cases/tv_household/held_out/README.md) · [Schema](../cases/tv_household/held_out/schema.json) | `python3 -B -m tv_demo household --cases /path/to/sealed.json --validate-only` |
| 打开原有评测台、查看 API | [tv_demo/apps/web_app.py](../tv_demo/apps/web_app.py) | `python3 -m tv_demo web --backend mock --port 8766` |
| 体验命令行对话 | [tv_demo/apps/demo.py](../tv_demo/apps/demo.py) | `python3 -m tv_demo demo --interactive` |
| 检查模型规划、路由与门控 | [tv_demo/runtime/agent_runtime.py](../tv_demo/runtime/agent_runtime.py) | `python3 -m tv_demo smoke --backend mock` |
| 检查否定、时间、对象与方向 | [tv_demo/runtime/tv_policy.py](../tv_demo/runtime/tv_policy.py) | 由运行时调用，随策略单测验证 |
| 查看模拟电视与离线节目单 | [tv_demo/simulator/tv_state.py](../tv_demo/simulator/tv_state.py) | `python3 -m tv_demo.simulator.tv_state` |
| 查工具契约与操作审计 | [tv_demo/simulator/tools.py](../tv_demo/simulator/tools.py) | `python3 -m tv_demo.simulator.tools` |
| 更换上下文压缩算法 | [tv_demo/context/context_adapter.py](../tv_demo/context/context_adapter.py) | `python3 -m tv_demo.context.context_adapter` |
| 跑语义三路对照和同计划回放 | [tv_demo/evaluation/semantic_eval.py](../tv_demo/evaluation/semantic_eval.py) | `python3 -m tv_demo semantic --backend mock` |
| 查数据加载、样本展开与判分 | [tv_demo/evaluation/semantic_contract.py](../tv_demo/evaluation/semantic_contract.py) | 由评测、回放和报告入口调用 |
| 跑原有 32 题四组实验 | [tv_demo/evaluation/eval_runner.py](../tv_demo/evaluation/eval_runner.py) | `python3 -m tv_demo eval --backend mock` |
| 从轨迹重新出表 | [tv_demo/evaluation/make_report.py](../tv_demo/evaluation/make_report.py) | `python3 -m tv_demo report --input <results.jsonl 路径>` |
| 验证指代、改口与 Rust 静态契约 | [tests/context_check.py](../tests/context_check.py) | `python3 -m tests.context_check` |
| 验证分句门控、判分、回放与 Web | [tests/test_semantic.py](../tests/test_semantic.py) | `python3 -B -m unittest -v tests.test_semantic` |

运行所有单测用 `python3 -B -m unittest discover -v`，其中[目录与入口测试](../tests/test_layout.py)负责检查参数转发、回放路径和兼容目录。Rust 示例从 `rust_openjiuwen_demo/` 迁到 [integrations/openjiuwen/](../integrations/openjiuwen/tv_edge_agent.rs)。当前仅有静态契约核验，未在实板运行。

## 新文件放哪里

先判断内容是正式实现、可复现实验、测试输入还是运行结果。应用代码放在 [tv_demo/](../tv_demo/)，通用运维工具放在 [scripts/](../scripts/)，一次性输出及本地日志放在 `outputs/`。计分题留在 [cases/](../cases/)，独立留出数据按[隔离规范](../cases/held_out/README.md)保管。

以下目录是预留位置，各自的说明随 Git 保存。创建目录不会启动实验、加载配置或连接设备。

| 类型 | 目录和用途 |
|---|---|
| 模型与输出契约 | [configs/models](../configs/models/) 存非敏感模型参数，[configs/prompts](../configs/prompts/) 存提示版本，[configs/schemas](../configs/schemas/) 存模型输出结构 |
| 数据与模型实验 | [experiments/ablations](../experiments/ablations/) 放变量对照，[experiments/training](../experiments/training/) 放数据准备、训练和量化评估脚本 |
| 端云与性能 | [experiments/context](../experiments/context/) 放压缩和缓存对照，[experiments/profiling](../experiments/profiling/) 放采样和性能测试 |
| 硬件接入 | [integrations/cann](../integrations/cann/) 放算子适配，[integrations/device](../integrations/device/) 放设备接口 |
| 合成测试输入 | [tests/fixtures](../tests/fixtures/) 放可公开的小型测试样本，和计分数据分开 |
| 共享文档 | [docs/decisions](decisions/) 放技术决策，[docs/reports](reports/) 放经复核、脱敏的阶段摘要 |

## 兼容旧命令

旧版 `python3 web_app.py` 等命令依赖当前目录中的同名文件。根目录已改用包入口。保留旧脚本的操作手册或外部程序可以使用[兼容目录生成脚本](../scripts/prepare_legacy.py)。以下命令在子 Shell 中执行，结束时回到原目录。

```bash
python3 -B scripts/prepare_legacy.py
(
  cd outputs/legacy_cli
  python3 -B -m unittest -v test_semantic
  python3 -B context_check.py
  python3 -B demo.py
)
```

兼容目录内的入口只转发到当前源码，导入 `agent_runtime` 等旧名也使用同一个模块对象。默认用例和结果仍从项目根目录定位，显式传入的相对路径相对于执行命令的目录。需要指定仓库用例时，可传 `--cases ../../cases/tv_dev_semantic_boundary.json`。

若本机已有旧诊断脚本，准备命令还会复制下面三个脚本到兼容目录的对应位置。普通克隆没有这些本地产物。已有同名文件且内容不一致时，准备命令会中止并提示核对。

```bash
(
  cd outputs/legacy_cli
  python3 -B outputs/feedback_20261230/paired_review.py --check
  python3 -B outputs/discussion_20261230/probe.py
  python3 -B outputs/review_03bdb47/replay.py
  uv run --offline --with fastapi python -B outputs/review_03bdb47/replay.py
)
```

复查 3090 历史数据使用[实测版本快照](../项目计划书.md#按版本复核)。新入口可用 `--replay` 读旧计划，把结果写到新目录，保留原始文件。
