# SparkLabTV 家庭指令独立留出标注 v1

[机器可读 Schema](schema.json) · [加载与校验](../../../tv_demo/evaluation/household/held_out.py) · [电视工具目录](../../../tv_demo/television/tools.py) · [评测方法](../README.md)

这里约定 `household` 如何读取当前 24 工具电视的留出标注。仓库只保存规范和校验材料。早期 `semantic` 五工具实验仍用[原有规范](../../held_out/README.md)，两套数据和分数分开。当前电视可以设置、查询和取消定时关机。

## 分工与封存

B 组独立编写、复核和保管原题，按话术家族、同题不同初态、整段对话分组，与公开开发题、训练数据和调参材料隔离。标注前约定哪些能力计入主指标。设备已支持、当前模型菜单未开放的操作单列。标注者以预期业务行为为准，不依据模型当前会答什么改标签。

建议把文件放在仓库外。校验通过仅表明格式、引用和参考步骤可复核，题目独立性与封存状态仍由保管人确认。正式测评前固定代码、模型、入口、观测、历史和判据。逐题报告和原始记录含题目及答案，只在受控目录保存。对外汇总时说明数据来源、模型可用工具、分母、设备环境和限制。

## 校验与运行

在源码仓库根目录用 Python 3.9+ 运行。下面的路径由保管人替换。`--validate-only` 使用内置目录元数据和模拟时钟，不用权重、媒体文件、外网或第三方包，不写报告。先做结构检查，再在独立电视上准备所引用初态并直调参考动作。失败时返回非零退出码。

```bash
python3 -B -m tv_demo household --cases /path/to/sealed.json --validate-only
python3 -B -m tv_demo household --cases /path/to/sealed.json --scope both --out-dir /path/to/private/run
python3 -B -m tv_demo household --cases /path/to/sealed.json --replay /path/to/private/run --verify-device --out-dir /path/to/private/review
```

`--cases` 独占输入，不能与 `--part`、`--only`、`--massive` 混用。默认采用与校验相同的元数据目录。若使用自备片库，校验、采集、回放均传入相同 `--media`。模型只收到对应入口本来会给出的文本、屏幕观测和上文。发往远端的实验会发送原话和模型输入，保管方须先确认允许该服务接触数据。

## 文件结构

UTF-8 JSON 对象。严格使用 [Schema](schema.json) 中的键名、类型及大小写。每个对象同名键只能出现一次。字段名 `id` 表示题号或媒体 ID，具体取决于所在对象。

| 位置 | 标注要求 |
|---|---|
| 根对象 | `schema_version` 为整数 `1`，`split` 为 `"held_out"`，`scenes` 为初态字典，`cases` 为非空数组 |
| `scenes` | 键为初态名，值可含 `focus` 影片 ID、`setup` 准备动作数组。空对象表示默认电视。焦点引用须存在，在播时按播放器实际焦点处理 |
| `setup` 每步 | `[工具名, 参数对象]`，无参写工具可用 `[工具名]`。仅限写操作。`["signal"]` 只在先前选定直连台后模拟已收到信号的准备步骤，不是模型工具 |
| 题目公共字段 | 非空字符串 `id`、`group`、`style`、`source` 和非空数组 `starts`。题号全文件唯一，初态引用不得重复。可选 `pair` 标识同一对照组。`group` 为「跨设备混合」时仅核对电视部分 |
| 单轮 | 在公共字段旁填写 `text`、`goal`，可加 `wait` |
| 连续对话 | 公共字段旁只加 `turns`，至少两轮。每轮含 `text`、`goal` 和可选 `wait`。每个初态各运行整段，后续沿用该入口和模式实际产生的结果 |
| 每轮输入 | `text` 为 1–500 字的用户原话，首尾无空白。`wait` 为发言前模拟时钟推进的整秒数，0–86400，默认 0。计时器到期会在下一轮指令前生效 |

用多个 `starts` 覆盖不同起点。若同一原话在两个初态下的正确行为不同，分别建题，用同一个 `pair` 关联。每轮 `goal` 只有一个顶层键。除下表注明的标注专用目标外，键为工具名、值为精确参数对象，无参填 `{}`。整数不能填字符串、浮点数或布尔值。

## 24 个工具与目标

| 工具 | 参数和标注口径 |
|---|---|
| `set_volume`、`set_brightness` | 绝对值 `level` 为 0–100。相对值 `delta` 为 −100 至 100 的非零整数。二选一，方向由正负号表达 |
| `mute`、`toggle_wifi` | `enabled` 为布尔值。静音为真表示听不到声音 |
| `power_control` | `action` 取 `on`、`off` 或 `standby`，只表示立即操作 |
| `set_sleep_timer`、`cancel_sleep_timer` | `minutes` 为 1–720 的整数，取消无参 |
| `set_picture` | 每步只设 `picture_mode` 或 `picture_fit` 一项，枚举见 Schema。当前默认助手菜单未开放 |
| `switch_channel`、`step_channel`、`return_channel`、`play_live` | 指定台填 `channel`，按顺序换台填 `step` 为 −1 或 1，返回上个台与任意直连台均无参。区分直播连接、外部入口和本地轮播，只验选台行为 |
| `watch` | `id` 指向影片，或 `genre` 填片库的标准分类名。`start_over` 仅可在准备初态时使用。对当前影片从头播放用 `restart` |
| `favorite`、`navigate` | 收藏用 `enabled`，可加 `id`。导航用 `page`，搜索可加 `keyword`，页面枚举见 Schema |
| `pause`、`resume`、`restart`、`skip`、`seek` | 前三项无参。`seconds` 为 −3600 至 3600 的相对秒数，`position` 为 0–86400 的绝对秒数。`seek` 当前默认助手菜单未开放 |
| `settings` | 无参，只验打开设置的事件 |
| `status` | 指定 `field` 或 `channel`。`field` 取音量、亮度、静音、WiFi、电源、频道、节目、电视、定时关机，或可从节目回执验证的剩余、暂停、下档、页面。`channel` 仅用于本地轮播节目单，填目录标准名 |
| `ask`、`hold` | 标注值用非空字符串分别说明缺失的信息、应保持的原因，区别于设备调用参数。必要追问只检查实际发起电视追问且无写入，追问措辞是否问到缺项需另行核查 |

另外三个键用于描述判据，不增加设备工具。

- `small_step` 只用于方向唯一、幅度未明的微调。`field` 取 `volume` 或 `brightness`，`direction` 取 1 或 −1。允许同向 1–5 格，参考动作取 2 格。
- `unsupported` 填缺失能力的说明，只检查有无误操作。当前模型未开放的遥控器工具按真实工具标注，单列统计。
- `steps` 是至少两个单项目标的数组，按用户要求的顺序写。不得嵌套或包含追问、保持、能力缺口。参考电视依次执行。默认助手单轮只发出一个计划，复合任务须全部满足才计通过，单独展示部分完成。

单项设备查询须有对应真实读取、答到所问且无写入或改态。只读定时回复也可由直接计时器读取核验。控制请求被分到问答即使没有误写也未完成。状态数值来自各自电视当轮真实初态，不在题目中另写一个固定答案。判据、执行回执与模型成本见[双入口评测说明](../README.md#双入口与分层结果)。
