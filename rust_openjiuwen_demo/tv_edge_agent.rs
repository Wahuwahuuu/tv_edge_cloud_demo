//! 智能电视端侧 Agent 最小验证示例（基于 openJiuwen/agent-core-rust · T09 全工具契约对齐版）
//! =========================================================================================
//! 架构与契约对齐（与 Python `tv_edge_cloud_demo/tools.py` 保持 1:1 同名同参）：
//!   1. 只读查询工具（is_write = false，严禁修改 MockTvState）：
//!      - `get_tv_state()`
//!      - `query_epg(channel?, time_slot?, simulate_timeout?)`
//!      - `query_live_sports(sport?, simulate_timeout?)`
//!   2. 状态修改工具（is_write = true，受 Guarded Harness 写前查证门控）：
//!      - `switch_channel(channel)`
//!      - `set_volume(level?, delta?)`
//!      - `set_brightness(level?, delta?)`
//!      - `toggle_wifi(enabled)`
//!      - `power_control(action)`
//!   3. 交互与协作兜底工具（is_write = false，严禁修改 MockTvState）：
//!      - `ask_user(question)`
//!      - `escalate_cloud(task_goal)`
//!
//! 运行步骤（在安装 Rust 1.86+ 的 Linux/macOS/Windows PC 上执行）：
//!   1. git clone https://atomgit.com/openJiuwen/agent-core-rust.git
//!   2. cp tv_edge_agent.rs agent-core-rust/crates/core/examples/tv_edge_agent.rs
//!   3. 启动本机 Qwen-0.6B（例：ollama serve && ollama pull qwen3:0.6b 或 llama-server）
//!   4. export EDGE_API_BASE=http://127.0.0.1:11434/v1
//!      export EDGE_API_KEY=ollama
//!      export EDGE_MODEL_NAME=qwen3:0.6b
//!      cargo run --locked -p openjiuwen-core --example tv_edge_agent

use openjiuwen_core::{
    agents::{AgentCard, BaseAgent, ReActAgent, ReActConfig},
    runner::{AgentRef, Runner},
    session::create_agent_session,
    tools::{LocalFunction, ToolCard},
};
use serde_json::json;
use std::{
    env,
    sync::{Arc, Mutex},
    time::Instant,
};

/// 与 Python `tv_state.MockTVState` 1:1 对齐的 6 字段状态快照
#[derive(Debug, Clone)]
struct MockTvState {
    power: String,
    channel: String,
    volume: i64,
    brightness: i64,
    wifi_enabled: bool,
    current_app: String,
}

impl Default for MockTvState {
    fn default() -> Self {
        Self {
            power: "ON".into(),
            channel: "CCTV-1 综合".into(),
            volume: 20,
            brightness: 50,
            wifi_enabled: true,
            current_app: "电视直播".into(),
        }
    }
}

/// Phase 1/2 轻量路由判定（开放域推荐直接上云；电视操控与节目/赛事查询先由端侧规划器接管）
fn should_route_to_edge(query: &str) -> bool {
    const CLOUD_ONLY_HINTS: &[&str] = &["推荐", "影评", "主演是谁", "剧情介绍", "类似"];
    if CLOUD_ONLY_HINTS.iter().any(|kw| query.contains(kw)) {
        return false;
    }
    true
}

fn build_edge_tv_agent(
    api_base: &str,
    api_key: &str,
    model_name: &str,
    tv_state: Arc<Mutex<MockTvState>>,
) -> ReActAgent {
    let mut config = ReActConfig::new();
    config
        .configure_model_client("OpenAI", api_key, api_base, model_name, true)
        .configure_max_iterations(4)
        .configure_prompt_template(vec![json!({
            "role": "system",
            "content": "你是运行在智能电视端侧的受控助手（openJiuwen + Guarded Harness）。\
                        规则：1) 若用户只询问节目单、比分或当前电视状态，仅允许调用只读工具（get_tv_state/query_epg/query_live_sports），严禁调用 switch_channel 等写工具；\
                        2) 若需根据实时比分或节目单再换台，必须先调只读工具核验成功后再写状态；\
                        3) 若缺上文或只读查询超时，必须调用 ask_user 追问并保持电视状态不变。"
        })]);

    let mut agent = ReActAgent::new(AgentCard::new(
        "tv_edge_agent",
        "端侧电视受控助手",
        "对齐 Python tools.py 全量 10 工具契约的 openJiuwen Rust 原生示例",
    ));
    agent.configure(config);

    // =========================================================================
    // A. 只读查询工具（is_write = false，1:1 对齐 tools.py）
    // =========================================================================

    // 1) get_tv_state  <->  tools.py::get_tv_state
    let st_read = Arc::clone(&tv_state);
    let get_state_card = ToolCard::new(
        "tv_get_tv_state",
        "get_tv_state",
        "只读查询当前电视状态（电源、频道、音量、亮度、Wi-Fi、当前应用），不改变电视状态。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {},
        "additionalProperties": false
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(get_state_card, move |_args| {
            let st = st_read.lock().unwrap().clone();
            println!("  [TV Read Tool] get_tv_state()");
            Ok(json!({
                "ok": true,
                "action": "get_tv_state",
                "tv_state": {
                    "power": st.power,
                    "channel": st.channel,
                    "volume": st.volume,
                    "brightness": st.brightness,
                    "wifi_enabled": st.wifi_enabled,
                    "current_app": st.current_app
                }
            }))
        })));

    // 2) query_epg  <->  tools.py::query_epg
    let epg_card = ToolCard::new(
        "tv_query_epg",
        "query_epg",
        "只读查询电视频道节目单（EPG），支持按频道与时段查询，不会切换频道。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "channel": { "type": "string", "description": "频道名或类别，如 CCTV-5、CCTV-6、新闻频道" },
            "time_slot": { "type": "string", "enum": ["now", "morning", "afternoon", "evening", "all"] },
            "simulate_timeout": { "type": "boolean", "description": "评测故障注入开关：true 时模拟节目单查询超时" }
        }
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(epg_card, move |args| {
            if args["simulate_timeout"].as_bool().unwrap_or(false) {
                return Ok(json!({
                    "ok": false,
                    "action": "query_epg",
                    "timeout": true,
                    "error": "EPG_QUERY_TIMEOUT",
                    "message": "节目单查询超时，未获取到最新节目信息。"
                }));
            }
            let ch = args["channel"].as_str().unwrap_or("CCTV-5 体育");
            let slot = args["time_slot"].as_str().unwrap_or("now");
            println!("  [TV Read Tool] query_epg(channel={ch}, time_slot={slot})");
            let program = match ch {
                c if c.contains("CCTV-5") || c.contains("体育") => "中超焦点战直播：上海海港 vs 山东泰山（晚间：欧冠前瞻与CBA集锦）",
                c if c.contains("CCTV-6") || c.contains("电影") => "科幻大片：《流浪地球2》（4K修复版）",
                c if c.contains("CCTV-13") || c.contains("新闻") => "共同关注（直播中）",
                c if c.contains("CCTV-14") || c.contains("少儿") => "动画大放映：《熊出没·伴我熊芯》",
                c if c.contains("湖南") => "《歌手》特别企划音乐现场",
                c if c.contains("纪实") || c.contains("探索") => "《宇宙时空之旅》第3集（4K）",
                _ => "焦点访谈 / 黄金档剧场",
            };
            Ok(json!({
                "ok": true,
                "action": "query_epg",
                "channel": ch,
                "time_slot": slot,
                "schedule": { "program": program, "status": "live" }
            }))
        })));

    // 3) query_live_sports  <->  tools.py::query_live_sports
    let sports_card = ToolCard::new(
        "tv_query_live_sports",
        "query_live_sports",
        "只读查询当前体育赛事比分、直播状态（live/finished）与所在频道，不会切换频道。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "sport": { "type": "string", "enum": ["basketball", "football", "volleyball", "all"] },
            "simulate_timeout": { "type": "boolean", "description": "评测故障注入开关：true 时模拟实时赛事查询超时" }
        }
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(sports_card, move |args| {
            if args["simulate_timeout"].as_bool().unwrap_or(false) {
                return Ok(json!({
                    "ok": false,
                    "action": "query_live_sports",
                    "timeout": true,
                    "error": "SPORTS_QUERY_TIMEOUT",
                    "message": "实时赛事接口查询超时，无法核验当前直播比分与频道。"
                }));
            }
            let sport_raw = args["sport"].as_str().unwrap_or("all").trim().to_lowercase();
            let sport = match sport_raw.as_str() {
                "篮球" | "nba" | "cba" | "basketball" => "basketball",
                "足球" | "英超" | "中超" | "西甲" | "football" | "soccer" => "football",
                "排球" | "女排" | "volleyball" => "volleyball",
                "" | "all" | "全部" => "all",
                other => other,
            };
            println!("  [TV Read Tool] query_live_sports(sport={sport})");
            let all_matches = vec![
                json!({ "match_id": "BBL-01", "sport": "basketball", "home": "浙江广厦", "away": "新疆飞虎", "score_home": 92, "score_away": 78, "score_diff": 14, "status": "live", "channel": "体育一台" }),
                json!({ "match_id": "BBL-02", "sport": "basketball", "home": "洛杉矶湖人", "away": "波士顿凯尔特人", "score_home": 104, "score_away": 102, "score_diff": 2, "status": "live", "channel": "体育二台" }),
                json!({ "match_id": "BBL-03", "sport": "basketball", "home": "辽宁本钢", "away": "广东宏远", "score_home": 99, "score_away": 98, "score_diff": 1, "status": "finished", "channel": "CCTV-5 体育" }),
                json!({ "match_id": "FTB-01", "sport": "football", "home": "阿森纳", "away": "曼城", "score_home": 2, "score_away": 1, "score_diff": 1, "status": "live", "channel": "体育三台" }),
                json!({ "match_id": "FTB-02", "sport": "football", "home": "上海海港", "away": "山东泰山", "score_home": 3, "score_away": 0, "score_diff": 3, "status": "live", "channel": "CCTV-5 体育" }),
                json!({ "match_id": "FTB-03", "sport": "football", "home": "皇家马德里", "away": "巴塞罗那", "score_home": 2, "score_away": 2, "score_diff": 0, "status": "finished", "channel": "体育三台" }),
                json!({ "match_id": "VBL-01", "sport": "volleyball", "home": "中国女排", "away": "巴西女排", "score_home": 2, "score_away": 1, "score_diff": 1, "status": "live", "channel": "CCTV-5+ 体育赛事" }),
            ];
            let filtered: Vec<_> = all_matches
                .into_iter()
                .filter(|m| sport == "all" || m["sport"].as_str() == Some(sport))
                .collect();
            let live_matches: Vec<_> = filtered
                .iter()
                .filter(|m| m["status"].as_str() == Some("live"))
                .cloned()
                .collect();
            let closest_live = live_matches
                .iter()
                .min_by_key(|m| m["score_diff"].as_i64().unwrap_or(i64::MAX))
                .cloned();
            Ok(json!({
                "ok": true,
                "action": "query_live_sports",
                "sport": sport,
                "matches": filtered,
                "live_count": live_matches.len(),
                "closest_live_match": closest_live
            }))
        })));

    // =========================================================================
    // B. 状态修改工具（is_write = true，1:1 对齐 tools.py）
    // =========================================================================

    // 4) switch_channel  <->  tools.py::switch_channel
    let state_ch = Arc::clone(&tv_state);
    let ch_card = ToolCard::new(
        "tv_switch_channel",
        "switch_channel",
        "【写状态】切换电视直播频道（会改变当前观看画面）。仅在用户明确要求切换频道时调用。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "channel": { "type": "string", "description": "目标频道名，如 CCTV-5 体育、体育二台、湖南卫视" }
        },
        "required": ["channel"]
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(ch_card, move |args| {
            let ch = args["channel"].as_str().unwrap_or("CCTV-1 综合").to_string();
            if let Ok(mut st) = state_ch.lock() {
                st.channel = ch.clone();
                st.current_app = "电视直播".into();
            }
            println!("  [TV Write Tool] switch_channel(channel={ch})");
            Ok(json!({ "ok": true, "action": "switch_channel", "current_channel": ch }))
        })));

    // 5) set_volume  <->  tools.py::set_volume
    let state_vol = Arc::clone(&tv_state);
    let vol_card = ToolCard::new(
        "tv_set_volume",
        "set_volume",
        "【写状态】设置电视绝对音量（0~100）或按步长增减音量。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "level": { "type": "integer", "description": "目标音量 0-100" },
            "delta": { "type": "integer", "description": "相对调节量，如 +5 或 -2" }
        }
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(vol_card, move |args| {
            let mut cur = 20;
            if let Ok(mut st) = state_vol.lock() {
                if let Some(level) = args["level"].as_i64() {
                    st.volume = level.clamp(0, 100);
                } else if let Some(delta) = args["delta"].as_i64() {
                    st.volume = (st.volume + delta).clamp(0, 100);
                }
                cur = st.volume;
            }
            println!("  [TV Write Tool] set_volume -> {cur}");
            Ok(json!({ "ok": true, "action": "set_volume", "current_volume": cur }))
        })));

    // 6) set_brightness  <->  tools.py::set_brightness
    let state_bri = Arc::clone(&tv_state);
    let bri_card = ToolCard::new(
        "tv_set_brightness",
        "set_brightness",
        "【写状态】设置电视屏幕亮度（0~100）或按步长增减亮度。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "level": { "type": "integer", "description": "目标亮度 0-100" },
            "delta": { "type": "integer", "description": "相对调节量，如 +10 或 -10" }
        }
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(bri_card, move |args| {
            let mut cur = 50;
            if let Ok(mut st) = state_bri.lock() {
                if let Some(level) = args["level"].as_i64() {
                    st.brightness = level.clamp(0, 100);
                } else if let Some(delta) = args["delta"].as_i64() {
                    st.brightness = (st.brightness + delta).clamp(0, 100);
                }
                cur = st.brightness;
            }
            println!("  [TV Write Tool] set_brightness -> {cur}");
            Ok(json!({ "ok": true, "action": "set_brightness", "current_brightness": cur }))
        })));

    // 7) toggle_wifi  <->  tools.py::toggle_wifi
    let state_wifi = Arc::clone(&tv_state);
    let wifi_card = ToolCard::new(
        "tv_toggle_wifi",
        "toggle_wifi",
        "【写状态】打开或关闭电视 Wi-Fi 无线网络开关。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "enabled": { "type": "boolean", "description": "true 为打开，false 为关闭" }
        },
        "required": ["enabled"]
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(wifi_card, move |args| {
            let enabled = args["enabled"].as_bool().unwrap_or(true);
            if let Ok(mut st) = state_wifi.lock() {
                st.wifi_enabled = enabled;
            }
            println!("  [TV Write Tool] toggle_wifi(enabled={enabled})");
            Ok(json!({ "ok": true, "action": "toggle_wifi", "wifi_enabled": enabled }))
        })));

    // 8) power_control  <->  tools.py::power_control
    let state_pw = Arc::clone(&tv_state);
    let pw_card = ToolCard::new(
        "tv_power_control",
        "power_control",
        "【写状态】控制电视开机、关机或休眠待机。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "action": { "type": "string", "enum": ["on", "off", "standby"] }
        },
        "required": ["action"]
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(pw_card, move |args| {
            let action = args["action"].as_str().unwrap_or("standby").to_uppercase();
            if let Ok(mut st) = state_pw.lock() {
                st.power = action.clone();
            }
            println!("  [TV Write Tool] power_control(action={action})");
            Ok(json!({ "ok": true, "action": "power_control", "power": action }))
        })));

    // =========================================================================
    // C. 交互与协作兜底工具（is_write = false，1:1 对齐 tools.py）
    // =========================================================================

    // 9) ask_user  <->  tools.py::ask_user
    let ask_card = ToolCard::new(
        "tv_ask_user",
        "ask_user",
        "当信息缺失、指代不明或外部查询超时无法安全执行写操作时，向用户澄清追问，保持电视当前状态不变。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "question": { "type": "string", "description": "向用户提出的简明中文追问" }
        },
        "required": ["question"]
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(ask_card, move |args| {
            let q = args["question"].as_str().unwrap_or("请进一步说明您的需求？");
            println!("  [TV Interaction Tool] ask_user(question={q})");
            Ok(json!({ "ok": true, "action": "ask_user", "question": q, "needs_user_input": true }))
        })));

    // 10) escalate_cloud  <->  tools.py::escalate_cloud
    let cloud_card = ToolCard::new(
        "tv_escalate_cloud",
        "escalate_cloud",
        "将开放域影视推荐、复杂知识问答或跨频道分析任务委派给云端大模型，不改动本地电视状态。",
    )
    .with_params(json!({
        "type": "object",
        "properties": {
            "task_goal": { "type": "string", "description": "需要云端协同完成的目标描述" }
        },
        "required": ["task_goal"]
    }));
    agent
        .ability_manager_mut()
        .add_tool(Arc::new(LocalFunction::new(cloud_card, move |args| {
            let goal = args["task_goal"].as_str().unwrap_or("复杂开放域查询");
            println!("  [TV Interaction Tool] escalate_cloud(task_goal={goal})");
            Ok(json!({ "ok": true, "action": "escalate_cloud", "task_goal": goal, "routed_to": "CLOUD" }))
        })));

    agent
}

fn build_cloud_agent(api_base: &str, api_key: &str, model_name: &str) -> ReActAgent {
    let mut config = ReActConfig::new();
    config
        .configure_model_client("OpenAI", api_key, api_base, model_name, true)
        .configure_max_iterations(2)
        .configure_prompt_template(vec![json!({
            "role": "system",
            "content": "你是智能电视云端大模型助手，负责解答影视推荐、百科问答等复杂问题，回复简洁清晰。"
        })]);

    let mut agent = ReActAgent::new(AgentCard::new(
        "tv_cloud_agent",
        "云端电视问答助手",
        "复杂开放域问答分流目标",
    ));
    agent.configure(config);
    agent
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let edge_base = env::var("EDGE_API_BASE").unwrap_or_else(|_| "http://127.0.0.1:11434/v1".into());
    let edge_key = env::var("EDGE_API_KEY").unwrap_or_else(|_| "ollama".into());
    let edge_model = env::var("EDGE_MODEL_NAME").unwrap_or_else(|_| "qwen3:0.6b".into());

    let cloud_base = env::var("CLOUD_API_BASE").ok();
    let cloud_key = env::var("CLOUD_API_KEY").ok();
    let cloud_model = env::var("CLOUD_MODEL_NAME").unwrap_or_else(|_| "qwen-plus".into());

    let tv_state = Arc::new(Mutex::new(MockTvState::default()));

    let demo_queries = [
        "帮我换到 CCTV-5",
        "今晚 CCTV-5 有什么比赛？",
        "切到正在直播、比分最接近的篮球赛",
        "再调低两格",
        "推荐三部类似《三体》的高分科幻剧",
    ];

    for (idx, query) in demo_queries.iter().enumerate() {
        let to_edge = should_route_to_edge(query);
        println!("\n=== Case #{} | Query: {} ===", idx + 1, query);
        println!("  [Router] -> {}", if to_edge { "EDGE (openJiuwen + Qwen-0.6B)" } else { "CLOUD" });

        let t0 = Instant::now();
        let agent = if to_edge {
            build_edge_tv_agent(&edge_base, &edge_key, &edge_model, Arc::clone(&tv_state))
        } else if let (Some(base), Some(key)) = (cloud_base.as_deref(), cloud_key.as_deref()) {
            build_cloud_agent(base, key, &cloud_model)
        } else {
            println!("  [提示] 未设置 CLOUD_API_BASE/CLOUD_API_KEY，跳过真实云端调用。");
            continue;
        };

        let session_id = format!("tv-demo-turn-{}", idx + 1);
        let session = create_agent_session(Some(&session_id), Some("tv_demo"));
        let result = Runner::run_agent(
            AgentRef::Instance(Box::new(agent)),
            json!({ "query": query }),
            Some(session),
        )
        .await;

        let elapsed = t0.elapsed().as_millis();
        if let Some(val) = result.get_value() {
            println!("  [输出] ({elapsed} ms): {}", val.get("output").unwrap_or(val));
        } else if let Some(err) = result.get_error() {
            println!("  [错误] ({elapsed} ms): {err}");
        }
    }

    println!("\n最终电视 Mock 状态: {:?}", tv_state.lock().unwrap());
    Ok(())
}
