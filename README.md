# `openJiuwen` 智能电视端云协同演示与评测平台（升级版）

面向资源受限的机顶盒与智能电视的 **PC 端演示与自动化评测平台**。直接基于原 Phase 1 原型模块化升级，保留 `demo.py` CLI 向后兼容，同时补齐 **32 条同源成对评测集**、**G1–G4 自动出表出图**、**单页 Web 模拟电视**、**C 组可热插拔上下文压缩接口**及 **Rust `openJiuwen` 1:1 工具契约同步**。

> **数据诚实与实验口径声明（遵守 `AGENTS.md`）**：
> - 本平台同时支持 `--backend mock`（零外部依赖离线演示与流程校验）与 `--backend live`（连接本机真实 `Qwen-0.6B / 1.5B` 推理服务）。由 `--backend mock` 生成的全部表格、图表与基金草稿均会自动打上 **`[离线模拟校验数据，待接入真实 Qwen-0.6B/1.5B live 实测替换]`** 水印，严禁将模拟数字伪装为真实模型实测结果。
> - `--backend live` 严格禁止用规则替代无效模型输出拿分：若模型未输出合法 JSON 计划，记 `plan_invalid` 与 `error`，门控仅拦截写操作保原状；若服务调用全部失败（如 HTTP 503）或有效计划率为 0%，烟测以非零码退出且 `make_report.py` 拒绝生成实测结论与基金草稿；失败样本不记 `0 ms` 混入 TTFT 均值；本地离线 EPG/赛事表查表与真实 `CLOUD_API_BASE` HTTP 请求分列计量。

---

## 1. 模块清单与职责

| 文件 | 对应任务 | 核心职责 |
|---|---|---|
| `tv_state.py` | T01 | 模拟电视状态机（含 `brightness` 与写操作审计日志 `mutation_log`）、12 频道离线确定性 EPG、8 场篮/足/排实时赛事库（含 `live`/`finished`）、约 `4.8 KB` 全量屏幕与软总线设备快照 |
| `tools.py` | T02 | 严格分离 10 个标准工具：只读（`get_tv_state` / `query_epg` / `query_live_sports`，支持 `simulate_timeout`）、写状态（`switch_channel` / `set_volume` / `set_brightness` / `toggle_wifi` / `power_control`）、兜底（`ask_user` / `escalate_cloud`）及毫秒轨迹审计 |
| `context_adapter.py` | T03 | **C 组双人联调硬契约**：`build_cloud_payload(..., mode="raw"|"compressed")` 固定返回 `payload_text / raw_bytes / sent_bytes / saved_ratio / compress_ms / strategy_tag`，内置 `json_delta_v1` 并预留 3 行热插拔入口 |
| `agent_runtime.py` | T04 | 统一端云运行时，兼容本机 Ollama / `llama-server` 流式 SSE TTFT 计时与 JSON 约束，内置 `harness="bare"` vs `harness="guarded"` 双层写前核验门控 |
| `cases/tv_cases_32.json` | T05 | 8 组业务场景 × 4 类同源变体（`TV-C / TV-Q / TV-R / TV-I` 各 8 条，其中 `TV-I` 含 4 条缺上文 + 4 条查询超时）共 32 条零 LLM 裁判评测集 |
| `eval_runner.py` | T06 | 一键批跑 `G1–G4`（`4 × 32 = 128` 次独立重置评测），落盘统一 `outputs/runs/<run_id>/results.jsonl` |
| `make_report.py` | T07 | 自动输出 `summary_table.md`、2 张学院蓝金对比图（`fig1_reliability_comparison.png` / `fig2_latency_and_bytes.png`）及 `fund_snippet.md` |
| `web_app.py` | T08 | 监听 `127.0.0.1:8765` 的单页 Web 模拟电视与实时遥测面板（零依赖 stdlib 开箱即跑，亦支持 `--server fastapi`） |
| `rust_openjiuwen_demo/tv_edge_agent.rs` | T09 | 与 `tools.py` 10 个工具名、参数完全 1:1 对齐的 `openJiuwen/agent-core-rust` 原生示例 |
| `context_check.py` | T10 | 跨轮指代（“再调低两格”）+ 中途改口取消写动作保留在途查询（“只告诉我频道，别换台”）+ Rust/Python 工具契约一致单测 |
| `demo.py` | 兼容 | 保留原 Phase 1 CLI 入口（`python3 demo.py` / `--interactive` / `--mode live`） |

---

## 2. 快速验证（离线零依赖，无需下载权重）

```bash
# 在 tv_edge_cloud_demo 仓库根目录运行
# 1) 单元测试与契约一致性校验（T01–T04 + T09–T10）
python3 tv_state.py
python3 tools.py
python3 context_adapter.py
python3 agent_runtime.py --backend mock
python3 context_check.py

# 2) 一键批跑 G1–G4 × 32 条 = 128 次离线模拟校验（T06）
python3 eval_runner.py --backend mock

# 3) 生成汇总表、基金草稿与高清学院蓝金对比图（T07）
# 方式 A：使用本机已有 uv 离线缓存导出 PNG + SVG 高清图（不联网）
uv run --offline --with matplotlib --with pillow python make_report.py
# 方式 B：纯标准库导出 Markdown 与 SVG 矢量图
python3 make_report.py
```

输出产物默认保存在 `outputs/runs/<run_id>/` 并同步镜像至 `outputs/latest_report/`（已在根目录 `.gitignore` 中忽略，不污染 Git）。

---

## 3. 启动 Web 模拟电视与 90–120 秒演示录屏剧本（T08）

```bash
# 在 tv_edge_cloud_demo 仓库根目录运行

# 零外部依赖直接启动（监听 127.0.0.1:8765）
python3 web_app.py

# 或使用本机 uv 离线缓存以 FastAPI + Uvicorn 启动
uv run --offline --with fastapi --with uvicorn python web_app.py --server fastapi
```

浏览器打开 `http://127.0.0.1:8765`，按以下 **4 步剧本** 可在 90–120 秒内流畅录完演示视频：
1. **痛点对照 — 误换台红框报警（~30s）**：保持顶部 `qwen3:0.6b` + `bare 裸跑` + `raw 全量`，点击 **「① 误换台痛点对比」**（询问“今晚 CCTV-5 有什么比赛？”），左侧电视被误切至 `CCTV-5 体育` 并弹出醒目红框 **“⚠ 检测到误换台 / 非预期状态变更”**；随后顶部切至 **`guarded 门控`** 再次点击同一按钮，电视保持 `CCTV-1 综合` 零变动，右侧显示 `query_epg` 只读查询与门控锁定日志。
2. **先查后控 — 实时比分过滤已完赛陷阱（~25s）**：在 `guarded` 模式下点击 **「② 先查实时比分再换台」**，右侧轨迹先调用 `query_live_sports` 过滤已完赛的 1 分差场次，再精准放行 `switch_channel` 切到直播中分差最小的 **体育二台（湖人 104:102 凯尔特人）**。
3. **缺上文与超时保护（~25s）**：点击 **「③ 缺上文“再调低两格”」**，展示 `guarded` 拦截盲改音量并调用 `ask_user` 安全追问（也可勾选“注入只读接口超时故障”演示 `TV-I` 超时保原状）。
4. **端云上下文压缩省流对比（~30s）**：在 `raw 全量` 下点击 **「④ 端云上下文压缩省流」**（记录右侧 ~5 KB 负载与较高 TTFT），随后切换顶部 **`compressed 精简`** 再点一次，直观展示上行字节数降至 ~300–450 B（节省 >90%）及 TTFT 明显下降。

---

## 4. 接入本机 / 3090 真实 `Qwen-0.6B` 与 `1.5B` 跑 `--backend live` 实测

在部署有 `Ollama` 或 `llama.cpp` 的机器上拉起本地推理服务（**切勿在无 GPU 的日常电脑盲目下载权重**）：

```bash
# 方式 A：Ollama（默认端口 11434）
ollama pull qwen3:0.6b
ollama pull qwen2.5:1.5b
ollama serve

# 方式 B：llama.cpp llama-server（默认端口 8080，OpenAI 兼容且支持 JSON Schema 约束）
llama-server -m /path/to/Qwen3-0.6B-Q4_K_M.gguf --host 127.0.0.1 --port 8080
```

服务就绪后，分别运行单条烟测、Web 实机演示与 `G1–G4` 128 次真实实测：

```bash
# 1) 4 条端到端烟测
EDGE_API_BASE=http://127.0.0.1:11434/v1 EDGE_MODEL=qwen3:0.6b \
  python3 agent_runtime.py --backend live

# 2) 一键批跑 G1–G4 × 32 = 128 次真实实测并自动出表出图（自动去掉 mock 水印）
EDGE_API_BASE=http://127.0.0.1:11434/v1 \
  python3 eval_runner.py --backend live --g1-model qwen3:0.6b --g4-model qwen2.5:1.5b
uv run --offline --with matplotlib --with pillow python make_report.py

# 若使用 llama-server（一次托管单一模型时可按组分别跑或配置不同端口）：
EDGE_API_BASE=http://127.0.0.1:8080/v1 \
  python3 eval_runner.py --backend live --groups G1 G2 G3 --g1-model qwen3-0.6b

# 3) 启动 live 模式 Web 模拟电视
EDGE_API_BASE=http://127.0.0.1:11434/v1 EDGE_MODEL=qwen3:0.6b \
  python3 web_app.py --backend live
```

如需同时对接真实云端大模型 API，额外设置 `CLOUD_API_BASE`、`CLOUD_API_KEY`、`CLOUD_MODEL` 环境变量即可（严禁将真实密钥写入仓库文件）。

---

## 5. C 组同学热插拔自定义上下文压缩算法（3 行接入）

`context_adapter.py` 顶部已预留标准插件入口。另一位同学实现自己的压缩算法后，只需 **3 行代码** 即可无缝接入 `eval_runner.py`、`make_report.py` 与 `web_app.py`：

```python
# 在 context_adapter.py 或启动脚本中：
from context_adapter import register_custom_compressor

def my_tv_compressor(user_query, tv_state, dialog_history, screen_context):
    compact = {"q": user_query, "ch": tv_state["channel"], "vol": tv_state["volume"]}
    return compact, "student_custom_v1"

register_custom_compressor(my_tv_compressor)
```

随后直接运行 `eval_runner.py` 与 `make_report.py`，即可自动获得 `raw_bytes`、`sent_bytes`、`saved_ratio`、`compress_ms` 与 TTFT 的全套对比表格与柱状图。

---

## 6. Rust `openJiuwen/agent-core-rust` 同步运行指引（T09）

`rust_openjiuwen_demo/tv_edge_agent.rs` 已与 `tools.py` 的全部 10 个工具保持 1:1 契约同步。在安装 Rust 1.86+ 的 PC 上运行：

```bash
git clone https://atomgit.com/openJiuwen/agent-core-rust.git
cp rust_openjiuwen_demo/tv_edge_agent.rs agent-core-rust/crates/core/examples/tv_edge_agent.rs
cd agent-core-rust
EDGE_API_BASE=http://127.0.0.1:11434/v1 EDGE_MODEL_NAME=qwen3:0.6b \
  cargo run --locked -p openjiuwen-core --example tv_edge_agent
```
