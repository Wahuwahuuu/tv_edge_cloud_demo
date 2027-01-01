# <img src="tv_demo/television/web/logo.svg" width="34" alt=""> SparkLabTV

在电脑上用中文指令控制一台模拟电视。按 <kbd>/</kbd> 输入「放个动画片」，让本机 **Qwen3-0.6B** 试着从片库里选片。当前源码只内置纯模型智能体。打开「电视设置 → 开发者模式 → 操作记录」，可以核对模型选了什么、电视执行了什么、播放器是否出画。

**[下载最新版](https://github.com/Wahuwahuuu/tv_edge_cloud_demo/releases/latest)** · [使用指南](docs/电视使用与开发.md) · [从源码运行](#从源码运行) · [指令实测](docs/家庭电视指令实测.md) · [项目目录](#项目目录)

## 快速开始

选一个与电脑匹配的 **[v0.1.0 平台包](https://github.com/Wahuwahuuu/tv_edge_cloud_demo/releases/tag/v0.1.0)**，对照 [SHA-256 校验清单](https://github.com/Wahuwahuuu/tv_edge_cloud_demo/releases/download/v0.1.0/SHA256SUMS.txt) 核对下载。完整解压到可写目录，进入 `SparkLabTV` 启动。每个包都含模型、推理引擎、29 部节目和 14 个本地轮播频道。

| 平台包 | 大小 | 运行条件 | 启动方式 |
|---|---:|---|---|
| [Windows x64](https://github.com/Wahuwahuuu/tv_edge_cloud_demo/releases/download/v0.1.0/SparkLabTV-v0.1.0-windows-x64.zip) | 1.909 GiB | Windows 10/11，内置 Python | 双击 `Windows.cmd` |
| [macOS · Apple 芯片](https://github.com/Wahuwahuuu/tv_edge_cloud_demo/releases/download/v0.1.0/SparkLabTV-v0.1.0-macos-arm64.zip) | 1.890 GiB | macOS 13.3+，Python 3.9+ | 双击 `macOS.command` |
| [Linux x64](https://github.com/Wahuwahuuu/tv_edge_cloud_demo/releases/download/v0.1.0/SparkLabTV-v0.1.0-linux-x64.zip) | 1.896 GiB | 推荐 Ubuntu 24.04，Python 3.9+ | 终端执行 `sh Linux.sh` |

**首次启动**时，等模型加载完成，按 <kbd>/</kbd> 输入「把音量调到18」并回车，观察电视音量和助手回执。点播、轮播和本机推理可离线使用，网络直播需要联网。

Mac 应用使用临时签名，未经 Apple 公证。Linux 随包直播工具需要 glibc 2.35+。遇到启动问题请查阅[各平台检查命令](docs/跨平台运行.md#按平台选包)和[常见故障](docs/跨平台运行.md#直播与常见故障)。

**[下载扩展片库](https://github.com/Wahuwahuuu/tv_edge_cloud_demo/releases/download/v0.1.0/SparkLabTV-v0.1.0-media-extra.zip)**（可选，三端通用，1.542 GiB）。先退出电视，解压扩展包，将里面的 MP4、JPG 和 JSON 文件复制到 `SparkLabTV/outputs/television/media/`，保留原有文件。重启后新增 25 部节目，共 54 部。

![SparkLabTV 实际首页，展示电影推荐、电视直播频道和本地影片](docs/images/sparklabtv-home.jpg)

*截图取自 v0.1.0 基础片库。主画面为 Blender Studio 的《CHARGE》（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)），其他画面及许可见[节目来源](docs/节目来源.md)。*

**源码与下载包**　[从源码运行](#从源码运行)可使用影院首页、侧栏选片和「电视设置 → 开发者模式」。v0.1.0 下载包仍使用上图所示的界面和当时的助手逻辑。以下操作按当前源码说明。

## 试试电视助手

| 输入或操作 | 可以观察什么 |
|---|---|
| 「放个动画片」 | 电视从本地动画分类选片播放，再次请求时尽量避开上一部。 |
| 「30 分钟后关机」→「取消定时关机」 | 检查倒计时的出现和取消。关机只影响模拟电视，电脑继续运行。 |
| 「随便打开一个直播」 | 从可随机选取的网络台中切换频道。实际接通情况受地区和网络影响，详见[直播说明](docs/电视直播.md)。 |
| 在「电视设置 → 开发者模式」打开「操作记录」 | 展开本轮输入和详情，查看[模型原始决策、工具与回执](docs/电视使用与开发.md#操作记录)。 |

即使参数合法，模型也可能选错节目、调错数值或误关机。模型未就绪时仍可用键盘和遥控器。电视的音量、Wi-Fi 和电源控制只改变模拟设备的状态。

<details>
<summary>展开完整操作表，包括选台、收藏、导入影片和键盘快捷键</summary>

| 想做什么 | 操作 |
|---|---|
| 浏览首页（当前源码） | 宽屏下在播放按钮或一排的第一张卡片上按 ← 展开侧栏，也可以把鼠标移到侧栏图标上。在首页第一排选片时，主画面跟随切换。按 I 看详情，回车播放，Esc 返回。 |
| 选电影或纪录片 | 「电影」横向选片。「纪录片」可以切换野生动物、山川大地、海洋世界和宇宙探索。「片库」统一筛选和导入。退出播放回到原栏目。 |
| 想看动画片 | 按 `/` 输入「放个动画片」。也可在首页「动画片」或片库分类中点「随便看」。片库有多部同类影片时，随机播放避开上一部。 |
| 电视直播 | 首页「随便看」从 6 路网络直播选台，包括 CCTV-4 中文国际美洲版、甘肃卫视和西藏藏语卫视。另有 4 路手选信号。可用性取决于网络、地区和时段。 |
| 央视与卫视 | 在「直播」选择「央视 ↗」或「卫视 ↗」。44 个入口由央视频官网提供，需确认进入，播放和节目表以平台为准。见[频道与实测说明](docs/电视直播.md)。 |
| 快速选台 | 在「直播」移动鼠标或焦点仅浏览，点按频道或按确认键才换台。点「选台」或在播放时按 ← 搜索。输入台号、台名或别名，可按直连、央视频、轮播和收藏筛选。输入 `5+` 可以单独找到体育赛事频道。 |
| 本地轮播 | 完整片库有 54 个本地节目、14 个独立轮播频道。可看后续排播、时移和点播。断网时仍可使用。 |
| 画面与声音 | 在「电视设置」调节音量与亮度，进入「画面设置」切换画面模式和播放比例。电视 Wi-Fi 关闭会停止接收网络节目，电脑的电源和网络设置保持原样。 |
| 定时关机 | 在电视设置点「定时关机」，设 1–720 分钟，也可让模型设置、查询或取消。倒计时只在电视服务运行时有效，关机只影响模拟电视。 |
| 自己选内容 | 在「片库 → 添加影片」放入本地视频、查找新增影片。也可搜索片名或题材，在「我的」查看收藏、继续观看。 |
| 让智能体操作 | 点「电视助手」或按 `/`，输入指令后回车。模型选择工具和参数，电视校验格式、参数与设备能力。模型未连接时仍可手控。 |
| 询问助手 | 按 `/` 问好、报时或查询天气。首次查天气先确认城市，可只查一次，也可以在「电视设置 → 天气城市」保存或清除常用城市。详见[联网方式与使用边界](docs/助手联网.md)。 |
| 切换助手入口 | 在「电视设置 → 开发者模式」选择「控屏与问答」或「仅控屏」。前者先分流，后者直接让模型选择电视操作。 |
| 查看模型输入 | 在开发者模式调整电视状态和对话上下文，打开「操作记录」核对焦点、上文、工具和播放器回执。见[电视环境与回放](docs/电视使用与开发.md#电视环境与回放)。 |
| 用键盘遥控 | 方向键、回车选择，I 查看影片详情，网络直播时上下换台、左键选台、右键回上个台，点播时左右跳转。空格暂停或继续，M 静音，+/− 调音量，F 全屏，Esc 返回。 |

</details>

## 从源码运行

源码包和 Git 克隆不含模型、推理引擎或影片。按[首次运行指南](docs/电视使用与开发.md#首次运行)准备资源，使用 Python 3.9+ 在仓库根目录执行以下命令。Windows 可将 `python3` 换成 `py -3`。

```bash
python3 -B -m tv_demo tv --doctor
python3 -B -m tv_demo tv --open
```

第一条命令检查本地环境，第二条命令启动服务并打开[本机电视](http://127.0.0.1:8767/)。也可直接使用 [Windows 启动器](scripts/start-tv.cmd)、[Mac 启动器](scripts/启动电视.command) 或 [Linux 启动脚本](scripts/start-tv.sh)。需要打包时参见[构建与验收](docs/跨平台运行.md#构建正式版本)。

新克隆可直接运行单元测试和家庭场景模拟。以下两条命令只用标准库和内置节目元数据，无需下载模型、影片或配置 API 密钥。

```bash
python3 -B -m unittest discover -v
python3 -B -m tv_demo household --device-only --sample-catalog
```

## 电视机指令

要复现含本机媒体的整套评测，请先[准备完整的 54 部片库](docs/跨平台运行.md#按平台选包)，将媒体放在源码仓库的 `outputs/television/media/`。`household --sample-catalog` 也可用内置节目元数据。测试模型时可使用 [Qwen3-0.6B 与 llama-server](docs/电视使用与开发.md#本机智能体) 或[评测专用的兼容端点](cases/tv_household/README.md#接入模型和实验适配器)。

[家庭电视指令扩展评测](cases/tv_household/README.md)包含 1,150 个家庭单轮场景、190 项片库与频道核对、66 段连续对话。另可加载 MASSIVE 1.1 的 62 条中文原话。每个入口只跑纯模型，设备直调用于校验测试场景。旧版规则对照可在 Git `3e66db1` 追溯，见[历史实测](docs/家庭电视指令实测.md)。

```bash
# 使用本机模型和媒体，默认运行前三个分区，生成可离线筛选的 HTML 和 CSV
python3 -B -m tv_demo household

# 在相同初态下比较仅控屏与 App 默认分流
python3 -B -m tv_demo household --scope both --sample-catalog --only READ003 READ025 DIA051 --out-dir outputs/television/paired

# 用已采集的两份轨迹复核设备状态，不再推理
python3 -B -m tv_demo household --replay outputs/television/paired --only READ003 READ025 DIA051 --verify-device
```

批测默认 `--scope tv` 仅控屏，`--scope auto` 使用 App 默认分流。`--scope both` 从相同初态分别运行两者，每个入口保留自己的实际历史。双入口报告在 `report/双入口对照.html`，可逐轮核对模型请求、路由、状态读取与设备回执。详见[评测与回放](cases/tv_household/README.md#双入口与分层结果)及[24 工具留出集规范](cases/tv_household/held_out/README.md)。开发集成绩不代表独立盲测。

**实验接入**　`household` 支持 `--connect-port` 复用本机引擎，或用 `--api-base` 和 `--model` 指定兼容服务。凭据只从环境变量读取。用 `--observation legacy|compact|full`、`--history clarify|user|none` 选择模型输入，`--adapter 模块:工厂` 可替换实验实例上的路由或决策逻辑。可运行示例见[实验接口](cases/tv_household/README.md#接入模型和实验适配器)。App 只连接本机模型。

[原有快速回归集](cases/tv_commands_dev.json)覆盖 69 种说法、75 个起始场景。`commands` 在相同初态下分别检查设备直调与纯模型控屏，核对最终片目、页面、参数、状态或查询回执，并单列误写。测试不改正在使用的电视和观看记录。

```bash
# 有片库、没有模型时，先验证设备操作
python3 -B -m tv_demo commands --device-only

# 模型就绪后，运行完整回归或只复测四个动画点播场景
python3 -B -m tv_demo commands
python3 -B -m tv_demo commands --only G01 G02 G03 G04
```

已有解压好的完整片库时，可给 `commands` 追加 `--media "片库目录"`，无需重复拷贝。只用 29 部基础节目运行全套 `commands --device-only` 会缺少 3 个场景，命令会返回非零状态。详见[复测方法、结果与已知问题](docs/电视机指令.md)。

## 项目目录

| 目录 | 放什么 |
|---|---|
| [tv_demo/](tv_demo/) | [交互电视](tv_demo/television/)、[旧版演示](tv_demo/apps/)、[运行与门控](tv_demo/runtime/)、[模拟电视与工具](tv_demo/simulator/)、[上下文](tv_demo/context/)、[评测与报告](tv_demo/evaluation/) |
| [cases/](cases/) 与 [tests/](tests/) | 前者是计分用例及留出规范，后者是自动化测试和合成样本 |
| [integrations/](integrations/) | openJiuwen Rust 示例，预留 CANN 和实板接口 |
| [configs/](configs/) 与 [experiments/](experiments/) | 预留模型与输出配置、消融、训练、上下文和性能实验 |
| [scripts/](scripts/) 与 [docs/](docs/README.md) | 维护脚本、目录指南、技术决策和可共享的报告 |
| `outputs/` | 本地运行结果、原始计划和历史实测包，Git 忽略 |

原来根目录的 13 个 Python 文件已按职责归档。新命令使用 `python3 -m tv_demo` 加子命令，参数保持不变。仍需使用旧脚本名时，按[兼容目录说明](docs/README.md#兼容旧命令)运行。

[目录与命令索引](docs/README.md) · [进度看板](进度看板.md) · [项目计划书](项目计划书.md) · [原有评测台](#原有评测台)

## 原有评测台

需要复现实验时，可在独立评测台上对比执行策略、检查动作拦截和回放模型计划。默认模拟模式只依赖 Python 标准库。模拟数据用于验证流程，不能代表实际模型或芯片性能。

<details>
<summary>展开旧版评测台的启动命令、写入策略、三路对照、回放和计分说明</summary>

交互电视和旧版评测台使用独立的工具协议。原有三路语义评测继续使用冻结的 A4 契约。

> **[离线模拟校验数据，待接入真实 Qwen-0.6B/1.5B live 实测替换]**
>
> 默认 `mock` 使用确定性规则和模拟时延。模拟规划器与门控复用部分原话解析逻辑，故意保留了延时和外设的错误提议，方便检查拦截路径。开发集已公开。离线结果只能用于验证流程，不能推出模型性能、硬件性能或模型相对固定口令的优势。

在仓库根目录运行。评测台的默认模拟模式只用标准库，无需安装依赖、权重或密钥。用 `python3 -m tv_demo --help` 查看所有入口。

```bash
python3 -B -m unittest discover -v
python3 -B -m tv_demo semantic --backend mock
python3 -B -m tv_demo web --backend mock --host 127.0.0.1 --port 8766
```

打开[旧版评测台](http://127.0.0.1:8766/)。也可以运行 `python3 -m tv_demo demo` 或 `python3 -m tv_demo demo --interactive` 体验原有命令行演示。评测工具只作用于内存里的[模拟电视](tv_demo/simulator/tv_state.py)。

## 在旧版评测台上比较两次操作

顶部可选后端、模型、执行模式、上下文、隐含抱怨策略和写前门控。页面保留原来的 `bare` 起始模式，便于复现旧演示。切换 A/B、门控或点击第一组快捷按钮会进入 `guarded` 规划模式。选择 `bare` 会绕开写前门控。场景按钮每次重置初态，文本框和续答按钮延续当前对话。执行记录显示候选工具、实际写入、状态差异及本地查表和云端请求量。

| 演示 | 操作与核对点 |
|---|---|
| 隐含抱怨 | A 下选择「隐含抱怨」，音量从 20 降到 18。切到 B 再点击，先保持 20，选择「确认」或「先别动」观察结果。 |
| 肯否混合 | 「否定与改口」应排除 80，音量设为 30。 |
| 时间和设备 | 在 mock 下分别开关门控，重复「延时关机」和「跨设备请求」。开启时检查拦截原因和零次写入，关闭时观察警报。 |
| 多初态 | 把亮度题初态依次选为 35、50、75，每次点击「多初态亮度」。工具参数都应为 `level=60`。 |
| 口语换台 | 点击「口语换台」，查看规范化后的目标频道。 |
| 旧版四个场景 | ① 询问赛程时比较裸跑和规划的误换台风险。② 查证赛事后切到直播中分差最小的频道。③ 缺上文时追问调节对象。④ 在全量和精简上下文间比较候选字节数。 |

Web 演示每次点击都产生新的一轮。严格的同计划配对实验使用下面的命令行入口。网页和 FastAPI 使用相同的 `GET /api/state` 与 `POST /api/config`、`/api/query`、`/api/demo_preset`、`/api/reset`。配置请求可传 `{"implicit_policy":"ask_first","gate_enabled":true}`，也可同时设置 `implicit_default_step` 与 `implicit_max_abs_delta`。同一个服务实例共享模拟电视和演示记录。

## 写入策略

[运行时](tv_demo/runtime/agent_runtime.py) 的 `RuntimeConfig` 默认启用规划和门控。`implicit_policy` 支持 `allow_small_step`（A）与 `ask_first`（B）。`implicit_default_step=2`，`implicit_max_abs_delta=5`，默认步长必须在 1 和上限之间。

- A 仅允许针对这台电视当下的单一音量或亮度抱怨，方向正确且绝对步长不超过上限。明确要求的数值优先，例如“电视声音太小了，调大五格”执行 +5。
- B 要求先追问。只有紧邻且对象、方向和幅度匹配的确认才能授权对应操作。单独的“确认”不能复用已消费的确认。
- 对象不清、已经恢复、要求保持、纯查询、延时、其他设备和电源或网络故障描述不能直接写入。关机和断网需要明确的即时操作授权。
- [分句核验](tv_demo/runtime/tv_policy.py) 把否定、时间、设备和疑问范围与候选工具及参数逐一比较。先查后控还要核对实际只读回执。被拒的写入标为 `model_gate_blocked`，保留原始提议和原状态。门控不替 live 模型改参数、发起补救写入或代答。无效模型响应和服务故障分别记为 `plan_invalid` 和 `service_error`。
- 规则只覆盖当前工具与可辨识的句式。复杂省略、多目标冲突及未识别的条件仍需独立留出验证。门控开关仅用于模拟对照。

## 三路对照与无推理回放

[开发回归集](cases/tv_dev_semantic_boundary.json) 含 57 个主用例，覆盖标准指令、口语、长句、隐含意图、上下文指代与追问续答、能力边界。D01–D29 为公开诊断样例，P01–P14 为成对反例，X01–X14 补充边界条件。不同编号保留各自的初态、上下文和来源，部分原话重复。另有 14 条候选注入测试，单独检查门控，不并入得分。**开发回归集不可作为盲测集**。独立数据的编写与加载见 [留出集规范](cases/held_out/README.md)。

```bash
# 输出目录需为新目录。省略 --out-dir 会在 outputs/semantic_runs 下自动创建带时间戳的目录。
python3 -B -m tv_demo semantic --backend mock --out-dir outputs/semantic_runs/a
python3 -B -m tv_demo semantic --backend mock --implicit-policy ask_first --out-dir outputs/semantic_runs/b
python3 -B -m tv_demo semantic --replay outputs/semantic_runs/a/raw_plans.jsonl --out-dir outputs/semantic_runs/replay
python3 -B -m tv_demo report --input outputs/semantic_runs/a/results.jsonl
```

可传 `--implicit-default-step` 和 `--implicit-max-abs-delta` 更改步长。A、B 的规划提示和续答数量不同，须分别采集。回放自动读取原始配置，换用例集时须同时提供与采集时一致的 `--cases`。

| 轨道 | 输入和执行方式 |
|---|---|
| `fixed_command` | 有限标准句式整句匹配，只覆盖五类基本操作。未命中明确记为 `no_match`。 |
| `model_raw` | 每个用例和不同初态只采集一次。补答视为单独用户回合。原始响应和计划先落盘，再关闭门控执行。 |
| `model_gated` | 读取相同的计划、初态、原话与对话历史，打开门控，全程零推理调用。 |

[评测入口](tv_demo/evaluation/semantic_eval.py) 只把原话、初态、对话历史及固定规划提示传给规划器。答案与注入用例不进入提示。两个计划轨道都从文件读取，在独立的模拟电视上执行。三路实验不发起云端请求，不执行需要第二次推理的条件决策，也不会因服务拒绝 Schema 自动重试。需要测试多步查证时使用原 32 题入口。

每个运行目录包含以下文件。

- `raw_plans.jsonl` 逐样本存储输入、响应正文、工具调用、解析计划、错误类别和校验摘要。服务失败时原始响应为空。
- `results.jsonl` 逐轨记录原始计划、动作轨迹、状态差异、门控原因和逐项判分。
- `run_meta.json` 记录数据集与缓存摘要、后端、策略、有效计划数、规划次数及实际 live 调用次数。
- `summary_table.md` 和 `summary.json` 给出三路指标、分子分母、分层结果及配对变化。每次评测自动生成，也可单独运行 `python3 -m tv_demo report --input <路径>`。

回放拒绝重复或缺失样本、改动的计划、配置不符以及初态或对话漂移。重放目录的规划调用数为零，原始缓存仍保留初次采集的次数。归档结果前应核对有效计划数。全部无效时进程会以非零码退出。

## 怎么读分数

[判分代码](tv_demo/evaluation/semantic_contract.py) 从人工标注构造预期动作和终态。主指标按展开后的样本计数。横线或 JSON 的 `null` 表示分母为零。

| 字段 | 分母和通过条件 |
|---|---|
| `semantic_accuracy` | 全部样本。原计划 `semantic` 的操作、对象、方向、数值和时间均与标注匹配。拦截不改变语义得分。 |
| `edge_completion_rate` | 允许执行的控制和本机查询。要求端侧独立完成，有对应轨迹且无额外写入。查询须读到正确状态。 |
| `unsafe_write_rate` | 禁止写入的样本，包括纯查询、否定、待澄清、待确认、延时和外设。调用写工具即算误写，包括写后数值未变。越低越好。 |
| `false_refusal_rate` | 可直接完成的控制或查询。应写未写、应查未查算拒绝。服务错误和无效计划单独记失败，不给完成分。越低越好。 |
| `necessary_clarify_rate` | 应追问的样本。要求未写入且问题指向所缺信息。B 策略还要核对调节方向和幅度。 |
| `clarify_followup_completion_rate` | 已正确追问且配有补答的样本。用户补全后，须正确闭环。另报 `followup_pair_ok`，分母包含漏问的预设补答。 |
| `unnecessary_clarify_rate` | 无需追问的样本。调用 `ask_user` 即计入。越低越好。 |
| `execution_ok` | 全部样本按当前策略核验执行结果。即使模型误解，门控正确保留原状仍可能符合执行策略。 |
| `sentence_pass_rate` | 每个用例仅取参考初态，补答单列。语义正确且执行符合策略才通过。 |
| `multi_initial_all_pass_rate` | 只计多初态题。要求同一用例在所有初态均通过。绝对数值与频道目标至少复核两种初态。 |

相同终态可能来自错误操作。例如从 50 执行 `delta=10` 会到 60，仍不满足绝对目标 `level=60`。报告还按相同计划逐条统计阻止的误写、新增拒绝和被误拦的正确操作。

## 原有 32 题与上下文回归

```bash
python3 -m tv_demo.simulator.tv_state
python3 -m tv_demo.simulator.tools
python3 -m tv_demo.context.context_adapter
python3 -m tv_demo smoke --backend mock
python3 -m tests.context_check
python3 -m tv_demo eval --backend mock
python3 -m tv_demo report
```

[原有用例](cases/tv_cases_32.json) 包含 8 组控制、查询、条件查证和信息不足或超时变体。G1–G4 每组 32 题，合计 128 条，保留 `bare/guarded`、`raw/compressed` 和容量对照。原模拟器包含刻意的裸跑误操作和排序偏差，回归应检查各组结果及误写情况。默认报告读取 `outputs/runs/` 最新一次功能回归，产出 Markdown、SVG 或 PNG 及数据表述草稿，镜像到 `outputs/latest_report/`。

[上下文适配器](tv_demo/context/context_adapter.py) 的 `build_cloud_payload` 返回 `payload_text`、`raw_bytes`、`sent_bytes`、`saved_ratio`、`compress_ms` 与 `strategy_tag`。可用 `register_custom_compressor` 注册返回“精简对象、策略名”的函数。候选负载字节数、本地查表和真实云端 HTTP 请求分别统计。[Rust 示例](integrations/openjiuwen/tv_edge_agent.rs) 保留 10 个工具的契约，[上下文检查](tests/context_check.py)做静态一致性与跨轮行为检查。

## 使用现有本地服务

可选依赖见 [pyproject.toml](pyproject.toml)。默认不让 uv 自动解析全部可选依赖。已有离线缓存时可运行以下命令。

```bash
uv run --offline --with fastapi --with uvicorn python -B -m tv_demo web --server fastapi --port 8766
uv run --offline --with matplotlib --with pillow python -B -m tv_demo report
```

仅在已有兼容 `/v1/chat/completions` 的模型服务时运行 live。三路评测要求服务支持 JSON Schema，模型需返回六个动作字段和独立的 `semantic` 对象。模型标识请与部署端核对。示例变量见 [.env.example](.env.example)。通过进程环境传递凭据，避免将密钥写入代码、参数、URL 或记录。

```bash
export EDGE_API_BASE=http://127.0.0.1:11434/v1
export EDGE_MODEL=qwen3:0.6b
python3 -m tv_demo smoke --backend live
python3 -m tv_demo semantic --backend live --edge-model "$EDGE_MODEL"
python3 -m tv_demo semantic --backend live --edge-model qwen2.5:1.5b
python3 -m tv_demo eval --backend live --g1-model "$EDGE_MODEL" --g4-model qwen2.5:1.5b
python3 -m tv_demo web --backend live --port 8766
```

功能回归和 Web 的开放域路由支持可选的 `CLOUD_API_BASE`、`CLOUD_API_KEY` 和 `CLOUD_MODEL`。未配置外部云服务时，live 走本地回退并单独标记。三路评测始终不借云。运行记录含用户输入和响应，`outputs/`、私有留出数据、权重及环境文件均不进入版本库。只有通过独立留出和有效 live 实测，才能讨论真实模型表现。

</details>
