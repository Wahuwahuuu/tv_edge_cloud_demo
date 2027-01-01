// Dialogue, voice and the operator's trace share the active model selection.
import {state, library, firstScreen, onPlayer, broadcast, subscribe, askAgent, readModel,
  findCities, selectCity, readEvents, requestComparison} from './api.js';
import {$, $$, screen, btn, bridge, keepMessage, message, problem} from './ui.js';
import {drawer, closeDrawer, showDrawer, backDrawer} from './drawer.js';
import {activeFilm} from './browse.js';
import {meter, wakeControls} from './player.js';
import {cancelDigits} from './remote.js';
import {icon} from './icons.js';
import {esc, clock, genreLabel} from './programmes.js';
import {mountWeather} from './weather.js';

const input = $('command');
export let modelName = '', processing = false;
let listening = false;
export const modes = {pure:'纯模型', guarded:'模型 + 规则'};
let assistantMode = 'pure', assistantScope = 'auto', comparing = '', connected = false, loadingModel = false;
let followWeather = '';

// Offer manual controls based on the failed tool and current device only.
// The viewer must choose. Clicks are separate remote events, not model successes.
function manualChoices(trace) {
  if (state.power!=='ON' || trace.result!=='blocked' || !trace.plan) return;
  const {功能:feature,操作:action} = trace.plan;
  const buttons = [];
  let genres = false;
  if (feature==='频道' || feature==='直播') {
    buttons.push(btn('channels','手动选台','list'));
  } else if (action==='定时关机' || action==='取消定时关机') {
    buttons.push(btn('timer','手动设置定时','timer'));
  } else if (feature==='播放' && library.length) {
    if (onPlayer() && state.playing.paused && !broadcast()) {
      buttons.push(`<button data-resume-serial="${state.playing.serial}">${icon('play')}继续播放</button>`);
      buttons.push(`<button data-page="library">${icon('reel')}打开片库</button>`);
    } else if (action==='播放' && trace.stage==='arguments') {
      genres = true;
      for (const g of new Set(library.map(item=>item.genre))) {
        buttons.push(`<button data-play-genre="${esc(g)}" aria-label="随机播放${esc(genreLabel(g))}">${icon('play')}<span>${esc(genreLabel(g))}</span></button>`);
      }
    }
  }
  if (!buttons.length) return;
  keepMessage();
  $('playChoices').querySelector('p').textContent = genres ? '可以重新输入片名，或选个分类随机播放' : '可以重新输入，或手动操作';
  $('choiceGrid').classList.toggle('manualKeys',!genres);
  $('choiceGrid').innerHTML = buttons.join('');
  $('playChoices').hidden = false;
  $('choiceGrid').scrollTop = 0;
}
export function dismissChoices() {
  if (!$('playChoices').hidden) message('');
}
input.addEventListener('input',dismissChoices);

function assistantReply(trace) {
  if (trace.stage!=='arguments' || !trace.plan) return trace.reply;
  const {功能:feature,操作:action,参数:value} = trace.plan;
  const arg = value && value.length<=24 ? '「'+value+'」' : '';
  if (action==='定时关机') return '未设置定时 · 助手给出的时长'+arg+'无效';
  if (feature==='频道') return '未执行 · 无法匹配助手给出的频道'+arg;
  if (feature==='播放' && action==='播放' && arg) return '未播放 · 无法按片名或分类匹配'+arg;
  return trace.reply;
}
export function refreshModes() {
  const busy = processing || !!comparing || listening;
  $$('[data-mode]').forEach(el=>{
    el.setAttribute('aria-pressed',String(el.dataset.mode===assistantMode));
    el.disabled = busy;
  });
  $$('.modeHelp').forEach(el=>{
    el.textContent = assistantMode==='pure' ? '模型直接选择操作，可能误操作模拟电视。' :
      '规则筛选工具，并在执行前审核模型的选择。';
  });
  $$('[data-compare]').forEach(el=>{ el.disabled = busy; });
  $$('[data-scope]').forEach(el=>{
    el.setAttribute('aria-pressed',String(el.dataset.scope===assistantScope));
    el.disabled = busy;
  });
  const dev = $('devStatus');
  if (dev) dev.textContent = (modelName || '本机模型') + (connected ? ' · 已连接' : loadingModel ? ' · 正在加载' : ' · 离线');
  if (!processing && !listening) input.placeholder = followWeather ? `继续问${followWeather}的天气，或换个话题` :
    assistantScope==='auto' ? '想看什么，或是想问点什么？' : '给电视下指令';
}
function selectMode(mode) {
  if (processing || comparing || listening || !modes[mode] || mode===assistantMode) return;
  assistantMode = mode;
  refreshModes();
}
export function assistant(show, city='') {
  if (!show && listening) return;
  followWeather = show && state?.profile?.history!=='none' ? city : '';
  refreshModes();
  if (show) { cancelDigits(); closeDrawer(); }
  $('dock').hidden = !show;
  screen.classList.toggle('asking',show);
  if (show) input.focus({preventScroll:true});
  else { dismissChoices(); input.blur(); }
  wakeControls();
}
refreshModes();

async function ask(text, weatherId) {
  text = text.trim();
  // The input is mounted before the first library and screen arrive. Never
  // pair a just-submitted command with the blank focus from that interval.
  if (!state) await firstScreen;
  if (!state) return message('电视服务尚未连接，请稍后重试');
  if (!text || processing || comparing) return;
  const mode = assistantMode, weatherFollowup = !!followWeather;
  followWeather = '';
  processing = true;
  refreshModes();
  input.value = '';
  input.placeholder = '正在理解…';
  $('send').disabled = true;
  $('talk').classList.add('busy');
  input.blur();
  wakeControls();
  message(text, weatherId ? '正在查询天气' : '正在理解', false, 0);
  try {
    const data = await askAgent({
      text, mode, scope:assistantScope, weather_id:weatherId, weather_followup:weatherFollowup
    },()=>activeFilm()?.id || '');
    const tr = data.trace;
    if (tr.tool?.name === 'settings' && data.ok) showDrawer('settings');
    if (['set_volume','set_brightness','mute'].includes(tr.tool?.name) && data.ok) meter(tr.tool.name);
    if (tr.result === 'offline') {
      // Preserve an unsent command, but never run it automatically on reconnect.
      if (!input.value) input.value = text;
      refreshModel();
    }
    const reply = assistantReply(tr);
    if (tr.info?.kind==='weather' && (tr.info.choose_city || tr.info.forecast) && data.ok && !drawer) {
      message('');
      assistant(false);
      return showDrawer('weather',{weatherTrace:tr});
    }
    const unverified = tr.info?.kind==='chat' && tr.route?.intent!=='问候' && tr.route?.topic!=='身份' && data.ok;
    message(reply, unverified ? '未联网核实 · '+text : text, !data.ok,
      tr.info ? Math.min(15000,4500+reply.length*110) : reply.length>21 ? 5700 : 3200);
    assistant(tr.result === 'ask' || !data.ok);
    manualChoices(tr);
  } catch (e) { problem(e); }
  finally {
    processing = false;
    refreshModes();
    if (drawer==='records') showDrawer('records');
    $('send').disabled = false;
    $('talk').classList.remove('busy');
    wakeControls();
  }
}
$('talk').onsubmit = e => { e.preventDefault(); ask(input.value); };
input.onfocus = input.onblur = wakeControls;

export function assistantButton(el) {
  const d = el.dataset;
  if (d.followWeather) return assistant(true,d.followWeather);
  if (d.scope) {
    assistantScope = d.scope;
    refreshModes();
    return;
  }
  if (d.mode) return selectMode(d.mode);
  if (d.compare) return compareTurn(el);
}

export function mountWeatherPanel(content,{weatherTrace}) {
  let choosing = false;
  mountWeather(content,weatherTrace,state.weather_city,findCities,async (id,save)=>{
    if (choosing || processing) return;
    choosing = true;
    try {
      if (save) await selectCity(id);
      if (drawer!=='weather') return;
      if (!weatherTrace) return backDrawer();
      closeDrawer();
      return ask(weatherTrace.query,id);
    } catch (e) { problem(e); }
    finally { choosing = false; }
  });
}

function ruleHint(info) {
  if (info.read_only) return '只开放查询工具';
  if (info.kind==='unknown') return '让模型选择工具，再审核动作';
  const target = {set_volume:'音量',set_brightness:'亮度'}[info.tool];
  if (target && info.kind==='explicit') {
    const {level,delta} = info.args;
    if (level!=null) return target + '设为 ' + level;
    if (delta!=null) return target + (delta>0?'增加 ':'降低 ') + Math.abs(delta);
  }
  return info.reason || {implicit:'隐含调节',direction:'只指定方向',explicit:'明确操作',
    confirmed:'已确认',clarify:'信息不足'}[info.kind] || '未识别出明确操作';
}
function auditHint(entry) {
  if (!entry.tool) return '没有可执行的动作，审核不影响结果';
  if (entry.stage==='rules') return '审核会拦下这个动作';
  if (entry.result==='blocked') return '副本中的电视也无法执行';
  if (['ask','hold','status'].includes(entry.tool.name)) return '这次操作无需写入电视';
  return entry.review_enabled ? '审核通过 · 仅在副本执行' : '仅在副本执行';
}
function traceReply(entry) {
  const {changes,tool} = entry;
  if (changes.playing?.[1].mode==='broadcast' &&
      ['switch_channel','step_channel','play_live','return_channel'].includes(tool?.name)) {
    const channel = entry.reception?.channel || changes.channel?.[1] || entry.initial?.channel;
    if (entry.preview) return '将选中'+channel+' · 副本不连接直播信号';
    if (entry.reception) return '已选中'+channel;
  }
  const field = {set_volume:'volume',set_brightness:'brightness'}[tool?.name];
  if (field && changes[field]) return (field==='volume'?'音量':'亮度') + ' ' + changes[field].join(' → ');
  return assistantReply(entry);
}
const receiptLabels = {
  answer:'已回答 · 只读', weather_unavailable:'天气暂不可用',
  success:'工具执行成功', ask:'等待回答', hold:'已保持原状', invalid_format:'模型输出格式错误',
  invalid_arguments:'工具参数错误', offline:'模型未连接', stale:'电视状态已变化',
  review_blocked:'审核拦截', unavailable:'当前状态无法执行', unsupported:'设备不支持',
  connecting:'等待直播信号', opening:'等待播放器出画', buffering:'缓冲中', external:'需要在央视频收看',
  needs_confirmation:'等待手动播放', network_offline:'电视网络已关闭', playing:'播放器已出画',
  signal_failed:'直播信号失败', media_failed:'影片播放失败'
};
function receiptText(result,resolution) {
  return [receiptLabels[result.code] || result.code,resolution].filter(Boolean).join(' · ');
}
function inputDetails(e) {
  if (!e.profile || e.kind==='audit') return '';
  if (e.info?.reply_prompt) {
    return `<details data-input><summary>生成回答时的输入</summary>
      <pre>系统提示词\n${esc(e.info.reply_prompt)}\n\n用户原话\n${esc(e.query)}</pre></details>`;
  }
  const history = e.input_history.map(m=>(m.role==='user'?'上句原话':'助手追问')+'　'+m.content);
  const lines = [...(history.length?history:['本轮未带上文']),e.observation,'用户：'+e.query];
  return `<details data-input><summary>${e.result==='offline'?'待发送的输入':'本轮输入'}</summary>
    <pre>${esc(lines.join('\n'))}</pre></details>`;
}
function traceDetail(entry) {
  const {comparison, replan, ...e} = entry;
  const replay = e.kind==='audit';
  const label = replay ? (e.review_enabled?'加入审核':'跳过审核') :
    e.source==='remote' ? '遥控器' : e.source==='timer' ? '定时关机' : e.info ? '只读问答' : modes[e.mode];
  const stage = {format:'输出格式',arguments:'工具参数',rules:'规则审核',device:'电视设备',state:'状态变化',connection:'模型连接',information:'问答'};
  const rejected = ['blocked','invalid','stale','offline'].includes(e.result);
  const name = e.tool?.name;
  const command = name && name+'('+Object.entries(e.tool.args)
    .map(([key,value])=>key+'='+JSON.stringify(value)).join(', ')+')';
  const toolLabel = rejected ? '候选工具' : e.preview ? '副本工具' : '调用工具';
  const reply = traceReply(e);
  const source = replay ? '原动作 · 0 次新推理' : e.preview ? '重新推理 · 副本' : '现场';
  return `<div class="traceProfile" data-variant="${esc(e.mode)}">
    <div class="traceLabel"><b>${esc(label)}</b><small>${source}${e.ms!=null?' · '+e.ms+' ms':''}${e.attempts?' · 两次推理':''}</small></div>
    ${e.route ? `<p class="proposal">${e.route.selected?'手动选定':'模型分流'}　${[e.route.selected,e.route.intent,e.route.subject,e.route.topic].filter(Boolean).map(esc).join(' → ')} · ${e.route.ms} ms</p>`:''}
    ${e.prefilter ? `<p class="ruleHint">规则预判　${esc(ruleHint(e.prefilter))}</p>` : ''}
    ${e.plan && !replay ? `<p class="proposal">模型选择　${[e.plan.功能,e.plan.操作,e.plan.参数].filter(Boolean).map(esc).join(' · ')}</p>` : ''}
    ${command && !replay ? `<p class="proposal">${toolLabel}　<code>${esc(command)}</code></p>` : ''}
    ${!replay && e.mode==='guarded' && name==='switch_channel' && e.stage==='device' ?
      '<p class="ruleHint">换台审核　原话与本机频道匹配</p>' : ''}
    ${replay ? `<p class="proposal">${auditHint(e)}</p>` : ''}
    <p class="${rejected?'rejected':''}">${rejected?esc(stage[e.stage])+' · ':''}${esc(reply)}</p>
    ${e.receipt && !e.preview ? `<p class="proposal" data-receipt-serial="${e.changes.playing?.[1].serial ?? ''}">${esc(receiptText(e.receipt,e.reception?.resolution))}</p>` : ''}
    ${inputDetails(e)}
    <details><summary>查看详情</summary><pre data-trace>${esc(JSON.stringify(e,null,2))}</pre></details>
  </div>`;
}
function traceRows(events) {
  const compare = (entry, kind, title) => {
    const result = kind==='audit' ? entry.comparison : entry.replan;
    if (result) return traceDetail(result);
    return `<button class="compare" data-kind="${kind}" data-compare="${esc(entry.comparison_id)}">${title}</button>`;
  };
  return `<p class="fine">${esc(modelName)} · 最近 20 次操作</p>` +
    (events.some(e=>e.comparison_id) ? `<details class="notes"><summary>两种对比有什么区别？</summary>
      <p>同句对比只切换审核。换模式重跑会重新询问模型。两者都在副本中执行。</p></details>` : '') +
    (events.length ? events.map(e=>`<article class="trace"><small>${clock(e.at)}</small>
      ${e.query ? `<p class="utterance">“${esc(e.query)}”</p>`:''}
      ${traceDetail(e)}
      ${e.comparison_id ? compare(e,'audit','同句对比 · '+(e.mode==='pure'?'加入审核':'跳过审核')) +
        compare(e,'replan','换模式重跑 · '+modes[e.mode==='pure'?'guarded':'pure']) : ''}
    </article>`).join('') : '<p class="fine">尚无操作记录</p>');
}
async function compareTurn(el) {
  if (comparing || processing || listening) return;
  comparing = el.dataset.compare;
  const kind = el.dataset.kind;
  el.textContent = '正在对比…';
  refreshModes();
  try {
    const {comparison} = await requestComparison(comparing,kind);
    // A comparison only updates this record. Never send its state to the player.
    const slot = $$('[data-compare]').find(b=>b.dataset.compare===comparing && b.dataset.kind===kind);
    if (slot && comparison.result==='offline') {
      slot.textContent = '本机模型未连接 · 重试';
    } else if (slot) {
      slot.insertAdjacentHTML('afterend',traceDetail(comparison));
      const result = slot.nextElementSibling;
      slot.remove();
      result.querySelector('summary').focus({preventScroll:true});
      result.scrollIntoView({block:'nearest'});
    }
  } catch (e) {
    el.textContent = e.message + ' · 重试';
  } finally {
    comparing = '';
    refreshModes();
  }
}

export async function mountRecords(content) {
  content.innerHTML = '<p class="fine">读取中…</p>';
  try {
    const events = await readEvents();
    if (drawer === 'records') {
      content.innerHTML = traceRows(events);
      refreshModes();
    }
  } catch (e) { problem(e); }
}

subscribe('receipt',data=>{
  if (drawer!=='records') return;
  const label = document.querySelector(`[data-receipt-serial="${data.serial}"]`);
  if (!label) return;
  label.textContent = receiptText(data.receipt, data.resolution);
  // A viewer may already be reading the details when the first frame arrives.
  // Patch the two fields in place to keep the drawer open and preserve focus.
  const detail = label.closest('.traceProfile').querySelector('[data-trace]');
  detail.textContent = JSON.stringify({...JSON.parse(detail.textContent),
    receipt:data.receipt, reception:data.reception},null,2);
});

let recognizer;
function speechUpdate(status, text = '') {
  listening = status==='listening' || status==='partial';
  refreshModes();
  $('talk').classList.toggle('recording',listening);
  if (listening) input.placeholder = '请说话…';
  if (status==='error') {
    message(text || '本机语音不可用，请直接输入指令','',true);
    input.focus();
  } else if (status==='partial') input.value = text;
  else if (status==='final' && text) {
    input.value = text;
    ask(text);
  }
  wakeControls();
}
window.tvSpeech = speechUpdate;
export async function voice() {
  if (processing || comparing) return;
  if (bridge) return bridge.postMessage(listening ? 'stopVoice' : 'voice');
  if (listening) return recognizer?.stop();
  const ASR = window.SpeechRecognition || window.webkitSpeechRecognition;
  try {
    if (ASR?.available && 'processLocally' in ASR.prototype &&
        await ASR.available({langs:['zh-CN'],processLocally:true})==='available') {
      recognizer = new ASR();
      recognizer.processLocally = true;
      recognizer.lang = 'zh-CN';
      recognizer.onresult = e=>speechUpdate('final',e.results[0][0].transcript);
      recognizer.onerror = ()=>speechUpdate('error','未能听清，请直接输入');
      recognizer.onend = ()=>{ if (listening) speechUpdate('end'); };
      recognizer.start();
      speechUpdate('listening');
      return;
    }
  } catch { /* Never try a network-based recognizer. */ }
  speechUpdate('error', '此窗口暂时无法使用本地中文听写，请用键盘输入。');
}

let checkingModel = false;
async function refreshModel() {
  if (checkingModel) return;
  checkingModel = true;
  let online = false;
  try {
    const info = await readModel();
    modelName = info.model;
    online = info.online;
    loadingModel = info.loading;
  } catch { loadingModel = false; }
  finally { checkingModel = false; }
  const status = $('modelStatus');
  status.classList.toggle('ready',online);
  status.querySelector('b').textContent = online ? '电视助手' : loadingModel ? '正在准备助手' : '助手未连接';
  status.dataset.short = online ? '助手' : loadingModel ? '准备中' : '离线';
  connected = online;
  refreshModes();
}

subscribe('library',info=>{ modelName = info.model; });
subscribe('connected',refreshModel);
export function tickAssistant() {
  if (loadingModel) refreshModel();
}
setInterval(refreshModel,5500);
