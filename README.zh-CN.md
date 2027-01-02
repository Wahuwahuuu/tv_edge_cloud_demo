# <img src="tv_demo/television/web/logo.svg" width="24" alt=""> SparkLabTV

[English](README.md) · **简体中文**

SparkLabTV 是一台运行在电脑上的模拟电视，用来开发和测试本地电视助手。试着让助手放一部电影，再用屏幕遥控器暂停。两次操作会出现在同一份记录里，方便对照模型的选择和电视的实际反应。

[下载最新正式版](https://github.com/Wahuwahuuu/tv-agent-lab/releases/latest) · [从源码运行](#从源码运行) · [运行评测](#运行评测)

![SparkLabTV 影院首页，展示《最后的能量》、精选电影和电视直播](docs/images/sparklabtv-home.jpg)

*SparkLabTV v0.2.0 首页。主画面裁自 Blender Studio 的 [《CHARGE》](https://commons.wikimedia.org/wiki/File:Charge_-_Blender_Open_Movie-full_movie.webm)，叠加了电视界面，原作采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 许可。*

## 快速开始

**[下载 v0.2.0](https://github.com/Wahuwahuuu/tv-agent-lab/releases/tag/v0.2.0)** · [发布说明](docs/releases/v0.2.0.md) · [下载旧版](https://github.com/Wahuwahuuu/tv-agent-lab/releases/tag/v0.1.0)

每个平台包都包含 **Qwen3-0.6B**、llama.cpp、29 部节目和 14 个本地轮播频道。离线时也能看影片、用助手。收看网络直播和更新天气预报时需要联网。

| 平台 | v0.2.0 压缩包 | 启动方式 |
|---|---|---|
| Windows 10/11 x64 | [SparkLabTV-v0.2.0-windows-x64.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-windows-x64.zip) · 1.95 GiB | 双击 `Windows.cmd` |
| macOS 13.3+，Apple 芯片 | [SparkLabTV-v0.2.0-macos-arm64.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-macos-arm64.zip) · 1.91 GiB | 双击 `macOS.command` |
| Linux x64，推荐 Ubuntu 24.04 | [SparkLabTV-v0.2.0-linux-x64.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-linux-x64.zip) · 1.93 GiB | 执行 `sh Linux.sh` |

解压后进入 `SparkLabTV` 文件夹，按上表启动。Windows 包已自带 Python，macOS 和 Linux 需要 Python 3.9 或更高版本。

想把片库扩充到 54 部节目，可以下载三端通用的 [SparkLabTV-v0.2.0-media-extra.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-media-extra.zip)（1.54 GiB）。先退出电视，把解压出的 MP4、JPG 和 JSON 文件复制到 `outputs/television/media/`，再打开电视即可。

## 试试电视助手

按 <kbd>/</kbd> 打开助手，输入一句话，按 <kbd>Enter</kbd> 发送。可以从下面几句开始。

| 输入 | 可以观察什么 |
|---|---|
| 把音量调到18 | 音量条是否停在 18。 |
| 放个动画片 | 助手从片库里选了哪一部。 |
| 现在几点 | 助手的报时是否与电脑时钟一致。 |
| 南京明天会下雨吗 | 确认城市后，查看明天的降水概率。 |

用方向键浏览，<kbd>Enter</kbd> 确认，<kbd>Space</kbd> 暂停或继续，<kbd>Esc</kbd> 返回。

浏览直播列表时，移动光标不会换台。单击右侧频道可在左侧小窗预览，点小窗或双击频道进入全屏。用遥控器选中其他台后，按确认键预览，再按一次全屏。支持快速起播的设备在预览或收看内置台时会同时接收 5 路直播，只解码当前台。离开网络直播 20 秒后停止接收，待机或关闭电视 Wi-Fi 时立即停止。

试过点播后，打开 **电视设置 → 开发者模式 → 操作记录**，可以看到模型选了哪个工具、电视是否接受请求，以及播放器有没有出画。

## 从源码运行

准备 Python 3.9 或更高版本，在仓库根目录运行以下命令。Windows 可将 `python3` 换成 `py -3`。

```bash
python3 -m tv_demo tv --doctor
python3 -m tv_demo tv --open
```

第一条命令检查本机环境，第二条在浏览器里打开[电视首页](http://127.0.0.1:8767/)。自用影片放进仓库根目录的 `media_sensitive/`，例如 `media_sensitive/电视剧/四季旅行/第一季/第01集.mp4`。电视默认合并展示两处的影片，自用片在前，`outputs/television/media/` 中的内置片在后。运行时可点 **片库 → 添加影片 → 查找新增影片** 刷新。需要只看某个目录时用 `--media 目录`。详见[片库管理与批量压缩](docs/电视使用与开发.md#自用片库)。

要启用助手，把 [Qwen](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/tree/main) 的 `Qwen3-0.6B-Q8_0.gguf` 放到 `outputs/television/models/`，将 [llama-server](https://github.com/ggml-org/llama.cpp) 加入 `PATH`，再重启电视。

## 运行评测

[家庭电视指令评测](cases/tv_household/README.md)涵盖日常指令、按台名和片名查找、连续对话。刚克隆的仓库就可以用内置节目目录测试模拟电视，无需准备模型和影片。

```bash
python3 -m unittest discover -v
python3 -m tv_demo commands --device-only --sample-catalog --only P03 P04
python3 -m tv_demo household --device-only --sample-catalog
```

两种评测都支持 `--sample-catalog`，使用同一份 [54 部标准节目元数据](docs/评测与回放.md#标准片库)，每部最长 3 分钟。对照结果前请核对各次 `summary.json` 中的 `catalog_id`。

本机模型就绪后，可以让两组测试从相同的电视状态出发，对比「原始模型」与应用的「默认助手」。

```bash
python3 -m tv_demo household --strategy raw --sample-catalog --only READ003 READ025 DIA051 --out-dir outputs/run_raw
python3 -m tv_demo household --strategy app --sample-catalog --only READ003 READ025 DIA051 --out-dir outputs/run_app
```

终端会输出 HTML 报告路径。分别打开两份报告可逐轮核对结果。也可[接入自定义策略](cases/tv_household/README.md#接入模型和实验适配器)。

## 更多文档

[电视操作](docs/电视使用与开发.md) · [跨平台运行](docs/跨平台运行.md) · [电视直播](docs/电视直播.md) · [天气与联网](docs/助手联网.md) · [评测与回放](docs/评测与回放.md) · [节目来源](docs/节目来源.md) · [项目目录](docs/README.md)
