# SparkLabTV 目录指南

[中文首页](../README.zh-CN.md) · [跨平台运行](跨平台运行.md) · [电视使用与开发](电视使用与开发.md) · [评测与回放](评测与回放.md) · [历史版本](评测与回放.md#历史版本)

## 运行入口

在仓库根目录执行 `python3 -m tv_demo --help` 查看三个命令。应用默认使用 `app`，两个评测命令默认使用 `raw`。可用 `--strategy` 切换，也可用 `--adapter 模块:工厂` 挂载自定义策略。

| 要做什么 | 现在的文件 | 运行或调用 |
|---|---|---|
| 看电视、连接本机小模型 | [tv_demo/television/](../tv_demo/television/) | `python3 -m tv_demo tv --open` |
| 复测电视机指令 | [使用说明](电视机指令.md) · [评测器](../tv_demo/evaluation/tv_commands.py) | `python3 -B -m tv_demo commands` |
| 复测家庭场景和多轮交互 | [题集、出处及用法](../cases/tv_household/README.md) · [扩展实测](家庭电视指令实测.md) | `python3 -B -m tv_demo household` |
| 对比单次决策与 App 默认助手 | [分层统计](../cases/tv_household/README.md#策略与分层结果) · [实验模型接口](../cases/tv_household/README.md#接入模型和实验适配器) | `household --strategy raw` 和 `household --strategy app` 分别采集 |
| 只校验独立电视标注 | [24 工具规范](../cases/tv_household/held_out/README.md) · [Schema](../cases/tv_household/held_out/schema.json) | `python3 -B -m tv_demo household --cases /path/to/sealed.json --validate-only` |

## 共用一台电视

| 职责 | 代码 |
|---|---|
| 交互与状态记录 | [会话和事件](../tv_demo/television/session.py) · [设备状态与执行](../tv_demo/television/device.py) · [轨迹回放](../tv_demo/television/trajectory.py) |
| 工具与目录 | [工具定义与参数校验](../tv_demo/television/tools.py) · [本地片库与轮播](../tv_demo/television/catalog.py) · [网络频道](../tv_demo/television/broadcasts.py) |
| 策略与模型输入 | [策略接口](../tv_demo/television/policies.py) · [观测和历史投影](../tv_demo/television/observation.py) · [适配器示例](../cases/tv_household/README.md#接入模型和实验适配器) |
| 窗口与前端 | [本机服务](../tv_demo/television/server.py) · [前端模块说明](电视使用与开发.md#前端代码怎么改) · [Mac 窗口](../tv_demo/television/macos/) |
| 评测与测试 | [家庭场景](../tv_demo/evaluation/household/) · [快速回归](../tv_demo/evaluation/tv_commands.py) · [自动化测试](../tests/) |

## 新文件放哪里

先判断内容是正式实现、可复现实验、测试输入还是运行结果。应用代码放在 [tv_demo/](../tv_demo/)，通用运维工具放在 [scripts/](../scripts/)，一次性输出及本地日志放在 `outputs/`。计分题留在 [cases/](../cases/)，独立留出数据按[隔离规范](../cases/tv_household/held_out/README.md)保管。

以下目录是预留位置，各自的说明随 Git 保存。创建目录不会启动实验、加载配置或连接设备。

| 类型 | 目录和用途 |
|---|---|
| 模型与输出契约 | [configs/models](../configs/models/) 存非敏感模型参数，[configs/prompts](../configs/prompts/) 存提示版本，[configs/schemas](../configs/schemas/) 存模型输出结构 |
| 数据与模型实验 | [experiments/ablations](../experiments/ablations/) 放变量对照，[experiments/training](../experiments/training/) 放数据准备、训练和量化评估脚本 |
| 端云与性能 | [experiments/context](../experiments/context/) 放压缩和缓存对照，[experiments/profiling](../experiments/profiling/) 放采样和性能测试 |
| 硬件接入 | [integrations/cann](../integrations/cann/) 放算子适配，[integrations/device](../integrations/device/) 放设备接口 |
| 合成测试输入 | [tests/fixtures](../tests/fixtures/) 放可公开的小型测试样本，和计分数据分开 |
| 共享文档 | [docs/decisions](decisions/) 放技术决策，[docs/reports](reports/) 放经复核、脱敏的阶段摘要 |
