import {icon} from './icons.js';

const $ = id => document.getElementById(id);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const screen = $('screen'), video = $('video'), input = $('command');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const pad = n => String(n).padStart(2, '0');
const clock = epoch => {
  const date = new Date(epoch * 1000);
  return pad(date.getHours()) + ':' + pad(date.getMinutes());
};
const timecode = t => {
  const s = Math.floor(Math.max(0, t || 0));
  return (s >= 3600 ? Math.floor(s/3600) + ':' : '') + pad(Math.floor(s/60)%60) + ':' + pad(s%60);
};
const duration = seconds => {
  const s = Math.round(seconds);
  return s ? (s >= 60 ? Math.floor(s/60) + ' 分 ' : '') + (s%60 ? s%60 + ' 秒' : '') : '';
};
const now = () => Date.now()/1000;
let state, library = [], films = new Map(), featured = [], featureIndex = 0;
let drawer = '', lastFocus, lastBrowse = 'home', genre = '', myTab = 'favorites', search = '';
let browseOffset = 0, railOffset = 0, selectedFilm = '';
let modelName = '', processing = false, listening = false, reconnecting = false;
const modes = {pure:'纯模型', guarded:'模型 + 规则'};
let assistantMode = 'pure', comparing = '', connected = false;
let idleTimer, feedbackTimer, meterTimer, typed = '', digitTimer, dragging = false;
let commands = Promise.resolve(), playbackRequest = 0, mutedByBrowser = false;
const activeFilm = () => {
  if (state?.playing?.id) return films.get(state.playing.id);
  if (state?.page === 'home') return featured[featureIndex];
  const list = $$('#browse [data-film]');
  const current = list.find(el=>el.dataset.film === selectedFilm);
  if (current) return films.get(current.dataset.film);
  if (list.length === 1) return films.get(list[0].dataset.film);
};
const onPlayer = () => state?.page === 'player' && state?.power === 'ON';
const btn = (key, label, glyph = '') => `<button class="entry" data-ui="${key}">${icon(glyph)}${label}</button>`;
const paint = (node, glyph) => { node.innerHTML = icon(glyph); };
$$('[data-icon]').forEach(el => paint(el, el.dataset.icon));

async function api(endpoint, body, keepalive = false) {
  const options = body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body), keepalive
  };
  const res = await fetch('/api/' + endpoint, options);
  if (!res.ok && !res.headers.get('content-type')?.includes('application/json')) throw Error('电视服务暂时不可用');
  const data = await res.json();
  if (!res.ok) throw Error(data.error || '操作没有完成');
  return data;
}
function message(text, detail = '', error = false, ms = 3100) {
  clearTimeout(feedbackTimer);
  const box = $('feedback');
  box.innerHTML = (detail ? `<small>${esc(detail)}</small>` : '') + esc(text);
  box.hidden = !text;
  box.classList.toggle('bad', error);
  if (ms) feedbackTimer = setTimeout(() => { box.hidden = true; }, ms);
}
function problem(error) {
  message(error instanceof TypeError ? '电视服务已断开，正在重新连接' : error.message, '', true);
}
function modePicker() {
  return `<div class="modePicker" role="group" aria-label="助手模式">${Object.entries(modes).map(([key,label])=>
    `<button data-mode="${key}" aria-pressed="${assistantMode===key}" ${processing || comparing || listening ? 'disabled' : ''}
      title="${key==='pure'?'本机模型直接选工具，只检查格式和参数':'本机模型配合原话规则与写前审核'}">${label}</button>`).join('')}</div>`;
}
function modePanel() {
  return `<section class="modePanel">${modePicker()}<p class="fine modeHelp"></p></section>`;
}
function refreshModes() {
  const busy = processing || !!comparing || listening;
  $$('[data-mode]').forEach(el=>{
    el.setAttribute('aria-pressed',String(el.dataset.mode===assistantMode));
    el.disabled = busy;
  });
  $$('.modeHelp').forEach(el=>{
    el.textContent = assistantMode==='pure' ? '模型直接选工具，只检查格式与参数，可能误操作模拟电视。' :
      '规则先筛选工具，再核对模型提出的动作。部分明确请求会推理两次。';
  });
  $$('[data-compare]').forEach(el=>{ el.disabled = busy; });
  const status = $('modelStatus');
  status.dataset.short = connected ? modes[assistantMode] : '离线';
  status.setAttribute('aria-label',status.textContent + '，' + modes[assistantMode] + '，查看操作记录与同句对比');
}
function selectMode(mode) {
  if (processing || comparing || listening || !modes[mode] || mode===assistantMode) return;
  assistantMode = mode;
  refreshModes();
  if (!drawer) {
    message('已切换到' + modes[mode], '', false, 1500);
    input.focus({preventScroll:true});
  }
}
$('dockModes').innerHTML = modePicker();
refreshModes();
function playhead() {
  if (state?.playing.mode !== 'vod' || video.readyState < 1 || !Number.isFinite(video.currentTime)) return;
  return {id:state.playing.id, serial:state.playing.serial, position:video.currentTime};
}
function savePosition() {
  const info = playhead();
  if (info) api('position', info, true).catch(() => {});
}
function remote(name, args = {}, notify = false) {
  commands = commands.then(async () => {
    const data = await api('remote', {name, args, playhead:playhead()});
    const old = state;
    accept(data.state);
    if (['set_volume','set_brightness','mute'].includes(name)) meter(name);
    else if (notify && data.reply) message(data.reply, '', false, 1900);
    if (old?.playing.serial !== state.playing.serial) wakeControls();
  }).catch(problem);
  return commands;
}
async function ask(text) {
  text = text.trim();
  if (!text || processing || comparing) return;
  const mode = assistantMode;
  processing = true;
  refreshModes();
  input.value = '';
  input.placeholder = '正在理解…';
  $('send').disabled = true;
  $('talk').classList.add('busy');
  input.blur();
  wakeControls();
  message(text, modes[mode] + ' · 正在理解', false, 0);
  await commands;
  try {
    const data = await api('agent', {text, mode, focus:activeFilm()?.id || '', playhead:playhead()});
    accept(data.state);
    const tr = data.trace;
    if (tr.tool?.name === 'settings' && data.ok) showDrawer('settings');
    if (['set_volume','set_brightness','mute'].includes(tr.tool?.name) && data.ok) meter(tr.tool.name);
    if (tr.result === 'offline') refreshModel();
    message(data.reply, text, !data.ok, data.reply.length > 21 ? 5700 : 3200);
    if (tr.result === 'ask') input.focus();
  } catch (e) { problem(e); }
  finally {
    processing = false;
    refreshModes();
    if (drawer==='records') showDrawer('records');
    $('send').disabled = false;
    $('talk').classList.remove('busy');
    input.placeholder = '想看什么？告诉电视助手';
    wakeControls();
  }
}
$('talk').onsubmit = e => { e.preventDefault(); ask(input.value); };

function art(item) {
  return item.cover ? `<img src="${esc(item.cover)}" alt="" draggable="false">` :
    `<video src="${esc(item.video)}#t=0.1" aria-hidden="true" preload="metadata" muted playsinline></video>`;
}
function bar(value) {
  return `<span class="bar"><i style="width:${Math.max(0, Math.min(100,value))}%"></i></span>`;
}
function card(item) {
  const progress = state.resume[item.id];
  const caption = progress ? '已看 ' + timecode(progress) : item.genre;
  const length = item.seconds > 0 ? `<span class="timeTag">${timecode(item.seconds)}</span>` : '';
  return `<button class="tile" data-film="${esc(item.id)}" aria-label="播放${esc(item.title)}">
    ${art(item)}<span class="tileInner">${length}
      <span class="tileTitle">${esc(item.title)}</span><span class="tileSub">${esc(caption)}</span>
      ${progress && item.seconds ? bar(100*progress/item.seconds) : ''}
    </span></button>`;
}
function channelCard(channel, details = false) {
  const item = films.get(channel.id);
  const later = films.get(channel.next);
  return `<button class="tile" data-channel="${esc(channel.name)}" aria-label="收看${esc(channel.name)}">
    ${art(item)}<span class="tileInner">
    <span class="channelTag">${esc(channel.name)}</span>
    <span class="tileTitle">${esc(item.title)}</span>
    ${details ? `<span class="tileSub">接下来 · ${esc(later.title)}</span>` : ''}
    <span class="bar"><i data-air="${channel.start}" data-len="${item.seconds}"></i></span>
    </span></button>`;
}
function favorite(item) {
  const saved = state.favorites.includes(item.id);
  return `<button class="basic ${saved?'saved':''}" aria-pressed="${saved}" data-ui="favorite">
          ${icon('heart')}${saved?'已收藏':'收藏'}</button>`;
}
function home() {
  const item = featured[featureIndex];
  if (!item) return empty('片库还没有影片', '在「片库」中添加本地影片即可开始播放。');
  const progress = state.resume[item.id];
  const metadata = [item.genre, item.tags.match(/\b(19|20)\d\d\b/)?.[0], duration(item.seconds)].filter(Boolean);
  const picks = featured.map((p,i)=>`<button data-hero="${i}" aria-label="推荐 ${esc(p.title)}" class="${i===featureIndex?'current':''}"></button>`).join('');
  return `<section class="hero" aria-label="精选影片">
    <div class="heroScene" ${item.cover?`style="background-image:url('${esc(item.cover)}')"`:''}></div>
    <div class="heroText">
      <div class="kicker">今日精选</div><h1>${esc(item.title)}</h1>
      <div class="meta">${metadata.map(esc).join('<i></i>')}</div>
      <p>${esc(item.synopsis)}</p><div class="actions">
      <button class="basic primary" data-film="${esc(item.id)}">${icon('play')}${progress?'继续播放':'立即播放'}</button>
      ${favorite(item)}</div>
    </div>
    <div class="steps">${picks}</div>
  </section>
  <section class="shelf">
    <div class="rowTitle"><h2>${icon(state.guide.length?'live':'tv')}${state.guide.length?'正在直播':'本地片库'}</h2>
    <button class="more" data-page="${state.guide.length?'guide':'library'}">${state.guide.length?'全部频道':'全部影片'}${icon('right')}</button></div>
    <div class="rail">${state.guide.length ? state.guide.map(ch=>channelCard(ch)).join('') : library.map(card).join('')}</div>
  </section>`;
}
function empty(title, detail) {
  return `<div class="empty"><h2>${esc(title)}</h2><p>${esc(detail)}</p></div>`;
}
function tabs(items, field, selected) {
  return `<div class="filters">${items.map(([k,label])=>`<button class="${selected===k?'current':''}" data-${field}="${esc(k)}">${esc(label)}</button>`).join('')}</div>`;
}
function renderSearch() {
  const normalize = s=>s.normalize('NFKC').replace(/\s+/g,'').toLowerCase();
  const q = normalize(search);
  const matches = library.filter(item=>normalize([item.title,item.genre,item.tags,item.synopsis].join(' ')).includes(q));
  const channels = state.guide.filter(ch=>normalize(ch.name).replace('cctv-','cctv').includes(q.replace('cctv-','cctv')) || ch.number===q);
  $('matches').innerHTML = `<div class="grid">${(q ? channels.map(ch=>channelCard(ch)).join('') : '') + matches.map(card).join('')}</div>` +
    (!matches.length && !channels.length ? empty('没有匹配的节目', '可以换个片名、频道名或类型再试。') : '');
}
function renderBrowse(focusSearch = false) {
  const root = $('browse'), page = state.page;
  let title, detail, content;
  if (page === 'player') return;
  if (page === 'home') {
    root.innerHTML = home();
  } else {
    if (page === 'guide') {
      title = '电视直播';
      detail = state.guide.length + ' 个本地模拟频道';
      content = state.guide.length ? `<div class="grid">${state.guide.map(ch=>channelCard(ch,true)).join('')}</div>` :
        empty('暂无频道','可先到片库点播本地视频。');
    } else if (page === 'library') {
      title = '片库';
      detail = library.length + ' 部影片 <button class="addFilm" data-ui="import">' + icon('plus') + '添加影片</button>';
      const genres = [['','全部'],...[...new Set(library.map(i=>i.genre))].map(g=>[g,g])];
      const list = library.filter(item=>!genre || genre===item.genre);
      content = tabs(genres,'genre',genre) + `<div class="grid">${list.map(card).join('')}</div>`;
    } else if (page === 'saved') {
      title = '我的'; detail = '';
      const fave = myTab === 'favorites';
      const ids = fave ? state.favorites : Object.keys(state.resume).reverse();
      content = tabs([['favorites','我的收藏'],['history','继续观看']], 'tab',myTab) +
        (ids.length ? `<div class="grid">${ids.map(k=>card(films.get(k))).join('')}</div>` :
          empty(fave?'还没有收藏':'还没有观看记录',fave?'点按爱心，就能在这里找到影片。':'看过的点播节目会在这里保留进度。'));
    } else {
      title = '搜索'; detail = '';
      content = `<label class="searchbox">${icon('search')}<input type="text" id="searchField" autocomplete="off" maxlength="100" value="${esc(search)}" aria-label="搜索片名或频道" placeholder="搜索片名、题材、频道"></label><div id="matches"></div>`;
    }
    root.innerHTML = `<section class="section"><div class="lead"><h2>${title}</h2><span>${detail}</span></div>${content}</section>`;
    if (page === 'search') {
      $('searchField').oninput = e => { search = e.target.value; renderSearch(); };
      renderSearch();
      if (focusSearch && !search) $('searchField').focus();
    }
  }
  tickBars();
}
function tickBars() {
  $$('[data-air]').forEach(el => {
    const pct = Math.max(0,Math.min(100,(now()-Number(el.dataset.air))*100/Number(el.dataset.len)));
    el.style.width = pct + '%';
  });
}

function accept(next, refresh = false) {
  if (state && next.rev < state.rev && !reconnecting) return;
  const prev = state;
  const pageChanged = prev?.page !== next.page;
  const sourceChanged = prev?.playing.id !== next.playing.id ||
    prev?.playing.serial !== next.playing.serial || prev?.channel !== next.channel;
  const favoritesChanged = JSON.stringify(prev?.favorites) !== JSON.stringify(next.favorites);
  const guideChanged = prev?.guide.length !== next.guide.length || prev?.guide.some((ch,i)=>ch.id !== next.guide[i]?.id);
  state = next;
  if (pageChanged && onPlayer()) {
    lastBrowse = prev?.page || 'home';
    browseOffset = $('browse').scrollTop;
    railOffset = document.querySelector('#browse .rail')?.scrollLeft || 0;
  }
  const returning = pageChanged && prev?.page==='player' && next.page===lastBrowse;
  if (pageChanged) {
    $('browse').scrollTop = 0;
    if (!returning && next.page === 'library') genre = '';
    if (!returning && next.page === 'saved') myTab = 'favorites';
    if (!onPlayer() && !returning) selectedFilm = '';
  }
  if (next.page==='search' && (pageChanged || prev?.keyword !== next.keyword)) search = next.keyword;
  screen.dataset.view = next.page;
  screen.classList.toggle('asleep', next.power !== 'ON');
  $('sleep').hidden = next.power === 'ON';
  if (next.power !== 'ON') closeDrawer();
  $('display').style.filter = next.brightness === 65 ? '' : 'brightness(' + (.35 + next.brightness/100) + ')';
  $$('nav button').forEach(b=>b.classList.toggle('current',b.dataset.page===next.page));
  paint($('net'), next.wifi_enabled ? 'wifi' : 'disconnected');
  $('cinema').hidden = !onPlayer();
  const rebuild = pageChanged || favoritesChanged || prev?.keyword !== next.keyword || refresh;
  if (rebuild) {
    renderBrowse(pageChanged);
    if (returning) {
      $('browse').scrollTop = browseOffset;
      const rail = document.querySelector('#browse .rail');
      if (rail) rail.scrollLeft = railOffset;
    }
  } else if (guideChanged && !onPlayer()) {
    const rail = document.querySelector('.rail');
    if (rail && next.page === 'home') {
      const pos = rail.scrollLeft;
      const active = document.activeElement?.dataset?.channel;
      rail.innerHTML = next.guide.map(c=>channelCard(c)).join('');
      rail.scrollLeft = pos;
      if (active) $$('[data-channel]',rail).find(b=>b.dataset.channel===active)?.focus({preventScroll:true});
      tickBars();
    } else if (next.page === 'guide') {
      const active = document.activeElement?.dataset?.channel;
      renderBrowse();
      if (active) $$('[data-channel]', $('browse')).find(b=>b.dataset.channel===active)?.focus({preventScroll:true});
    }
  }
  syncSound();
  if (onPlayer()) {
    if (sourceChanged || refresh) loadVideo();
    paint($('playToggle'),state.playing.paused?'play':'pause');
    const saved = state.favorites.includes(state.playing.id);
    $('playerHeart').classList.toggle('saved',saved);
    $('playerHeart').setAttribute('aria-pressed',String(saved));
    $('playerHeart').title = saved ? '取消收藏' : '收藏';
    paint($('playerHeart'),'heart');
  } else if (video.hasAttribute('src')) {
    ++playbackRequest;
    video.pause();
    video.removeAttribute('src');
    video.load();
    $('videoNotice').hidden = true;
  }
  if (drawer === 'settings' || drawer === 'remote') updateSettings();
  if (drawer === 'channels' && (guideChanged || prev?.channel !== next.channel)) showDrawer('channels');
  if (pageChanged || sourceChanged || prev?.power!==next.power) wakeControls();
}
function syncSound() {
  video.volume = state.volume / 100;
  video.muted = state.muted || mutedByBrowser;
  paint($('soundToggle'), video.muted || !state.volume ? 'mute' : 'sound');
  $$('input[data-setting]').forEach(el => {
    if (document.activeElement !== el) el.value = state[el.dataset.setting];
  });
}
function videoNote(text, action) {
  $('videoNotice').hidden = !text;
  $('videoNotice').innerHTML = action ? `<button data-ui="${action}">${icon('play')}${esc(text)}</button>` : esc(text);
}
function loadVideo() {
  const token = ++playbackRequest;
  const p = state.playing, item = films.get(p.id);
  if (!item) return videoNote('节目暂不可用');
  const isLive = p.mode === 'live';
  $('nowType').textContent = isLive ? state.channel + '  ·  模拟直播' : '片库  /  ' + item.genre;
  $('nowName').textContent = item.title;
  $('goLive').hidden = !isLive || !p.behind;
  videoNote('');
  const start = async () => {
    if (token !== playbackRequest) return;
    const pos = p.position + (p.paused ? 0 : Math.max(0, now() - state.time));
    if (Math.abs(video.currentTime - pos) > .22) video.currentTime = Math.min(pos, Math.max(0, video.duration-.05));
    if (p.paused) {
      video.pause();
      renderPosition();
      return;
    }
    try {
      await video.play();
    } catch (e) {
      if (token !== playbackRequest || e.name === 'AbortError') return;
      if (e.name === 'NotAllowedError') {
        mutedByBrowser = true;
        syncSound();
        try {
          await video.play();
          videoNote('点击开启声音', 'unlock');
        } catch { videoNote('点击开始播放', 'unlock'); }
      } else videoNote('视频无法播放，请检查媒体格式');
    }
  };
  if (video.getAttribute('src') !== item.video) {
    $('seek').max = item.seconds || 1;
    $('seek').value = p.position;
    $('elapsed').textContent = timecode(p.position);
    $('total').textContent = item.seconds ? timecode(item.seconds) : '--:--';
    video.poster = item.cover || '';
    video.src = item.video;
    video.load();
  }
  if (video.readyState >= 1) start();
  else video.onloadedmetadata = start;
}
video.onerror = () => { if (video.hasAttribute('src')) videoNote('节目文件无法打开，请切换节目'); };
video.onended = async () => {
  if (!onPlayer()) return;
  if (state.playing.mode === 'live') {
    // A broadcast boundary may precede the rounded container length by a fraction.
    const serial = state.playing.serial;
    setTimeout(async () => {
      if (state.playing.serial === serial && video.ended) {
        try { accept(await api('state'), true); } catch (e) { problem(e); }
      }
    }, 250);
  } else if (state.playing.mode === 'vod') remote('ended', {serial:state.playing.serial});
};
function renderPosition() {
  if (!onPlayer() || dragging) return;
  const len = video.duration || films.get(state.playing.id)?.seconds;
  if (!Number.isFinite(len)) return;
  const t = video.currentTime;
  $('seek').max = len;
  $('seek').value = t;
  $('elapsed').textContent = timecode(t);
  $('total').textContent = timecode(len);
}
video.ontimeupdate = renderPosition;
$('seek').oninput = e => { dragging = true; $('elapsed').textContent = timecode(+e.target.value); wakeControls(); };
$('seek').onchange = e => {
  dragging = false;
  remote('seek', {position:Math.floor(+e.target.value)});
};
function wakeControls() {
  screen.classList.remove('idle');
  clearTimeout(idleTimer);
  if (!onPlayer() || state.playing.paused || drawer || processing || listening || document.activeElement===input) return;
  idleTimer = setTimeout(() => {
    if (!dragging && !drawer && onPlayer() && !state.playing.paused && document.activeElement !== input) {
      if (document.activeElement?.tagName === 'BUTTON') document.activeElement.blur();
      screen.classList.add('idle');
    }
  }, 4200);
}
function meter(name) {
  clearTimeout(meterTimer);
  const light = name === 'set_brightness', value = light ? state.brightness : state.volume;
  const key = light ? 'sun' : (state.muted || !value ? 'mute' : 'sound');
  const label = key==='mute' && state.muted ? '静音' : String(value);
  $('meter').innerHTML = icon(key) + bar(value) + label;
  $('meter').hidden = false;
  meterTimer = setTimeout(() => { $('meter').hidden = true; }, 1650);
}

function updateSettings() {
  const toggle = document.querySelector('.pad [data-ui=toggle]');
  if (toggle) paint(toggle, onPlayer() && !state.playing.paused ? 'pause' : 'play');
  $$('[data-value]').forEach(b=>{ b.textContent = state[b.dataset.value]; });
  $$('[data-switch]').forEach(el=>{
    const on = state[el.dataset.switch];
    el.textContent = on ? '开' : '关';
    el.classList.toggle('off', !on);
  });
}
function setting(key, title, image) {
  return `<label class="setting">${icon(image)}${title}<input data-setting="${key}" aria-label="${title}" type="range" min="0" max="100" value="${state[key]}"><b data-value="${key}">${state[key]}</b></label>`;
}
function settings() {
  return modePanel() + setting('volume','音量','sound') + setting('brightness','亮度','sun') +
    `<button data-ui="mute" class="entry">${icon('mute')}静音<small data-switch="muted"></small></button>
    <button data-ui="wifi" class="entry">${icon('wifi')}电视 Wi-Fi<small data-switch="wifi_enabled"></small></button>
    <p class="fine">只控制模拟电视，电脑的网络、音量和电源不受影响。</p>
    <div class="divider"></div>` +
    btn('remote','遥控器','remote') + btn('records','助手与操作记录','ai') +
    btn('import','添加本地影片','plus') + btn('credits','关于与节目来源','tv') +
    btn('standby','待机','power') + btn('off','关机','power');
}
function addMedia() {
  return '<p class="fine">把本地视频复制到片库文件夹，文件名会成为片名。推荐使用 H.264 编码的 MP4。</p>' +
    (bridge ? btn('folder','在访达中打开片库','tv') : '<p class="fine">默认目录为项目内的 outputs/television/media/</p>') +
    '<p class="fine">复制完成后，点下方按钮。新片可以立即搜索和点播，原有的节目和进度保持不变。</p>' +
    btn('discover','查找新增影片','search');
}
function remoteUI() {
  const key = (ui, glyph, title, cls = '') => `<button data-ui="${ui}" class="${cls}" aria-label="${title}" title="${title}">${glyph ? icon(glyph) : esc(title)}</button>`;
  const byKey = [
    ['off','power','关机','red'], ['home','home','首页'], ['back','back','返回'],
    ['volUp','plus','音量加'], ['mute','mute','静音'], ['next','up','下一台'],
    ['volDown','minus','音量减'], ['toggle','play','播放或暂停','ok'], ['prev','down','上一台'],
    ['rewind','rewind','快退十秒'], ['channels','tv','频道'], ['forward','forward','快进十秒']
  ];
  return `<div class="pad">${byKey.map(parts=>key(...parts)).join('')}</div>` +
    setting('volume','音量','sound') + setting('brightness','亮度','sun') +
    `<div class="divider"></div>` +
    [['方向键 / 回车','移动焦点 / 确认'],['播放时 ↑ ↓','换台'],['播放时 ← →','快退 / 快进'],['输入数字','按台号选台'],['空格 / M','播放暂停 / 静音'],['+ / −','音量'],['/','输入电视指令'],['F / Esc','全屏 / 返回']].map(k=>`<div class="keys"><b>${k[0]}</b>${k[1]}</div>`).join('');
}
function credits() {
  return `<h3>SparkLabTV</h3><p class="fine">本机智能电视模拟器 · 所有频道均由本地影片轮播，不接收真实电视信号。节目名使用片库内的中文译名。</p>
    <p class="fine">文字指令交给这台电脑上的 ${esc(modelName)}。播放进度和收藏保存在本机。</p>
    <div class="divider"></div><h3>影片与音乐</h3>` +
    [...new Set(library.map(i=>i.credit))].map(c=>`<p class="fine">${esc(c)}</p>`).join('') +
    `<p class="fine">影片仅转码、缩放并提取封面。CC BY 许可见 creativecommons.org/licenses/by/4.0/ 及 /3.0/。其他摄影素材来源见 mixkit.co/license/ 与项目说明。</p>`;
}
function ruleHint(info) {
  if (info.read_only) return '只开放查询工具';
  const target = {set_volume:'音量',set_brightness:'亮度'}[info.tool];
  if (target && info.kind==='explicit') {
    const {level,delta} = info.args;
    if (level!=null) return target + '设为 ' + level;
    if (delta!=null) return target + (delta>0?'增加 ':'降低 ') + Math.abs(delta);
  }
  return info.reason || {implicit:'隐含调节',direction:'只指定方向',explicit:'明确操作',
    confirmed:'已确认',clarify:'信息不足'}[info.kind] || '未识别出明确操作';
}
function traceDetail(entry) {
  const {comparison, ...e} = entry;
  const label = e.source==='remote' ? '遥控器' : modes[e.mode];
  const stage = {format:'输出格式',arguments:'工具参数',rules:'规则审核',device:'电视设备',state:'状态变化',connection:'模型连接'};
  const rejected = ['blocked','invalid','stale','offline'].includes(e.result);
  const name = e.tool?.name;
  const field = {set_volume:'volume',set_brightness:'brightness'}[name];
  const change = field && e.changes[field];
  const reply = change ? (field==='volume'?'音量':'亮度') + ' ' + change.join(' → ') : e.reply;
  return `<div class="traceProfile" data-variant="${esc(e.mode)}">
    <div class="traceLabel"><b>${esc(label)}</b><small>${e.preview?'对照 · 未写入':'现场'}${e.ms!=null?' · '+e.ms+' ms':''}${e.attempts?' · 两次推理':''}</small></div>
    ${e.prefilter ? `<p class="ruleHint">规则预判　${esc(ruleHint(e.prefilter))}</p>` : ''}
    ${e.plan ? `<p class="proposal">模型选择　${[e.plan.功能,e.plan.操作,e.plan.参数].filter(Boolean).map(esc).join(' · ')}</p>` : ''}
    <p class="${rejected?'rejected':''}">${rejected?esc(stage[e.stage])+' · ':''}${esc(reply)}</p>
    <details><summary>${esc(name || '无工具调用')} · 查看详情</summary><pre>${esc(JSON.stringify(e,null,2))}</pre></details>
  </div>`;
}
function traceRows(events) {
  return modePanel() + `<p class="fine">${esc(modelName)} · 本机推理 · 最近 20 次操作<br>同句对比使用操作前的副本，不改变当前电视。</p>` +
    (events.length ? events.map(e=>`<article class="trace"><small>${clock(e.at)}</small>
      ${e.query ? `<p class="utterance">“${esc(e.query)}”</p>`:''}
      ${traceDetail(e)}
      ${e.comparison ? traceDetail(e.comparison) : e.comparison_id ?
        `<button class="compare" data-compare="${esc(e.comparison_id)}">${comparing===e.comparison_id?'正在对比…':'同句对比 · '+modes[e.mode==='pure'?'guarded':'pure']}</button>` : ''}
    </article>`).join('') : '<p class="fine">尚无操作记录</p>');
}
async function compareTurn(el) {
  if (comparing || processing || listening) return;
  comparing = el.dataset.compare;
  el.textContent = '正在对比…';
  refreshModes();
  try {
    const {comparison} = await api('compare', {comparison_id:comparing});
    // A comparison only updates this record. Never send its state to the player.
    const slot = $$('[data-compare]').find(b=>b.dataset.compare===comparing);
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

function channelMenu() {
  return state.guide.map(ch => {
    const selected = state.channel === ch.name && state.playing.mode === 'live';
    return `<button class="entry guideItem ${selected ? 'currentChannel' : ''}" data-channel="${esc(ch.name)}">
      <b>${esc(ch.number)}　${esc(ch.name)}</b><span>${esc(films.get(ch.id).title)}　·　下档 ${esc(films.get(ch.next).title)}</span>
      ${bar(ch.position*100/films.get(ch.id).seconds)}</button>`;
  }).join('') || '<p class="fine">暂无频道</p>';
}
function closeDrawer() {
  if (!drawer) return;
  drawer = '';
  $('shade').hidden = true;
  $('display').inert = $('dock').inert = false;
  if (lastFocus?.isConnected) lastFocus.focus({preventScroll:true});
  wakeControls();
}
async function showDrawer(key) {
  const titles = {settings:'电视设置',remote:'遥控器',channels:'选台',records:'助手与操作记录',credits:'关于 SparkLabTV',import:'添加影片'};
  const content = $('drawerContent');
  const same = drawer === key;
  if (!drawer) lastFocus = document.activeElement;
  drawer = key;
  wakeControls();
  $('display').inert = $('dock').inert = true;
  $('shade').hidden = false;
  $('drawerName').textContent = titles[key];
  if (!same) {
    $('drawer').scrollTop = 0;
    $('drawer').querySelector('[data-ui=close]').focus({preventScroll:true});
  }
  if (key === 'records') {
    content.innerHTML = '<p class="fine">读取中…</p>';
    try {
      const events = await api('events');
      if (drawer === key) {
        content.innerHTML = traceRows(events);
        refreshModes();
      }
    } catch (e) { problem(e); }
  } else {
    const channel = document.activeElement?.dataset?.channel;
    content.innerHTML = {settings, remote:remoteUI, channels:channelMenu, credits, import:addMedia}[key]();
    if (channel) $$('[data-channel]',content).find(el=>el.dataset.channel===channel)?.focus({preventScroll:true});
    updateSettings();
    if (key === 'settings') refreshModes();
  }
}
function navigate(page) {
  closeDrawer();
  remote('navigate', {page, keyword:page==='search' && state.page==='player' ? search : ''});
}
function back() {
  if (drawer) closeDrawer();
  else if (onPlayer()) navigate(lastBrowse);
  else if (state.page!=='home') navigate('home');
}
const bridge = window.webkit?.messageHandlers?.television;
async function fullscreen() {
  if (bridge) return bridge.postMessage('fullscreen');
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch { message('可以在应用窗口的左上角进入全屏'); }
}
function unlock() {
  mutedByBrowser = false;
  syncSound();
  videoNote('');
  if (onPlayer() && !state.playing.paused) video.play().catch(()=>videoNote('点击开始播放','unlock'));
}
function tune(channel) {
  closeDrawer();
  remote('switch_channel', {channel}, true);
}
function choose(key) {
  const item = activeFilm();
  if (['settings','records','credits','channels','remote','import'].includes(key)) return showDrawer(key);
  switch (key) {
    case 'folder': return bridge?.postMessage('folder');
    case 'discover': return discover();
    case 'close': return closeDrawer();
    case 'back': return back();
    case 'favorite':
      if (item) return remote('favorite',{id:item.id,enabled:!state.favorites.includes(item.id)},true);
      break;
    case 'home': return navigate('home');
    case 'channelList': return showDrawer('channels');
    case 'fullscreen': return fullscreen();
    case 'next': case 'prev':
      closeDrawer();
      return remote('step_channel',{step:key==='next'?1:-1}, true);
    case 'goLive': return tune(state.channel);
    case 'forward': case 'rewind': return remote('skip',{seconds:key==='forward'?10:-10});
    case 'toggle':
      if (onPlayer()) return remote(state.playing.paused?'resume':'pause');
      if (item) { closeDrawer(); return remote('watch',{id:item.id}); }
      break;
    case 'volUp': case 'volDown':
      if (mutedByBrowser) unlock();
      return remote('set_volume',{delta:key==='volUp'?2:-2});
    case 'mute':
      if (mutedByBrowser) {
        unlock();
        if (!state.muted) return;
      }
      return remote('mute',{enabled:!state.muted});
    case 'unlock': return unlock();
    case 'wifi': return remote('toggle_wifi',{enabled:!state.wifi_enabled},true);
    case 'off': case 'standby': case 'wake':
      closeDrawer();
      return remote('power_control',{action:key==='wake'?'on':key});
    case 'voice': return voice();
  }
}
function pickFeature(i, focus) {
  featureIndex = (i + featured.length)%featured.length;
  const rail = document.querySelector('.rail');
  const x = rail?.scrollLeft;
  renderBrowse();
  if (rail) document.querySelector('.rail').scrollLeft = x;
  if (focus) $$('#browse [data-hero]')[featureIndex].focus({preventScroll:true});
}
$('browse').addEventListener('focusin',e=>{
  if (e.target.dataset.film) selectedFilm = e.target.dataset.film;
});
document.addEventListener('click', e=>{
  if (!state) return;
  wakeControls();
  if (e.target === $('shade')) return closeDrawer();
  if (e.target === video) {
    if (screen.dataset.justWoke) return;
    return choose('toggle');
  }
  const el = e.target.closest('button');
  if (!el || el.disabled) return;
  const d = el.dataset;
  if (d.mode) return selectMode(d.mode);
  if (d.compare) return compareTurn(el);
  if (d.ui) return choose(d.ui);
  if (d.page) return navigate(d.page);
  if (d.film) return remote('watch',{id:d.film});
  if (d.channel) return tune(d.channel);
  if (d.hero!==undefined) return pickFeature(+d.hero, el.matches(':focus-visible'));
  if (d.genre!==undefined || d.tab) {
    const keyboard = el.matches(':focus-visible');
    if (d.tab) myTab = d.tab;
    else genre = d.genre;
    renderBrowse();
    if (keyboard) document.querySelector('.filters .current')?.focus();
  }
});
document.addEventListener('input', e=>{
  const k = e.target.dataset.setting;
  if (!k) return;
  const value = +e.target.value;
  if (k==='volume') video.volume = value/100;
  if (k==='brightness') $('display').style.filter = 'brightness(' + (.35 + value/100) + ')';
  $$('[data-value]').filter(x=>x.dataset.value===k).forEach(x=>{ x.textContent = value; });
  wakeControls();
});
document.addEventListener('change', e=>{
  const k = e.target.dataset.setting;
  if (!k) return;
  if (k==='volume' && mutedByBrowser) unlock();
  remote('set_' + k, {level:+e.target.value});
});
document.addEventListener('pointermove', e=>{ if (e.pointerType!=='touch' && onPlayer()) wakeControls(); });
document.addEventListener('pointerdown', e=>{
  if (e.pointerType==='touch' && screen.classList.contains('idle')) {
    screen.dataset.justWoke = '1';
    setTimeout(()=>{ delete screen.dataset.justWoke; },400);
  }
  wakeControls();
});
input.onfocus = input.onblur = wakeControls;
$('shade').addEventListener('wheel', wakeControls, {passive:true});

// Arrow navigation follows the layout so custom libraries work at any window size.
function focusables(root) {
  return $$('button:not(:disabled), input, summary',root).filter(el=>el.offsetWidth && !el.closest('[inert]'));
}
function move(key) {
  const root = drawer ? $('drawer') : screen;
  const items = focusables(root);
  const here = document.activeElement;
  if (!items.includes(here)) {
    const initial = drawer ? items[0] : document.querySelector('#browse .primary, #browse .tile, nav .current');
    return initial?.focus();
  }
  const source = here.getBoundingClientRect();
  const horizontal = key==='ArrowLeft' || key==='ArrowRight';
  const sign = key==='ArrowLeft' || key==='ArrowUp' ? -1 : 1;
  let score = Infinity, target;
  for (const el of items) {
    const rect = el.getBoundingClientRect();
    const x = rect.x - source.x + (rect.width-source.width)/2;
    const y = rect.y - source.y + (rect.height-source.height)/2;
    const dist = sign*(horizontal ? x : y), cross = Math.abs(horizontal ? y : x);
    if (dist < 6) continue;
    const cost = dist + cross*2 + cross*cross/dist;
    if (cost < score) { target = el; score = cost; }
  }
  if (target) {
    target.focus({preventScroll:true});
    target.scrollIntoView({block:'nearest',inline:'nearest',behavior:'smooth'});
  }
}
function digits(k) {
  clearTimeout(digitTimer);
  typed = (typed + k).slice(-2);
  message(typed, '选择频道',false,1100);
  digitTimer = setTimeout(()=>{
    const ch = state.guide.find(v=>v.number === String(Number(typed)));
    if (ch) tune(ch.name);
    else message('没有 ' + typed + ' 号频道');
    typed = '';
  }, 750);
}
document.addEventListener('keydown', e=>{
  if (!state || e.isComposing || e.ctrlKey || e.altKey || e.metaKey) return;
  const k = e.key;
  const active = document.activeElement;
  wakeControls();
  if (active?.type==='text') {
    if (k==='Escape') { e.preventDefault(); active.blur(); }
    if (k==='Enter' && active.id==='searchField') {
      e.preventDefault();
      $('matches').querySelector('button')?.focus();
    }
    return;
  }
  if (k==='Tab' && drawer) {
    const options = focusables($('drawer'));
    if ((e.shiftKey && active===options[0]) || (!e.shiftKey && active===options.at(-1))) {
      e.preventDefault(); options[e.shiftKey?options.length-1:0].focus();
    }
    return;
  }
  if (k==='Enter' && ['BUTTON','SUMMARY'].includes(active.tagName)) return;
  if (active.type==='range' && ['ArrowLeft','ArrowRight','Home','End'].includes(k)) return;
  const run = task=>{ e.preventDefault(); task(); };
  if (k==='Escape' || k==='Backspace') return run(back);
  if (k==='/') return run(()=>{closeDrawer();input.focus();});
  if (state.power!=='ON') {
    if (k==='Enter' || k===' ') return run(()=>choose('wake'));
    return;
  }
  if (k==='Home') return run(()=>navigate('home'));
  if (k.startsWith('Arrow') && (drawer || !onPlayer())) return run(()=>move(k));
  if (k==='Enter' && !drawer && !onPlayer()) {
    return run(()=>document.querySelector('#browse .primary, #browse .tile')?.click());
  }
  if (/^\d$/.test(k)) return run(()=>digits(k));
  if (typed==='5' && k==='+') {
    return run(()=>{
      clearTimeout(digitTimer);
      typed = '';
      const target = state.guide.find(c=>c.number==='5+');
      if (target) tune(target.name);
    });
  }
  if (k===' ' && drawer && active.tagName==='BUTTON') return;
  const action = {arrowup:'next',arrowdown:'prev',arrowleft:'rewind',arrowright:'forward',
    m:'mute',f:'fullscreen','+':'volUp','=':'volUp','-':'volDown',' ':'toggle',enter:'toggle'}[k.toLowerCase()];
  if (action && (!e.repeat || action.startsWith('vol'))) run(()=>choose(action));
});

let recognizer;
function speechUpdate(status, text = '') {
  listening = status==='listening' || status==='partial';
  refreshModes();
  $('talk').classList.toggle('recording',listening);
  input.placeholder = listening ? '请说话…' : '想看什么？告诉电视助手';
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
async function voice() {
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
  speechUpdate('error', '此浏览器没有本地中文听写，请用键盘输入或在 SparkLabTV 应用中尝试语音。');
}

async function refreshModel() {
  let online = false;
  try {
    const info = await api('model');
    modelName = info.model;
    online = info.online;
  } catch {}
  const status = $('modelStatus');
  status.classList.toggle('ready',online);
  status.querySelector('b').textContent = online ? modelName.replace(/-Q8_0$/,'') : '模型未连接';
  connected = online;
  refreshModes();
}
let polling = false;
function setLibrary(info) {
  modelName = info.model;
  library = info.programmes;
  films = new Map(library.map(i=>[i.id,i]));
  featured = ['spring','charge','alps','tokyo','bunny'].map(k=>films.get(k)).filter(Boolean);
  if (!featured.length) featured = library.slice(0,5);
  if (featureIndex>=featured.length) featureIndex = 0;
}
async function discover() {
  try {
    const info = await api('discover',{});
    setLibrary(info);
    closeDrawer();
    if (info.added) {
      genre = '';
      if (state.page==='library') renderBrowse();
      else navigate('library');
      message('已添加 ' + info.added + ' 部影片');
    } else message('没有找到新影片');
  } catch (e) { problem(e); }
}
async function refresh() {
  if (polling) return;
  polling = true;
  try {
    if (reconnecting || !state) {
      setLibrary(await api('library'));
      refreshModel();
    }
    const next = await api('state');
    const changed = next.library_size !== library.length;
    if (changed) setLibrary(await api('library'));
    if (reconnecting || !state || changed || next.rev > state.rev || next.playing.id !== state.playing.id ||
        next.guide.some((ch,i)=>ch.id!==state.guide[i]?.id)) accept(next,reconnecting || !state);
    if (changed && !onPlayer()) renderBrowse();
    if (reconnecting) message('电视已重新连接');
    reconnecting = false;
  } catch (e) {
    if (!reconnecting) problem(e);
    reconnecting = true;
  } finally { polling = false; }
}
function tick() {
  $('clock').textContent = clock(now());
  if (onPlayer() && state.playing.mode==='live' && state.playing.paused && now()-state.time>1) {
    $('goLive').hidden = false;
  }
  tickBars();
  refresh();
}
tick();
setInterval(tick, 1000);
setInterval(refreshModel, 5500);
setInterval(savePosition, 4500);
window.addEventListener('pagehide',savePosition);
