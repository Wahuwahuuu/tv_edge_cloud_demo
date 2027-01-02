// Dialogue, voice and the operator’s trace share the server-selected strategy.
import {state, library, firstScreen, onPlayer, broadcast, subscribe, askAgent, readModel,
  findCities, selectCity, readEvents} from './api.js';
import {$, $$, screen, btn, bridge, keepMessage, message, problem, surface, visible} from './ui.js';
import {drawer, closeDrawer, showDrawer, backDrawer} from './drawer.js';
import {activeFilm} from './browse.js';
import {meter, wakeControls} from './player.js';
import {cancelDigits} from './remote.js';
import {icon} from './icons.js';
import {esc, clock} from './programmes.js';
import {mountWeather} from './weather.js';
import {libraryChoices} from './library_picker.js';

const input = $('command');
export let modelName = '', processing = false;
let listening = false;
let connected = false, loadingModel = false;
let followWeather = '', beforeDock;

// Offer manual controls based on the failed tool and current device only.
// The viewer must choose. Clicks are separate remote events, not model successes.
function manualChoices(trace) {
  if (state.power!=='ON' || trace.result!=='blocked' || !trace.plan) return;
  const {功能:feature,操作:action} = trace.plan;
  const buttons = [];
  if (feature==='频道' || feature==='直播') {
    buttons.push(btn('channels','手动选台','list'));
  } else if (action==='定时关机' || action==='取消定时关机') {
    buttons.push(btn('timer','手动设置定时','timer'));
  } else if (feature==='播放' && library.length) {
    if (onPlayer() && state.playing.paused && !broadcast()) {
      buttons.push(`<button data-resume-serial="${state.playing.serial}">${icon('play')}继续播放</button>`);
      buttons.push(`<button data-page="library">${icon('reel')}打开片库</button>`);
    }
  }
  if (!buttons.length) return;
  keepMessage();
  $('playChoices').querySelector('p').textContent = '也可以手动操作';
  $('choiceGrid').innerHTML = buttons.join('');
  $('playChoices').hidden = false;
  $('choiceGrid').scrollTop = 0;
}
export function dismissChoices() {
  if (!$('playChoices').hidden) message('');
}
input.addEventListener('input',dismissChoices);

function assistantReply(trace) {
  const {功能:feature,操作:action,参数:value} = trace.plan || {};
  const arg = typeof value==='string' && value.length && value.length<=32 ? '「'+value+'」' : '';
  if (trace.result==='invalid') return '没听明白，请换个说法。';
  if (trace.result==='stale') return '电视画面刚刚变了，请再说一遍。';
  if (trace.result==='offline') return '电视助手暂时没连上，稍后再试试。';
  if (trace.result!=='blocked') return trace.reply;
  const reason = trace.reply.replace(/^未执行 · /,'');
  if (trace.stage==='arguments') {
    if (action==='定时关机') return '想在多少分钟后关机？可以设置 1 到 720 分钟。';
    if (feature==='频道') return arg ? '没有找到'+arg+'这个频道。' : '想看哪个频道？';
    if (feature==='播放' && action==='播放' && arg) {
      if (reason.startsWith('找到多部')) return reason;
      return '片库里没找到'+arg+'。';
    }
    return '没听明白，请换个说法。';
  }
  return reason;
}
export function refreshAssistant() {
  const busy = processing || listening;
  $$('[data-profile="strategy"]').forEach(el=>{ el.disabled = busy; });
  const dev = $('devStatus');
  if (dev) {
    dev.textContent = (modelName || '本机模型') + (connected ? ' · 已连接' : loadingModel ? ' · 正在加载' : ' · 离线');
    dev.classList.toggle('ready',connected);
  }
  if (!processing && !listening) input.placeholder = followWeather ? `继续问${followWeather}的天气，或换个话题` :
    '想看什么，或是想问点什么？';
}
export function assistant(show, city='') {
  if (!show && listening) return;
  followWeather = show && state?.profile?.history!=='none' ? city : '';
  refreshAssistant();
  if (show) { cancelDigits(); closeDrawer(); }
  if (show && !visible($('dock'))) beforeDock = document.activeElement;
  surface($('dock'),show);
  screen.classList.toggle('asking',show);
  if (show) input.focus({preventScroll:true});
  else {
    dismissChoices();
    if (beforeDock?.isConnected && !drawer && !beforeDock.closest('[hidden],[inert]') &&
        (document.activeElement===document.body || $('dock').contains(document.activeElement))) {
      beforeDock.focus({preventScroll:true});
    }
    beforeDock = null;
  }
  wakeControls();
}
refreshAssistant();

async function ask(text, weatherId) {
  text = text.trim();
  // The input is mounted before the first library and screen arrive. Never
  // pair a just-submitted command with the blank focus from that interval.
  if (!state) await firstScreen;
  if (!state) return message('电视服务尚未连接，请稍后重试');
  if (!text || processing) return;
  const weatherFollowup = !!followWeather;
  followWeather = '';
  processing = true;
  refreshAssistant();
  input.value = '';
  input.placeholder = '正在理解…';
  $('send').disabled = true;
  $('talk').classList.add('busy');
  input.blur();
  wakeControls();
  message(text, weatherId ? '正在查询天气' : '正在理解', false, 0);
  try {
    const turn = {text};
    if (weatherId !== undefined) turn.weather_id = weatherId;
    else if (weatherFollowup) turn.weather_followup = true;
    const data = await askAgent(turn,()=>activeFilm()?.id || '');
    const tr = data.trace;
    if (tr.tool?.name === 'settings' && data.ok) showDrawer('settings');
    if (['set_volume','set_brightness','mute'].includes(tr.tool?.name) && data.ok) meter(tr.tool.name);
    if (tr.result === 'offline') {
      // Preserve an unsent command, but never run it automatically on reconnect.
      if (!input.value) input.value = text;
      refreshModel();
    }
    const reply = assistantReply(tr);
    if (data.ok && tr.tool?.name==='search_library' && tr.matches?.length && !drawer && state.power==='ON') {
      const choices = libraryChoices(tr);
      if (choices.ids.length) {
        message('');
        assistant(false);
        return showDrawer('picker',{data:choices});
      }
    }
    if (tr.info?.kind==='weather' && (tr.info.choose_city || tr.info.forecast) && data.ok && !drawer) {
      message('');
      assistant(false);
      return showDrawer('weather',{data:tr});
    }
    const fact = tr.info?.kind==='chat' && tr.route?.intent==='知识' && tr.route?.topic==='其他';
    const detail = fact ? '仅供参考，未联网核实' : tr.info?.kind==='chat' ? '' : text;
    message(reply, detail, !data.ok,
      tr.info || tr.matches ? Math.min(15000,4500+reply.length*110) : reply.length>21 ? 5700 : 3200);
    assistant(tr.result === 'ask' || !data.ok);
    manualChoices(tr);
  } catch (e) { problem(e); }
  finally {
    processing = false;
    refreshAssistant();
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

}

export function mountWeatherPanel(content,{data:weatherTrace}) {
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

function traceReply(entry) {
  const {changes,tool} = entry;
  if (changes.playing?.[1].mode==='broadcast' &&
      ['switch_channel','step_channel','play_live','return_channel'].includes(tool?.name)) {
    const channel = entry.reception?.channel || changes.channel?.[1] || entry.initial?.channel;
    if (entry.reception) return '已选中'+channel;
  }
  const field = {set_volume:'volume',set_brightness:'brightness'}[tool?.name];
  if (field && changes[field]) return (field==='volume'?'音量':'亮度') + ' ' + changes[field].join(' → ');
  return entry.reply;
}
const receiptLabels = {
  answer:'已回答 · 只读', weather_unavailable:'天气暂不可用',
  success:'工具执行成功', ask:'等待回答', hold:'已保持原状', invalid_format:'模型输出格式错误',
  invalid_arguments:'工具参数错误', offline:'模型未连接', stale:'电视状态已变化',
  unavailable:'当前状态无法执行', unsupported:'设备不支持',
  connecting:'等待直播信号', opening:'等待播放器出画', buffering:'缓冲中', external:'需要在央视频收看',
  needs_confirmation:'等待手动播放', network_offline:'电视网络已关闭', playing:'播放器已出画',
  signal_failed:'直播信号失败', media_failed:'影片播放失败'
};
function receiptText(result,resolution) {
  return [receiptLabels[result.code] || result.code,resolution].filter(Boolean).join(' · ');
}
function inputDetails(e) {
  if (!e.inference?.length) return '';
  return `<details data-input><summary>本轮实际模型输入</summary>${e.inference.map((call,index)=>
    `<p class="proposal">${index+1} · ${esc(call.step)} · ${esc(call.ms)} ms</p>
     <pre>${esc(call.messages.map(m=>m.role+'\n'+m.content).join('\n\n'))}</pre>`).join('')}</details>`;
}
function traceDetail(e) {
  const label = e.source==='remote' ? '遥控器' : e.source==='timer' ? '定时关机' : ({app:'默认助手',raw:'原始模型'}[e.strategy] || e.strategy);
  const stage = {format:'输出格式',arguments:'工具参数',device:'电视设备',state:'状态变化',connection:'模型连接',information:'问答'};
  const rejected = ['blocked','invalid','stale','offline'].includes(e.result);
  const name = e.tool?.name;
  const command = name && name+'('+Object.entries(e.tool.args || {})
    .map(([key,value])=>key+'='+JSON.stringify(value)).join(', ')+')';
  const toolLabel = rejected ? '候选工具' : '调用工具';
  const reply = traceReply(e);
  return `<div class="traceProfile">
    <div class="traceLabel"><b>${esc(label)}</b><small>${e.ms!=null?e.ms+' ms':''}</small></div>
    ${e.strategy ? `<p class="proposal">${esc(e.strategy)} · ${esc(e.protocol)} · ${e.model_calls} 次推理</p>` : ''}
    ${e.route ? `<p class="proposal">${e.route.selected?'手动选定':'模型分流'}　${[e.route.selected,e.route.intent,e.route.subject,e.route.topic].filter(Boolean).map(esc).join(' → ')} · ${e.route.ms} ms</p>`:''}
    ${e.series_decisions?.length ? `<p class="proposal">片库判断　${e.series_decisions.map(step=>Object.values(step).map(esc).join(' · ')).join(' → ')} · ${e.series_ms} ms</p>` : ''}
    ${e.plan ? `<p class="proposal">模型选择　${esc(JSON.stringify(e.plan))}</p>` : ''}
    ${command ? `<p class="proposal">${toolLabel}　<code>${esc(command)}</code></p>` : ''}
    <p class="${rejected?'rejected':''}">${rejected?esc(stage[e.stage])+' · ':''}${esc(reply)}</p>
    ${e.receipt ? `<p class="proposal" data-receipt-serial="${e.changes.playing?.[1].serial ?? ''}">${esc(receiptText(e.receipt,e.reception?.resolution))}</p>` : ''}
    ${inputDetails(e)}
    <details><summary>查看详情</summary><pre data-trace>${esc(JSON.stringify(e,null,2))}</pre></details>
  </div>`;
}
function traceRows(events) {
  return `<p class="fine">${esc(modelName)} · 最近 20 次操作</p>` +
    (events.length ? events.map(e=>`<article class="trace"><small>${clock(e.at)}</small>
      ${e.query ? `<p class="utterance">“${esc(e.query)}”</p>`:''}
      ${traceDetail(e)}
    </article>`).join('') : '<p class="fine">尚无操作记录</p>');
}

export async function mountRecords(content) {
  content.innerHTML = '<p class="fine">读取中…</p>';
  try {
    const events = await readEvents();
    if (drawer === 'records') content.innerHTML = traceRows(events);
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
  refreshAssistant();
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
  if (processing) return;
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
  connected = online;
  refreshAssistant();
}

subscribe('library',info=>{ modelName = info.model; });
subscribe('connected',refreshModel);
export function tickAssistant() {
  if (loadingModel) refreshModel();
}
setInterval(refreshModel,5500);
