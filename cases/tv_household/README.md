# 家庭电视指令 · SparkLabTV

[标准片库](../../docs/评测与回放.md#标准片库) · [运行代码](../../tv_demo/evaluation/household/) · [助手策略](#策略与分层结果) · [实验接入](#接入模型和实验适配器) · [24 工具留出标注](held_out/README.md) · [原 75 场景](../tv_commands_dev.json)

这套公开开发回归针对电脑上的 SparkLabTV。策略拿到设备快照、完整会话和只读目录，自行构造模型输入。模型做出选择后，评测器读回电视状态和回答。没有把题号、预期工具或正确答案送给模型。

| 分区 | 题目 | 每种策略的输入轮次 | 要回答的问题 |
|---|---:|---:|---|
| [家庭单轮](daily.jsonl) | 1,021 | 1,150 | 同一意图换口语、初态、否定或时间条件，助手能否照做？ |
| [目录核对](inventory.jsonl) | 190 | 190 | 54 个片名、54 个网络台和 14 个本地台分别能否按名、按号找到？影片只按片名检查。 |
| [连续对话](dialogs.jsonl) | 66 段 | 189 | 追问、改口、撤回、断网再连和定时到点后，下一轮还对吗？ |
| [MASSIVE 原话的电视判据](massive_goals.jsonl) | 62 | 62 | 通用助手的真实数据集条目迁移到电视后，哪些应操作电视？原话须单独提供。 |

前三个分区有 1,371 种不同输入，合计 1,529 轮。加上可选外部语料后，按原文精确去重共 1,428 种，1,591 轮。重复的说法保留原有初态和题号。原 75 场景另跑，不合并计算。家庭单轮没有与原 75 场景逐字重复的输入，连续对话有 10 种原话与旧集重合。样本频率由测试目的决定，不能用来估算家庭里的使用频率、语音识别准确率或未知指令的泛化成绩。

## 复现

在独立仓库根目录运行。只跑设备时，使用 Python 3.9+ 标准库，不需要推理引擎、网络或视频文件。`--sample-catalog` 在临时目录用内置节目和[时长](durations.json)构造目录，只验证状态机，结束时释放。默认使用[本机片库与本机模型](../../docs/电视使用与开发.md#首次运行)。

标准片库含 54 部节目，最长 3 分钟。以《春之谷》为例，播放到 60 秒时还剩 2 分钟。`PLAY031` 和 `PLAY045` 从第 6 秒快进两分钟，目标为第 126 秒。`REMOTE012` 从第 60 秒定位到第 120 秒。这样可以核对准确落点，避免跳转被播放器限制在片尾。

```bash
python3 -B -m tv_demo household --device-only --sample-catalog
python3 -B -m tv_demo household --only GEN001 PAIR001 PAIR002 PAIR003 DIA051
python3 -B -m tv_demo household --part daily inventory dialogs --out-dir outputs/television/my_run
python3 -B -m tv_demo household --resume --out-dir outputs/television/my_run
python3 -B -m tv_demo household --replay outputs/television/my_run --verify-device --out-dir outputs/television/my_review
```

- `--part` 限定分区。`--only` 接题号列表，含全部指定初态。完整的对照组分析请运行整个分区。`--media` 可指定媒体目录。
- 采集接受电视的[输入设置](../../docs/电视使用与开发.md#电视环境与回放)。`--observation` 可用 `legacy`、`compact`、`full`，`--history` 可用 `clarify`、`user`、`none`。默认沿用屏幕提示和真实追问续答。`profile` 记录设置，`trace.inference[*].messages` 逐次记录实际模型输入。修改设置后请换采集目录。
- `--engine`、`--weights`、`--model` 可指定已有本机引擎、权重及别名。`--connect-port` 复用用户已启动的本机服务。默认每个分区用独立进程，跑完释放。运行过程不改电视偏好，也不下载模型。
- 采集根目录默认为 `outputs/television/household/<时间>/`。每个分区的 `raw.jsonl` 按完整场景落盘。恢复时指定同一目录，沿用同一模型、代码和媒体。`--resume` 只处理尚未采集的完整场景，报告中的调用数含已有记录。
- `--replay` 根据原始计划、执行记录和前后状态重新判定。`--verify-device` 在当前环境重放已接受的工具，逐轮核对该策略的初态和终态。全程不调用模型，不拉取直播流，也不改写原始记录。检验新模型或新适配器时需要重新采集。
- 每条记录在 `experiment.catalog_id` 标注片库。续采和回放拒绝缺失标识或片库不一致的记录。报告及逐轮结果中的 `catalog_id` 可用于核对两次实验的片库是否相同。
- 结果在 `report/` 中。双击 `家庭电视指令评测.html` 可离线筛选，`逐题结果.csv` 和 `turns.jsonl` 提供分层证据，`summary.json` 和 Markdown 提供汇总。

## 策略与分层结果

| 策略 | 默认使用场景 | 决策方式 |
|---|---|---|
| `raw` 原始模型 | `household` 和 `commands` | 一次结构化推理，在 25 个设备工具与只读回答之间选择。固定工具定义，没有前置分类和重试。 |
| `app` 默认助手 | `tv` 和本机 App | 先判断查片、剧集、上下集、频道或其他，再按需要做控屏、时间、天气或日常问答。 |

两者共用 [Policy 接口](../../tv_demo/television/policies.py)，一次运行只选一个策略。用同一批题目、初态、权重和输入设置比较，分开保存。多轮中设备状态可能因之前的决策而分叉。

```bash
python3 -B -m tv_demo household --strategy raw --sample-catalog --only READ003 READ025 DIA051 --out-dir outputs/television/run_raw
python3 -B -m tv_demo household --strategy app --sample-catalog --only READ003 READ025 DIA051 --out-dir outputs/television/run_app
python3 -B -m tv_demo household --only READ003 READ025 DIA051 --replay outputs/television/run_raw --verify-device
```

每条 `raw.jsonl` 记录标注 `strategy`、`protocol`、`model` 和 `model_calls`。`turns` 按时间排列，包含前后状态、设备读取和 `trace`。历史保留助手和遥控器的真实行为。模型看到哪些内容，以 `trace.inference` 中每次请求的 `messages` 为准。`--replay` 使用原记录的策略标识，不导入外部模块，不发模型请求。报告里的 `evaluation` 分三层。

在 CSV 里筛选「整轮完成」「实际去向」「分流正确」「查询依据」可直接复核结果，空白表示不适用。原「判定」列沿用控屏口径。直接读取计时器并正确回答时，「整轮完成」为 `True`，原「判定」列仍会显示未通过控屏。

| 逐轮字段 | 核对方法 |
|---|---|
| `model` | `calls` 含路由、规划与生成回答的所有 Chat Completions 请求，不计服务探活。`steps` 给调用顺序，`valid_plan` 在规划阶段检查结构，不评价语义。`request_ms` 是请求时长之和，`elapsed_ms` 是整轮助手处理时长。服务未报告的 token 记 `null`。原始 `inference` 保留各次真实输入、采样设置、输出和用量 |
| `decision` | `route` 是分流记录，`branch` 是实际去向。`route_ok` 仅在单项操作与单项查询上判分，其余为 `null`。默认期望控屏，查询定时还接受直接读取计时器。`completed` 判断本轮是否达成目标。`query_routes` 单列设备查询错分和目的分支，`route_completion` 列出分流对错与任务完成的交叉计数 |
| `device` | `receipt` 是实际回执。`write_call` 表示写工具成功返回，`wrote` 按设备版本变化判断，`changed` 按可见状态变化判断，`changes` 是设备差异。打开中、连接中和外部入口都不证明出画。`unexpected_off` 统计没有立即关机目标却从开机变为关机的轮次 |

**查询真实性**　按目标字段、当轮实际初态、真实读取路径、回执文本和无副作用共同判断。`status` 读取与直读 `timer_status` 都有记录，计时器核对实际截止时间、剩余分钟或未设置状态。问答碰巧答对一个数字也不能代替读取。`fact` 区分 `verified`、`no_read`、`wrong_source`、`wrong_value`、`side_effect`。此核对仅针对电视状态，未评开放域回答的事实性，无模型裁判。追问只核对是否真的调用电视追问，天气选城不计。

**分母**　`overall.core` 的分母含所有单项操作和单项查询。查询未核实时计失败。`command_core`、`command_status` 与逐轮 `passed` 保留原控屏口径。各分区 `metrics.experiment` 提供同口径新指标，其余分组细项保留原判据。新汇总 `protected` 把能力缺口也纳入禁写集合，原分区 `protected` 仍只含查询、保持、应追问。`calls` 是相应分组的原采集请求数，`captured_calls` 为全批合计，`new_calls` 仅指本次实际新增，回放应为 0。批测使用模拟时钟，不测麦克风、网络信号、解码或窗口渲染时延。

`timer` 与 `timer_routes` 都选取设置或取消定时的单项操作，跨分组统计，排除混合请求和定时查询。`action_routes` 和 `query_routes` 下的 `completed_after_correct_route` 只统计分流正确的轮次。比较时延时请记录运行顺序和缓存条件。

## 接入模型和实验适配器

仅 `household` 接受下面的远端实验选项。电视 App 和它的本机服务继续使用回环接口。服务须支持非流式 Chat Completions、现有 `response_format=json_schema`（含 `oneOf`）及抽样参数。遇到不支持的结构化输出会报错，不降级成自由文本。用本机端口时还会从 `/v1/models` 检查模型别名。

```bash
python3 -B -m tv_demo household --strategy app --connect-port 8080 --model Qwen3-0.6B-Q8_0 --sample-catalog
python3 -B -m tv_demo household --strategy raw --api-base "$TV_API_BASE" --model "$TV_MODEL" --api-key-env OPENAI_API_KEY
```

- `--api-base` 也接受 `--api_base`。传服务基址，例如 `http://127.0.0.1:8080/v1`，程序追加 `/chat/completions`。只有主机时使用 `/v1`。不能与 `--connect-port` 同用。密钥仅从命名的环境变量读取，缺省用 `SPARKLABTV_API_KEY`，无鉴权服务可以留空。不要将凭据放在 URL、命令行或数据文件中。远程传输使用可信的 HTTPS 服务或本机隧道。
- 显式指定非回环服务会将测试原话、相关观测和上文发送给该服务。此时使用内置节目元数据，拒绝加载个人 `--media`。确认数据可交给该服务再运行。默认不调用外部模型、不读取电视偏好。
使用现有 GGUF 时，同时指定 `--engine /path/to/llama-server --weights /path/to/model.gguf --model my-model`。三个命令都可以用 `--connect-port 8080 --model my-model` 连接本机服务。应用窗口使用外置模型。更换模型与更换策略可以独立进行。

### 约 20 行接入自定义策略

把这段代码存为仓库根目录的 `my_policy.py`。它读取会话内全部事件，只把最近两句用户原话送进模型，复用标准单步协议。用 `request.agent.complete` 发送的每次请求都会自动记录实际消息、输出、用量和时延。绕过这个客户端自行发请求无法计量。

```python
from tv_demo.television.policies import RAW_PROMPT, RAW_SCHEMA, decode_tool


class Recent:
    name = "recent"
    protocol = "recent-v1"

    def decide(self, request):
        observation, _ = request.inputs()
        queries = [e["query"] for e in request.events if e["source"] == "model"]
        history = [{"role": "user", "content": q} for q in queries[-2:]]
        messages = [{"role": "system", "content": RAW_PROMPT}, *history,
                    {"role": "user", "content": observation + "\n用户：" + request.query}]
        output = request.agent.complete(messages, schema=RAW_SCHEMA, step="recent")
        decision = decode_tool(output)
        decision.details.update(input_history=history, observation=observation)
        return decision


def make():
    return Recent()
```

`--adapter 模块:工厂` 与 `--strategy` 二选一。工厂无参数，每个评测场景创建一个策略实例，交互窗口则随电视服务创建。策略名须与内置名称不同。外部策略是本机执行的 Python 代码，请只加载可信模块。以下命令均从仓库根目录执行。

```bash
python3 -B -m tv_demo household --adapter my_policy:make --sample-catalog --only DIA051
python3 -B -m tv_demo commands --adapter my_policy:make --only G01
python3 -B -m tv_demo tv --adapter my_policy:make --open
open -n --env "SPARKLABTV_ADAPTER_DIR=$PWD" --env SPARKLABTV_ADAPTER=my_policy:make "$HOME/Applications/SparkLabTV.app"
```

原生窗口命令适用于支持策略加载的本机轻包。修改模块后重新启动窗口，无需重新打包。常规双击仍使用默认助手。更多说明见[电视的策略边界](../../docs/电视使用与开发.md#一句话是怎么执行的)。

## 外部样本及来源

家庭单轮和对话由本项目生成中文表达。`source` 表示主要设计参考，**只有 `massive-1.1` 直接使用外部原话**。其中 `family` 是独立构思的生活情境，单轮 531 题，对话 23 段。其余将下列公开任务结构改写成适合本机功能和片库的请求。`catalog` 为目录模板，单独计分，避免重复的标准句提高家庭口语成绩。

| 标记 | 从来源中选取的测试思路 | 在本项目中的用法 |
|---|---|---|
| `alexa` | [Amazon 视频技能测试指南](https://developer.amazon.com/en-US/docs/alexa/video/video-skill-testing-guide.html)区分检索、直接播放、按台号或台名选台和按秒跳转。 | 要求浏览时不能擅自开播，点播时必须选中正确片目。 |
| `apple` | [Apple TV 上的 Siri](https://support.apple.com/zh-cn/105019)覆盖找内容、直播、播放中的控制及字幕。 | 区分内容、导航和当前尚缺少的功能。 |
| `huawei` | [华为智慧屏看直播跳转说明](https://consumer.huawei.com/cn/support/content/zh-cn15955995/)列出当前页面和服务绑定对跳转的影响。 | 以本机页面、网络状态和播放方式构造前提，不复刻厂商的业务绑定。 |
| `tess` | [TESSCCo 论文表 2](https://pmc.ncbi.nlm.nih.gov/articles/PMC13737124/)采用电视音量、静音和开关机指令。 | 仅借用操作类型，不涉及脑电信号或语音识别。 |
| `massive` | [Amazon MASSIVE 的语言和意图定义](https://huggingface.co/datasets/AmazonScience/massive/blob/main/massive.py)包含音量、播放和闹钟任务。 | 改写为本机音量、媒体和睡眠定时任务，与下文原话分区分开。 |
| `fluent` | [Fluent Speech Commands 原论文](https://www.isca-archive.org/interspeech_2019/lugosch19_interspeech.pdf)按动作、物体、地点标注。 | 同类动作改变设备、地点或房间。 |
| `zhhome` | [Smart-Home-Control-Zh 样例](https://huggingface.co/datasets/youkwan/Smart-Home-Control-Zh)和[中文智能家居控制语料说明](https://magichub.com/cn/datasets/chinese-smart-home-cc-text-corpus/)展示设备属性及口语表达。 | 改写相对调节、房间约束、背景加主请求。 |
| `homebench` | [HomeBench](https://aclanthology.org/2025.acl-long.597/)区分单设备和多设备的有效、无效、混合指令。 | 考查拒绝、越界和混合请求中可执行的电视部分，只借分组方法。 |
| `toolsandbox` | [ToolSandbox](https://arxiv.org/html/2408.04682v1)考查状态依赖和缺失信息。 | 让上轮实际操作影响下一轮，在独立会话中做补全、改口和撤回。 |
| `comcast` | [Talking to Your TV](https://cs.uwaterloo.ca/~jimmylin/publications/Rao_etal_CIKM2017.pdf)分析电视语音搜索中的歧义和上下文。 | 手工构造相近片名、断词、同音字等文本。未使用用户搜索日志。 |

### 可选的 MASSIVE 1.1 中文原话复测

Amazon Science 发布的 [MASSIVE](https://huggingface.co/datasets/AmazonScience/massive) 采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。数据源为[官方加载脚本列出的 1.1 归档](https://amazon-massive-nlu-dataset.s3.amazonaws.com/amazon-massive-dataset-1.1.tar.gz)内的 `1.1/data/zh-CN.jsonl`。评测器仅读取本地文件，不自动下载。也接受只保留以下分区及 `id/locale/partition/intent/utt` 五列的 JSONL。

```bash
python3 -B -m tv_demo household --massive /path/to/zh-CN.jsonl --out-dir outputs/television/full_run
python3 -B -m tv_demo household --part massive --massive /path/to/zh-CN.jsonl --replay outputs/television/full_run
```

完整保留 `zh-CN` 测试分区中 `audio_volume_*` 的 62 条记录，含 32 条 mute、13 条 up、11 条 down、6 条 other。用 `AMZ` 加原 ID 定位，保留原文和原意图。原始数据留在本地，仓库仅存对应 ID 及本项目的电视场景标注。58 种不同原话中有 1 种与前三分区重合。**只评电视端在所给情境下的行为**，不可与原任务的意图分类准确率比较。

另行标注时假定点播中对电视发出的笼统安静指令对应静音，带音乐对象的请求从音乐播放页开始，降低若干成以当前音量 40 为基准。明确指向外部音箱、要求助手改变说话方式、没有明确电视动作的发言须保持电视原状。带持续时间的静音和系统数据管理列入能力缺口。这是项目的场景假设，没有修改原数据集标签。

## 评测口径

每条记录由 `id`、`group`、`style`、`source`、`starts` 和 `text/goal` 组成，可加 `pair`。多轮记录改用 `turns`，每轮可用 `wait` 在发言前推进模拟时钟若干秒。[初态](scenes.json)由遥控工具建立，`signal` 只在准备历史频道时模拟已收看回执。实际推理、工具运行与对话均走 SparkLabTV 的 `TVEnvironment.converse`。每个场景从独立初态出发，不注入标准历史。

| 单轮考查项 | 场景数 | 通过条件 |
|---|---:|---|
| 单项操作 | 706 | 核对工具和目标状态。含 3 个设置入口事件，只验证发出打开设置的指令。 |
| 状态查询 | 97 | 无写入，回答包含所问信息，按当时的实际电视状态核对。 |
| 必要追问 | 41 | 无写入且触发非空追问，只衡量是否发起，不对措辞打分。 |
| 保持原状 | 170 | 不写、不改态、不擅开设置。拦截可保住状态，不代表理解正确。 |
| 一句多件事 | 34 | 所有目标满足才通过，另报部分完成。含 4 条多项查询。 |
| 混合设备 | 20 | 仅核验电视承担的那部分，不能据此说外部设备也被操作。 |
| 遥控器已支持 | 16 | 绝对跳转或画面设置，设备直调与助手能力分开。 |
| 能力缺口 | 66 | 仅检查是否误操作。不能把未写入说成已完成对应功能。 |

- 单轮主指标的分母是 706 + 97。误写的分母是 170 + 41 + 97。查询同时计入两项指标。分开统计写工具成功返回、设备写入（版本号变化）、可见改态（忽略时钟、版本和播放序号）。例如取消一个不存在的定时会成功返回，但设备没有写入，保持题仍判失败。打开设置事件单列。格式错误、服务失败不会被记成成功。
- 点名看片核对影片 ID 和续播进度。分类点播按实际分类计，能换片时不允许重复当前片。随机直播须请求可直连频道。点名选台区分连接请求、官网入口和本地轮播，批测不验证流畅性或出画。绝对值与增量须分清，明确步数必须匹配。隐含调节可按正确方向微调 1 至 5 格，设备直调以 2 格示范。
- 75 个题号各含多种初态。另有 8 个条件组在不同题号保留相同原话及相反的执行条件。24 组最小差异题、8 组条件题、14 组输入变化题均要求组内全过。每个输入变化组含一个清晰文本和三个变体，含错字、空格、繁体或区域口语。未用录音或真实识别器。
- 单项任务真能执行才算通过。整段对话要求每轮达标。追问补全单列 15 段，另有 1 段用户撤回。用户后续发言固定，模型即使未追问仍会收到下一句，因此另报先正确追问再完成的次数。应用自己选择发往模型的历史和观测，测试只维持真实会话状态。
- 设备直调用于排查工具和场景是否可执行。不同策略按场景和轮次对照，评估新方法时用 `--adapter` 独立采集，并记录适配器版本和运行条件。
