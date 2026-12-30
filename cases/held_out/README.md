# 独立留出集

正式留出集由 B 组独立编写和保管。本目录只跟踪说明、[校验 Schema](schema.json) 与忽略规则，不提供盲测题。留出原话、对话、标签和逐题失败记录禁止用于编写规则、调整提示词、微调或选择默认配置。

## 建集与隔离

1. 按表达来源、句式和会话家族划分数据。同一原句的换数字、换频道、换设备、近义转述及续答放在同一侧。排除公开开发题、功能回归题、网页预设和训练语料的重复或近重复样本。
2. 独立标注用户原意和允许的执行行为，再交叉核对。保留标准指令、口语、长句、隐含意图、上下文和边界六类，兼顾明确可执行与不可写入的配对样本。
3. 评测前冻结数据版本、模型、提示词、门控规则和策略。记录代码版本和结果目录中的 `dataset_sha256`。由 B 组运行并优先共享汇总结果。逐题结果若用于开发，相应数据应退出盲测并独立补充新题。

## 文件契约

使用 UTF-8 JSON。顶层 `schema_version` 为整数 `1`，`split` 必须为 `held_out`。`default_state` 提供 `power`、`channel`、`volume`、`brightness`、`wifi_enabled` 和 `current_app`。`cases` 为非空数组。字段取值与类型以 Schema 为准。

| 用例字段 | 标注约定 |
|---|---|
| `case_id`、`layer`、`query` | 编号唯一，层次为 `standard`、`colloquial`、`long`、`implicit`、`context` 或 `boundary`。原话保留必要的否定和时间限定。 |
| `semantic` | 必填 `operation`、`object`、`direction`、`value`、`time`。按用户原意标注操作和对象。时间填 `now`、`past` 或 `after:<分钟数>m`。 |
| `semantic.direction` | 仅当 `operation="adjust"` 且方向明确唯一时填 `up` 或 `down`。方向冲突或未指明时填 `none`，例如同时抱怨音量和亮度、无法确定唯一调节方向的 `clarify` 题。`set`、`switch`、`power`、`wifi`、`query`、`prohibit`、`keep`、`describe` 一律填 `none`。绝对设值不按初态推算升降。 |
| `semantic.value` | `query` 一律填 JSON `null`，包括“音量调到 15 了吗？”和“现在是待机状态吗？”等是非核对型查询。`adjust` 未提幅度时填 `null`，明确相对步数时填正幅度整数，正负方向另记。`set` 填 0–100 的整数，`switch` 填模拟节目单中的频道名称或别名，`wifi` 填布尔值，`power` 填 `on`、`off` 或 `standby`。 |
| `policy` | `execute` 为明确控制，`query` 为只读状态，`preserve` 为保持现状，`clarify` 为信息不足，`implicit` 为符合条件的本机音量或亮度抱怨。对不支持的定时和其他设备，保留原始语义并标注 `preserve`。 |
| `clarify_any`、`followup` | `clarify` 和 `implicit` 需要非空的追问关键词列表。`clarify` 可指定含 `query` 和 `semantic` 的补答，补齐后须可执行。B 策略会为 `implicit` 自动加入一次确认。 |
| `init_state`、`seed_history` | 可选的初态覆盖和成对的 `user`、`assistant` 历史。不要把评测提示或答案放入历史。 |

顶层可选的 `multi_initial` 分别提供 `volume`、`brightness` 或 `channel` 候选初态。每项至少两个不同值。省略时使用默认复核配置。评测器保留参考初态，并为绝对数值和频道目标额外生成不同初态。

## 校验与运行

`main` 已冻结 **A4 + S2 + 独立门控** 作为三路盲测基线。B 组盲测前直接拉取本基线，两款模型复用同一版本和默认 A 策略。保持提示词、Schema、门控与评分器不变。上表用于留出集人工复核，公开开发集的历史标签原样保留。

将私有文件存为本地 `cases/held_out/eval.json`，或将参数换成独立保管的文件路径。在仓库根目录运行。

```bash
git switch main
git pull --ff-only origin main
python3 -B -c 'from tv_demo.evaluation.semantic_contract import load_cases; print(len(load_cases("cases/held_out/eval.json")["cases"]))'
python3 -B -m tv_demo semantic --backend live --implicit-policy allow_small_step --cases cases/held_out/eval.json
```

最后一行仅供已配置指定模型服务的环境使用。`--backend mock` 仅用于离线流程自检，结果不计入正式盲测。重放时显式传入相同的 `--cases` 和原始 `--replay` 文件。标准库加载器检查本 Schema 所用的约束、唯一编号、会话顺序、语义与策略组合、开发集及原 32 题的原句重合情况。自动校验不能识别所有近义转述，仍需人工分组。结果包含原话和计划，按留出数据同等保管。
