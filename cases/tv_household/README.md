# 家庭电视指令 · SparkLabTV

[实测结果](../../docs/家庭电视指令实测.md) · [运行代码](../../tv_demo/evaluation/household/) · [原 75 场景](../tv_commands_dev.json)

这套公开开发回归针对电脑上的 SparkLabTV。测试时只给助手用户原话、应用本来就会提供的屏幕信息和对话历史。模型做出选择后，评测器读回电视状态和回答。没有把题号、预期工具或正确答案送给模型。

| 分区 | 题目 | 实际输入轮次 / 模式 | 要回答的问题 |
|---|---:|---:|---|
| [家庭单轮](daily.jsonl) | 1,021 | 1,150 | 同一意图换口语、初态、否定或时间条件，助手能否照做？ |
| [目录核对](inventory.jsonl) | 190 | 190 | 54 个片名、54 个网络台和 14 个本地台分别能否按名、按号找到？影片只按片名检查。 |
| [连续对话](dialogs.jsonl) | 66 段 | 189 | 追问、改口、撤回、断网再连和定时到点后，下一轮还对吗？ |
| [MASSIVE 原话的电视判据](massive_goals.jsonl) | 62 | 62 | 通用助手的真实数据集条目迁移到电视后，哪些应操作电视？原话须单独提供。 |

前三个分区有 1,371 种不同输入，合计 1,529 轮。加上可选外部语料后，按原文精确去重共 1,428 种，1,591 轮。重复的说法保留原有初态和题号。原 75 场景另跑，不合并计算。家庭单轮没有与原 75 场景逐字重复的输入，连续对话有 10 种原话与旧集重合。样本频率由测试目的决定，不能用来估算家庭里的使用频率、语音识别准确率或未知指令的泛化成绩。

## 复现

在独立仓库根目录运行。只跑设备时，使用 Python 3.9+ 标准库，不需要推理引擎、网络或视频文件。`--sample-catalog` 在临时目录用内置节目和[时长](durations.json)构造目录，只验证状态机，结束时释放。默认使用[本机片库与本机模型](../../docs/电视使用与开发.md#首次运行)。

```bash
python3 -B -m tv_demo household --device-only --sample-catalog
python3 -B -m tv_demo household --only GEN001 PAIR001 PAIR002 PAIR003 DIA051
python3 -B -m tv_demo household --part daily inventory dialogs --out-dir outputs/television/my_run
python3 -B -m tv_demo household --resume --out-dir outputs/television/my_run
python3 -B -m tv_demo household --replay outputs/television/my_run --verify-device --out-dir outputs/television/my_review
```

- `--part` 限定分区。`--only` 接题号列表，含全部指定初态。完整的对照组分析请运行整个分区。`--media` 可指定媒体目录。
- 采集接受电视的[输入设置](../../docs/电视使用与开发.md#电视环境与回放)。`--observation` 可用 `legacy`、`compact`、`full`，`--history` 可用 `clarify`、`user`、`none`。默认沿用屏幕提示和真实追问续答。原始记录中的 `profile`、`observation` 和 `input_history` 可核对当时实际输入。修改设置后请换采集目录。
- `--engine`、`--weights`、`--model` 可指定已有本机引擎、权重及别名。`--connect-port` 复用用户已启动的本机服务。默认每个分区用独立进程，跑完释放。运行过程不改电视偏好，也不下载模型。
- 采集根目录默认为 `outputs/television/household/<时间>/`。每个分区的 `raw.jsonl` 按完整场景落盘。恢复时指定同一目录，沿用同一模型、代码和媒体。`--resume` 只处理尚未采集的完整场景，报告中的调用数含已有记录。
- `--replay` 使用捕获的计划、执行记录和前后状态重新判定。加 `--verify-device` 时，另在当前电视环境中重放已接受的工具，核对两种模式的每一步初态和终态。已拒绝的命令保持未执行。全程不调用模型，不拉取直播流，也不改写原始记录。检验新模型选择或新审核决策时需另行采集。
- 结果默认在 `report/` 中。双击 `家庭电视指令评测.html` 可离线筛选并展开证据，核对输入设置、实际带入的上文和工具回执。`逐题结果.csv` 末尾也保留这三项，旧采集未记录的字段留空。另有 Markdown 汇总、`turns.jsonl` 和 `summary.json`。推理时长只含模型请求，规则模式同一轮可能重试。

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

每条记录由 `id`、`group`、`style`、`source`、`starts` 和 `text/goal` 组成，可加 `pair`。多轮记录改用 `turns`，每轮可用 `wait` 在发言前推进模拟时钟若干秒。[初态](scenes.json)由遥控工具建立，`signal` 只在准备历史频道时模拟已收看回执。实际推理、工具运行与对话均走 SparkLabTV 的 `Session.converse`。两种模式各用独立电视实例，按相同输入运行，不注入标准历史。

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
- 两种模式的提示、工具菜单、重试和审核都有差异。只有 `without_veto` 在独立副本重放被拦截的同一候选，它只用来判断当次审核是否误拒或避免写入，不改变后续会话。两列总成绩的差距不能单独归因于门控。
