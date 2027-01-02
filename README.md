# <img src="tv_demo/television/web/logo.svg" width="24" alt=""> SparkLabTV

**English** · [简体中文](README.zh-CN.md)

SparkLabTV is a desktop TV simulator for building and testing local AI assistants. Ask the assistant to play a film, then pause it with the on-screen remote. Both actions appear in the same log, so you can compare what the model requested with what the TV actually did.

[Download the latest release](https://github.com/Wahuwahuuu/tv-agent-lab/releases/latest) · [Run from source](#run-from-source) · [Run evaluations](#run-evaluations)

![The SparkLabTV home screen with a preview of Charge, a row of films and a live TV guide](docs/images/sparklabtv-home.jpg)

*SparkLabTV v0.2.0 with a cropped still from [CHARGE](https://commons.wikimedia.org/wiki/File:Charge_-_Blender_Open_Movie-full_movie.webm) by Blender Studio ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).*

## Quick start

**[Download v0.2.0](https://github.com/Wahuwahuuu/tv-agent-lab/releases/tag/v0.2.0)** · [Release notes](docs/releases/v0.2.0.md) · [Previous release](https://github.com/Wahuwahuuu/tv-agent-lab/releases/tag/v0.1.0)

Each desktop package includes **Qwen3-0.6B**, llama.cpp, 29 videos and 14 channels programmed from the local library. The assistant and local playback work offline. Live streams and weather updates need an internet connection.

| Platform | v0.2.0 ZIP | Launch |
|---|---|---|
| Windows 10/11 x64 | [SparkLabTV-v0.2.0-windows-x64.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-windows-x64.zip) · 1.95 GiB | Double-click `Windows.cmd` |
| macOS 13.3+ on Apple silicon | [SparkLabTV-v0.2.0-macos-arm64.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-macos-arm64.zip) · 1.91 GiB | Double-click `macOS.command` |
| Linux x64 (Ubuntu 24.04) | [SparkLabTV-v0.2.0-linux-x64.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-linux-x64.zip) · 1.93 GiB | Run `sh Linux.sh` |

Extract the ZIP, open the `SparkLabTV` folder and run the launcher for your platform. The Windows package includes Python. On macOS and Linux, you’ll need Python 3.9 or later.

The optional [SparkLabTV-v0.2.0-media-extra.zip](https://github.com/Wahuwahuuu/tv-agent-lab/releases/download/v0.2.0/SparkLabTV-v0.2.0-media-extra.zip) (1.54 GiB) adds 25 videos on any platform. Close the app, copy the extracted MP4, JPG and JSON files into `outputs/television/media/`, then reopen it.

## Try the assistant

The interface and assistant use Simplified Chinese. Press <kbd>/</kbd>, paste one of these prompts and press <kbd>Enter</kbd>.

| Prompt | English translation |
|---|---|
| 把音量调到18 | Set the volume to 18. |
| 放个动画片 | Play an animated film. |
| 现在几点 | What time is it? |
| 南京明天会下雨吗 | Will it rain in Nanjing tomorrow? |

Use the arrow keys to browse, <kbd>Enter</kbd> to select, <kbd>Space</kbd> to pause or resume, and <kbd>Esc</kbd> to go back.

In the live TV guide, move the pointer or focus to browse. Click a channel once to preview it on the left. Click the preview or double-click the channel to watch full screen. With a remote, press OK on a different channel to preview it, then press OK again to watch. On supported devices, previewing or watching a built-in station buffers all five live feeds in memory. Only the selected channel is decoded. Buffering stops 20 seconds after you leave live TV, or immediately on standby or when TV Wi-Fi is disabled.

Ask “你能播放什么动画片？” to look up actual titles. The read-only `search_library` tool groups episodes into shows. Playback accepts a partial title when it identifies one work. If several match, the TV offers names to choose from.

Try the film request, then open **电视设置 → 开发者模式 → 操作记录** (Settings → Developer mode → Activity log). You can see which tool the model chose, whether the TV accepted the request, and whether the player displayed a frame.

## Run from source

From the repository root, run the following commands with Python 3.9 or later. On Windows, use `py -3` in place of `python3`.

```bash
python3 -m tv_demo tv --doctor
python3 -m tv_demo tv --open
```

The first command checks your setup. The second opens the TV at [127.0.0.1:8767](http://127.0.0.1:8767/). Put personal videos under the ignored `media_sensitive/` folder, for example `media_sensitive/Drama/Show/Season 1/S01E02.mp4`. The TV detects new files and shows them first, followed by the built-in collection from `outputs/television/media/`. Pass `--media PATH` to use just one folder. See [episodes, resume and batch compression](docs/电视使用与开发.md#自用片库).

For local updates on Apple Silicon, [build the app separately from its model and media](docs/电视使用与开发.md#本机安装版与资源分开更新). The installed app reuses the same data folder across updates.

**片库 → 添加影片 → 自动联网配图** enables optional posters, stills and title logos for personal movies and series. It starts off in a new profile. Lookups use the title and type with Cinemeta and Wikidata, then fetch images from MetaHub by public ID. Years are checked locally. Videos, frames, file paths and watch history stay on this device. [Artwork settings and local overrides](docs/电视使用与开发.md#自动联网配图)

For the assistant, put `Qwen3-0.6B-Q8_0.gguf` from [Qwen](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/tree/main) in `outputs/television/models/` and add [llama-server](https://github.com/ggml-org/llama.cpp) to your `PATH`. Restart the TV to load the model.

## Run evaluations

The [household suite](cases/tv_household/README.md) covers everyday requests, channel and title lookups, and multi-turn conversations. You can test the simulated device with the sample catalog on a fresh clone.

```bash
python3 -m unittest discover -v
python3 -m tv_demo commands --device-only --sample-catalog --only P03 P04
python3 -m tv_demo household --device-only --sample-catalog
```

Both evaluation commands accept `--sample-catalog` for the same 54 programmes, each up to three minutes long. Check `catalog_id` in each run’s `summary.json` before comparing results.

With a local model installed, compare the single-call `raw` policy (evaluation default) with `app` (interactive default) on the same initial states.

```bash
python3 -m tv_demo household --strategy raw --sample-catalog --only READ003 READ025 DIA051 --out-dir outputs/run_raw
python3 -m tv_demo household --strategy app --sample-catalog --only READ003 READ025 DIA051 --out-dir outputs/run_app
```

Open each run’s HTML report for turn-by-turn evidence. A [custom policy](cases/tv_household/README.md#接入模型和实验适配器) can run in the same TV window and both evaluation commands.

## Documentation

These guides are in Chinese.

[TV controls](docs/电视使用与开发.md) · [Platform setup](docs/跨平台运行.md) · [Live TV](docs/电视直播.md) · [Weather and connectivity](docs/助手联网.md) · [Evaluation and replay](docs/评测与回放.md) · [Media credits](docs/节目来源.md) · [Project layout](docs/README.md)
