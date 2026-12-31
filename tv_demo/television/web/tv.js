import {icon} from './icons.js';

import {bar, clock, details, esc, filmCard, genreLabel, hero, highlights, liveCard, previewFeature,
  shelves, stationTile, stopTeaser, timecode} from './programmes.js';
import {collection, collectionTarget, selectedProgramme, selectSubject} from './collections.js';
import {BroadcastPlayer, drawBroadcast, reception, sources, visitProvider} from './broadcast.js';
import {guideSection, guideTarget, mountGuide, stopPreview, takePreview, updateGuide} from './guide.js';
import {timerPanel, updateTimer} from './timer.js';

const $ = id => document.getElementById(id);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const screen = $('screen'), video = $('video'), input = $('command');
const now = () => Date.now()/1000;
let state, stations = [], library = [], films = new Map(), featured = [], featureIndex = 0;
let pictureOptions, genreAliases = {};
let drawer = '', lastFocus, lastBrowse = 'home', genre = '', myTab = 'favorites', search = '';
let browseOffset = 0, railOffsets = {}, selectedFilm = '', detailId = '';
let nextGenre = '', nextTab = '', previousTile = null;
let modelName = '', processing = false, listening = false, reconnecting = false;
const modes = {pure:'纯模型', guarded:'模型 + 规则'};
let assistantMode = 'pure', comparing = '', connected = false;
let idleTimer, feedbackTimer, meterTimer, typed = '', digitTimer, dragging = false;
let commands = Promise.resolve(), playbackRequest = 0, mutedByBrowser = false;
const activeFilm = () => {
  if (state?.playing.mode==='broadcast') return;
  if (state?.playing?.id) return films.get(state.playing.id);
  if (drawer==='detail') return films.get(detailId);
  const selection = selectedProgramme(state?.page);
  if (selection) return films.get(selection);
  const list = $$('#browse [data-film]');
  const current = list.find(el=>el.dataset.film === selectedFilm);
  if (current) return films.get(current.dataset.film);
  if (state?.page === 'home') return featured[featureIndex];
  if (list.length === 1) return films.get(list[0].dataset.film);
};
const onPlayer = () => state?.page === 'player' && state?.power === 'ON';
const broadcast = () => onPlayer() && state.playing.mode==='broadcast';
const station = () => stations.find(ch=>ch.channel_id===state?.playing.station);
const channelByNumber = n => [...stations,...state.guide].find(c=>c.number===n);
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
  $('playChoices').hidden = true;
  $('response').innerHTML = (detail ? `<small>${esc(detail)}</small>` : '') + esc(text);
  box.hidden = !text;
  box.classList.toggle('bad', error);
  if (ms) feedbackTimer = setTimeout(() => { box.hidden = true; }, ms);
}
// Offer a separate remote action only after playback argument validation failed.
// Never infer the requested genre from the user or count a click as model success.
function playbackChoices() {
  const genres = [...new Set(library.map(item=>item.genre))];
  clearTimeout(feedbackTimer);
  $('choiceGrid').innerHTML = genres.map(g=>
    `<button data-play-genre="${esc(g)}" aria-label="随机播放${esc(genreLabel(g))}">${icon('play')}<span>${esc(genreLabel(g))}</span></button>`
  ).join('');
  $('playChoices').hidden = false;
  $('choiceGrid').scrollTop = 0;
}
function dismissChoices() {
  if (!$('playChoices').hidden) message('');
}
input.addEventListener('input',dismissChoices);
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
function assistant(show) {
  if (!show && listening) return;
  if (show) closeDrawer();
  $('dock').hidden = !show;
  screen.classList.toggle('asking',show);
  if (show) input.focus({preventScroll:true});
  else { dismissChoices(); input.blur(); }
  wakeControls();
}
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
    const unmatched = tr.result==='blocked' && tr.stage==='arguments' && tr.plan?.操作==='播放' &&
      library.length > 0 && state.power==='ON';
    message(unmatched?'助手没能匹配到节目':data.reply, text, !data.ok, data.reply.length > 21 ? 5700 : 3200);
    assistant(tr.result === 'ask' || !data.ok);
    if (unmatched) playbackChoices();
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

const card = item=>filmCard(item,state.resume);
const channelCard = channel=>liveCard(channel,films);

function home() {
  if (!featured.length) return `<section class="liveIntro"><h1>电视直播</h1>
    <button class="basic primary" data-ui="surf">${icon('play')}随便看</button>
    <button class="basic" data-ui="import">${icon('plus')}添加本地影片</button></section>` +
    shelves(state,library,films,stations);
  return hero(featured,featureIndex,state) + shelves(state,library,films,stations);
}
function markNavigation() {
  $$('nav button').forEach(b=>{
    const current = b.dataset.page===state.page;
    b.classList.toggle('current', current);
    if (current) b.setAttribute('aria-current','page');
    else b.removeAttribute('aria-current');
  });
}
function alignHeader() {
  screen.classList.toggle('scrolled', $('browse').scrollTop>20);
  if ($('browse').scrollTop>20) stopTeaser();
}
$('browse').addEventListener('scroll',alignHeader,{passive:true});
function updateRails() {
  $$('.shelf').forEach(shelf=>{
    const rail = shelf.querySelector('.rail');
    const arrows = shelf.querySelector('.railArrows');
    if (!rail || !arrows) return;
    arrows.hidden = rail.scrollWidth<=rail.clientWidth+2;
    arrows.firstElementChild.disabled = rail.scrollLeft<=2;
    arrows.lastElementChild.disabled = rail.scrollLeft+rail.clientWidth>=rail.scrollWidth-2;
  });
}
$('browse').addEventListener('scroll',e=>{
  if (e.target.classList.contains('rail')) updateRails();
},true);
window.addEventListener('resize',updateRails);

function empty(title, detail) {
  return `<div class="empty"><h2>${esc(title)}</h2><p>${esc(detail)}</p></div>`;
}
function tabs(items, field, selected) {
  return `<div class="filters">${items.map(([k,label])=>`<button class="${selected===k?'current':''}" data-${field}="${esc(k)}">${esc(label)}</button>`).join('')}</div>`;
}
function stationCard(ch) {
  return stationTile(ch,state.saved_stations.includes(ch.channel_id),films);
}
function renderSearch() {
  const normalize = s=>s.normalize('NFKC').replace(/\s+/g,'').toLowerCase();
  const q = normalize(search);
  const matches = library.filter(item=>item.genre===genreAliases[q] ||
    normalize([item.title,item.genre,item.tags,item.synopsis].join(' ')).includes(q));
  const network = stations.filter(ch=>[ch.name,...ch.aliases].some(t=>
    normalize(t).replace('cctv-','cctv').includes(q.replace('cctv-','cctv'))) || ch.number===q);
  const channels = state.guide.filter(ch=>normalize(ch.name).replace('cctv-','cctv').includes(q.replace('cctv-','cctv')) || ch.number===q);
  const topics = ['动画','科幻','旅行','体育','美食','海洋','太空','音乐']
    .filter(key=>library.some(item=>[item.tags,item.genre].join(' ').includes(key)));
  const topicsRow = q ? '' : `<div class="filters suggestions">${topics.map(k=>`<button data-topic="${k}">${k}</button>`).join('')}</div>`;
  $('matches').innerHTML = topicsRow + `<div class="grid">${(q ? network.map(stationCard).join('')+channels.map(ch=>channelCard(ch)).join('') : '') + matches.map(card).join('')}</div>` +
    (!matches.length && !channels.length && !network.length ? empty('没有匹配的节目', '可以换个片名、频道名或类型再试。') : '');
}
function renderBrowse(focusSearch = false) {
  const root = $('browse'), page = state.page;
  let title, detail, content;
  stopPreview();
  stopTeaser();
  markNavigation();
  if (page === 'player') return;
  if (page === 'movies' || page === 'documentaries') {
    collection(root,state,library);
    updateRails();
    return;
  }
  if (page === 'home') {
    const offsets = Object.fromEntries($$('.rail',root).map(rail=>[rail.id,rail.scrollLeft]));
    root.innerHTML = home();
    $$('.rail',root).forEach(rail=>{ rail.scrollLeft = offsets[rail.id] || 0; });
    updateRails();
  } else {
    if (page === 'guide') {
      if (state.guide.length || stations.length) {
        mountGuide(root,state,films,stations);
        tickBars();
        return;
      }
      title='电视直播'; detail='';
      content=empty('暂无频道','可先到片库点播本地视频。');
    } else if (page === 'library') {
      title = '片库';
      const genres = [['','全部'],...[...new Set(library.map(i=>i.genre))].map(g=>[g,genreLabel(g)])];
      const list = library.filter(item=>!genre || genre===item.genre);
      detail = list.length + ' 部影片 <button class="addFilm" data-ui="import">' + icon('plus') + '添加影片</button>';
      if (genre && list.length) detail += `<button class="addFilm" data-play-genre="${esc(genre)}">${icon('shuffle')}随便看</button>`;
      content = tabs(genres,'genre',genre) + `<div class="grid">${list.map(card).join('')}</div>`;
    } else if (page === 'saved') {
      title = '我的'; detail = '';
      const fave = myTab === 'favorites';
      const ids = fave ? state.favorites : Object.keys(state.resume).reverse();
      const saved = myTab==='stations', recent = myTab==='recent';
      const cards = saved || recent ? sources(stations,saved?state.saved_stations:state.recent_stations)
        .map(stationCard) :
        ids.map(k=>card(films.get(k)));
      content = tabs([['favorites','收藏影片'],['stations','收藏频道'],['history','继续观看'],['recent','最近收看']], 'tab',myTab) +
        (cards.length ? `<div class="grid">${cards.join('')}</div>` :
          empty(fave||saved?'还没有收藏':'还没有观看记录',fave||saved?'播放时点按爱心即可收藏。':'收看的节目会出现在这里。'));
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

function scheduleChanged(next) {
  return next.guide.length!==state?.guide.length || next.guide.some((ch,i)=>
    ch.id!==state.guide[i].id || Math.abs(ch.start-state.guide[i].start)>.2);
}
function accept(next, refresh = false) {
  if (state && next.rev < state.rev && !reconnecting) return;
  const prev = state;
  const pageChanged = prev?.page !== next.page;
  if (pageChanged || next.power!=='ON') dismissChoices();
  const sourceChanged = prev?.playing.id !== next.playing.id ||
    (next.playing.mode==='live' && Math.abs(prev?.playing.start-next.playing.start)>.2) ||
    prev?.playing.serial !== next.playing.serial || prev?.channel !== next.channel;
  const favoritesChanged = JSON.stringify(prev?.favorites) !== JSON.stringify(next.favorites) ||
    JSON.stringify(prev?.saved_stations) !== JSON.stringify(next.saved_stations);
  const guideChanged = scheduleChanged(next);
  state = next;
  const preview = prev?.page==='guide' && broadcast() && next.wifi_enabled && !next.playing.paused ?
    takePreview(station()) : null;
  if (prev?.playing.signal==='portal' && (sourceChanged || !next.wifi_enabled)) {
    bridge?.postMessage('closeProvider');
  }
  if (pageChanged && onPlayer()) {
    if (document.activeElement?.closest('#browse,header')) document.activeElement.blur();
    lastBrowse = next.browse_page || prev?.page || 'home';
    browseOffset = $('browse').scrollTop;
    railOffsets = Object.fromEntries($$('#browse .rail').map(r=>[r.id,r.scrollLeft]));
  }
  const returning = pageChanged && prev?.page==='player' && next.page===lastBrowse;
  if (pageChanged) {
    $('browse').scrollTop = 0;
    if (!returning && next.page === 'library') genre = nextGenre;
    if (!returning && next.page === 'saved') myTab = nextTab || 'favorites';
    if (!onPlayer() && !returning) selectedFilm = '';
  }
  const subsetChanged = (nextGenre && next.page==='library') || (nextTab && next.page==='saved');
  if (subsetChanged) {
    if (nextGenre) genre = nextGenre;
    if (nextTab) myTab = nextTab;
    nextGenre = nextTab = '';
    $('browse').scrollTop = 0;
  }
  if (next.page==='search' && (pageChanged || prev?.keyword !== next.keyword)) search = next.keyword;
  screen.dataset.view = next.page;
  screen.dataset.picture = next.picture_mode;
  screen.dataset.fit = next.picture_fit;
  screen.classList.toggle('asleep', next.power !== 'ON');
  $('sleep').hidden = next.power === 'ON';
  if (next.power !== 'ON') {
    closeDrawer();
    stopPreview();
    stopTeaser();
  }
  $('display').style.filter = next.brightness === 65 ? '' : 'brightness(' + (.35 + next.brightness/100) + ')';
  markNavigation();
  updateTimer(state);
  paint($('net'), next.wifi_enabled ? 'wifi' : 'disconnected');
  $('cinema').hidden = !onPlayer();
  const rebuild = prev?.power!==next.power || (next.page==='guide' && prev?.wifi_enabled!==next.wifi_enabled) ||
    pageChanged || subsetChanged || favoritesChanged || prev?.keyword !== next.keyword || refresh;
  if (rebuild) {
    if (next.power==='ON') renderBrowse(pageChanged);
    if (returning) {
      $('browse').scrollTop = browseOffset;
      $$('#browse .rail').forEach(r=>{ r.scrollLeft = railOffsets[r.id] || 0; });
      if (previousTile) {
        const el = $$('button',$('browse')).find(b=>b.dataset[previousTile.prop]===previousTile.id &&
          (b.closest('.rail')?.id||'')===previousTile.rail);
        if (el && previousTile.keyboard) el.focus({preventScroll:true});
      }
      previousTile = null;
    }
  } else if (guideChanged && !onPlayer() && state.power==='ON') {
    if (next.page==='guide') updateGuide(next,films,stations);
    else if (next.page==='home' || next.page==='search') {
      for (const button of $$('[data-channel]',$('browse'))) {
        const ch = next.guide.find(c=>c.name===button.dataset.channel);
        if (!ch) continue;
        const old = prev?.guide.find(c=>c.name===ch.name);
        if (ch.id!==old?.id || Math.abs(ch.start-old.start)>.2) {
          const template = document.createElement('template');
          template.innerHTML = channelCard(ch);
          const fresh = template.content.firstElementChild;
          button.innerHTML = fresh.innerHTML;
          button.title = fresh.title;
        }
      }
    }
    tickBars();
  }
  alignHeader();
  syncSound();
  if (onPlayer()) {
    const net = broadcast();
    if (net && (sourceChanged || refresh || player.key!==state.playing.serial && state.playing.signal==='tuning')) {
      clearLocal();
      tuneNetwork(preview);
    }
    if (!net && (sourceChanged || refresh)) {
      clearNetwork();
      loadVideo();
    }
    paint($('playToggle'),state.playing.paused || suspended()?'play':'pause');
    const saved = net ? state.saved_stations.includes(state.playing.station) : state.favorites.includes(state.playing.id);
    $('playerHeart').classList.toggle('saved',saved);
    $('playerHeart').setAttribute('aria-pressed',String(saved));
    $('playerHeart').title = saved ? '取消收藏' : '收藏';
    paint($('playerHeart'),'heart');
  } else {
    clearLocal();
    clearNetwork();
  }
  if (drawer === 'settings' || drawer === 'remote') updateSettings();
  if (drawer === 'channels' && ((guideChanged && !broadcast()) || prev?.channel !== next.channel)) showDrawer('channels');
  if (pageChanged || sourceChanged || prev?.power!==next.power) wakeControls();
}
$('surf').innerHTML = icon('shuffle') + '随便看';
let receptionStatus='';
const player = new BroadcastPlayer($('signalHost'), (serial,signal,width,height,frames)=>{
  if (!broadcast() || serial!==state.playing.serial) return;
  const channel = station();
  if (signal==='playing' && signal!==receptionStatus) wakeControls();
  receptionStatus = signal;
  drawBroadcast(channel,signal,width ? `${width} × ${height}` : '');
  commands = commands.then(async ()=>{
    if (!broadcast() || serial!==state.playing.serial) return;
    const data = await api('signal',{serial,signal,width,height,frames,station:channel.channel_id});
    if (data.ok && serial===state.playing.serial) accept(data.state);
  }).catch(problem);
});

function clearLocal() {
  if (video.hasAttribute('src')) {
    ++playbackRequest;
    video.onloadedmetadata = null;
    video.pause();
    video.removeAttribute('src');
    video.removeAttribute('poster');
    video.load();
  }
  $('videoNotice').hidden = true;
}
function clearNetwork() {
  if (player.video) player.close();
  screen.classList.remove('broadcasting');
  $('signalHost').hidden = $('tunerNotice').hidden = true;
  video.hidden = false;
  $('playToggle').disabled = false;
  receptionStatus='';
}
function tuneNetwork(preview) {
  const p = state.playing;
  player.close();
  const ch = station();
  if (!ch) return videoNote('频道信息已变化，请重新选台');
  screen.classList.add('broadcasting');
  video.hidden = $('station').hidden = $('goLive').hidden = true;
  $('signalHost').hidden = $('surf').hidden = false;
  $('playToggle').disabled = !ch.streams.length || !state.wifi_enabled;
  mutedByBrowser = false;
  player.sound(state.muted,state.volume);
  if (!ch.streams.length || !state.wifi_enabled || p.paused) {
    receptionStatus=p.signal;
    return drawBroadcast(ch,p.signal);
  }
  receptionStatus='tuning';
  drawBroadcast(ch,'tuning');
  if (preview?.readyState>=2 && !preview.paused) $('tunerNotice').hidden = true;
  player.watch(ch,p.serial,{preview});
}
function syncSound() {
  player.sound(state.muted,state.volume);
  video.volume = state.volume / 100;
  video.muted = state.muted || mutedByBrowser;
  paint($('soundToggle'), (broadcast()?state.muted:video.muted) || !state.volume ? 'mute' : 'sound');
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
  const nextShow = isLive && films.get(p.next);
  $('nowType').textContent = isLive ? state.channel + '　·　本地轮播' + (nextShow && nextShow.id!==p.id ?
    '　/　下档 '+clock(p.start+item.seconds)+' '+nextShow.title : '') : genreLabel(item.genre);
  $('station').hidden = !isLive;
  $('station').textContent = isLive ? state.channel + (p.behind?'　时移':'　本地轮播') : '';
  $('surf').hidden = !isLive;
  $('nowName').textContent = item.title;
  $('goLive').hidden = !isLive || !p.behind;
  videoNote('');
  const receivedAt = state.time;
  const start = async () => {
    if (token !== playbackRequest) return;
    const pos = p.position + (p.paused ? 0 : Math.max(0, now() - receivedAt));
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
// WebViews can suspend media independently of the simulated TV (for instance
// when its window is minimised). Do not report playing over a frozen frame.
function suspended() {
  return onPlayer() && !broadcast() && !state.playing.paused && video.paused && !video.ended &&
    !video.error && video.readyState>=1;
}
video.onpause = () => {
  if (suspended()) {
    paint($('playToggle'),'play');
    videoNote('继续观看','unlock');
  }
};
video.onplaying = () => {
  if (onPlayer() && !state.playing.paused) {
    paint($('playToggle'),'pause');
    if (!mutedByBrowser) videoNote('');
  }
};
document.addEventListener('visibilitychange', async () => {
  if (document.hidden) return stopTeaser();
  await refresh();
  if (broadcast() && player.video?.paused && !state.playing.paused) player.start?.();
  if (suspended()) {
    if (state.playing.mode==='live') loadVideo();
    else video.play().catch(()=>videoNote('继续观看','unlock'));
  }
});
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
  if (!onPlayer() || broadcast() || dragging) return;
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
  if (!onPlayer() || state.playing.paused || !$('dock').hidden || drawer || processing || listening || document.activeElement===input) return;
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
  $$('[data-picture-key]').forEach(el=>{
    el.setAttribute('aria-pressed',String(state[el.dataset.pictureKey]===el.value));
  });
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
function pictureSetting(key,title) {
  return `<section class="pictureSetting"><h3>${title}</h3>
    <div role="group" aria-label="${title}">${pictureOptions[key].map(value=>
      `<button data-picture-key="${key}" value="${esc(value)}">${esc(value)}</button>`).join('')}</div></section>`;
}
function settings() {
  return `<button class="entry" data-ui="timer">${icon('timer')}定时关机<small data-remaining></small></button>` +
    setting('volume','音量','sound') + setting('brightness','亮度','sun') +
    `<button data-ui="mute" class="entry">${icon('mute')}静音<small data-switch="muted"></small></button>
    ${pictureSetting('picture_mode','画面模式')}${pictureSetting('picture_fit','播放比例')}
    <button data-ui="wifi" class="entry">${icon('wifi')}电视 Wi-Fi<small data-switch="wifi_enabled"></small></button>
    <p class="fine">只影响本机电视。关闭电视 Wi-Fi 会中断网络直播，本地影片仍可播放。</p>
    <div class="divider"></div>` +
    btn('remote','遥控器','remote') + btn('records','电视助手与操作记录','ai') + modePanel() +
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
  return btn('surf','随便看一个直播频道','shuffle') + btn('timer','定时关机','timer') + `<div class="pad">${byKey.map(parts=>key(...parts)).join('')}</div>` +
    setting('volume','音量','sound') + setting('brightness','亮度','sun') +
    `<div class="divider"></div>` +
    [['方向键 / 回车','移动焦点 / 确认'],['播放时 ↑ ↓','换台'],['直播时 ← →','频道列表 / 返回上一台'],['直播时确认','频道列表'],['点播时 ← →','快退 / 快进'],['输入数字','按台号选台'],['空格 / M','播放暂停 / 静音'],['+ / −','音量'],['/','输入电视指令'],['F / Esc','全屏 / 返回']].map(k=>`<div class="keys"><b>${k[0]}</b>${k[1]}</div>`).join('');
}
function credits() {
  return `<h3>SparkLabTV</h3><p class="fine">直播从各频道的网络服务直接播放，可用性受网络、地区和节目版权影响。标有 ↗ 的频道由央视频官方页面提供。本地轮播只使用片库素材。</p>
    <p class="fine">文字指令交给这台电脑上的 ${esc(modelName)}。播放进度和收藏保存在本机。</p>
    <div class="divider"></div><h3>网络频道</h3>
    ${stations.filter(ch=>ch.streams.length).map(ch=>`<p class="fine">${esc(ch.name)}　·　${esc(ch.provider)}</p>`).join('')}
    <div class="divider"></div><h3>影片与音乐</h3>` +
    [...new Set(library.map(i=>i.credit))].map(c=>`<p class="fine">${esc(c)}</p>`).join('') +
    `<p class="fine">开放电影保留原片及片尾署名，转码并截取封面。CC BY 2.5、3.0、4.0 和 CC BY-SA 3.0 详见 creativecommons.org/licenses/。实拍选辑选用 Mixkit 免费许可素材，重新剪辑配乐。月球影像来自 svs.gsfc.nasa.gov/3874/。</p>`;
}
function ruleHint(info) {
  if (info.read_only) return '只开放查询工具';
  if (info.kind==='unknown') return '未识别具体操作，收到模型提议后再审核';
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
  const label = e.source==='remote' ? '遥控器' : e.source==='timer' ? '定时关机' : modes[e.mode];
  const stage = {format:'输出格式',arguments:'工具参数',rules:'规则审核',device:'电视设备',state:'状态变化',connection:'模型连接'};
  const rejected = ['blocked','invalid','stale','offline'].includes(e.result);
  const name = e.tool?.name;
  const command = name && name+'('+Object.entries(e.tool.args)
    .map(([key,value])=>key+'='+JSON.stringify(value)).join(', ')+')';
  const toolLabel = rejected ? '候选工具' : e.preview ? '副本工具' : '调用工具';
  const field = {set_volume:'volume',set_brightness:'brightness'}[name];
  const change = field && e.changes[field];
  const reply = change ? (field==='volume'?'音量':'亮度') + ' ' + change.join(' → ') : e.reply;
  return `<div class="traceProfile" data-variant="${esc(e.mode)}">
    <div class="traceLabel"><b>${esc(label)}</b><small>${e.preview?'对照 · 未写入':'现场'}${e.ms!=null?' · '+e.ms+' ms':''}${e.attempts?' · 两次推理':''}</small></div>
    ${e.prefilter ? `<p class="ruleHint">规则预判　${esc(ruleHint(e.prefilter))}</p>` : ''}
    ${e.plan ? `<p class="proposal">模型选择　${[e.plan.功能,e.plan.操作,e.plan.参数].filter(Boolean).map(esc).join(' · ')}</p>` : ''}
    ${command ? `<p class="proposal">${toolLabel}　<code>${esc(command)}</code></p>` : ''}
    <p class="${rejected?'rejected':''}">${rejected?esc(stage[e.stage])+' · ':''}${esc(reply)}</p>
    ${e.reception ? `<p class="proposal">播放器　${esc(e.reception.channel)} · ${esc(reception[e.reception.signal])} ${esc(e.reception.resolution)}</p>` : ''}
    <details><summary>查看详情</summary><pre>${esc(JSON.stringify(e,null,2))}</pre></details>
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
  const stationRow = ch => {
    const selected = state.channel===ch.name && broadcast();
    return `<button class="entry guideItem stationRow ${selected?'currentChannel':''}" data-channel="${esc(ch.name)}">
      <small>${esc(ch.number.padStart(2,'0'))}</small><b>${esc(ch.name)}</b>
      ${state.saved_stations.includes(ch.channel_id)?icon('heart'):''}
      ${selected?icon('sound'):''}</button>`;
  };
  const local = state.guide.map(ch => {
    const selected = state.channel === ch.name && state.playing.mode === 'live';
    return `<button class="entry guideItem ${selected ? 'currentChannel' : ''}" data-channel="${esc(ch.name)}">
      <b>${esc(ch.number)}　${esc(ch.name)}</b><span>${esc(films.get(ch.id).title)}　·　下档 ${esc(films.get(ch.next).title)}</span>
      ${bar(ch.position*100/films.get(ch.id).seconds)}</button>`;
  }).join('');
  const directs = stations.filter(ch=>ch.streams.length && !ch.limited);
  const pages = stations.filter(ch=>ch.portal);
  const group = (title,rows)=>rows?`<h3 class="dialGroup">${title}</h3>`+rows:'';
  const live = group('电视直播',directs.map(stationRow).join(''));
  const limited = group('仅部分时段播出',stations.filter(ch=>ch.limited).map(stationRow).join(''));
  const portals = limited + group('央视与教育 · 央视频 ↗',pages.filter(ch=>ch.group!=='卫视').map(stationRow).join('')) +
    group('卫视 · 央视频 ↗',pages.filter(ch=>ch.group==='卫视').map(stationRow).join(''));
  const rotate = group('本地轮播',local);
  const quick = sources(stations,state.saved_stations).filter(ch=>ch.streams.length);
  const favorites = group('收藏频道',quick.map(stationRow).join(''));
  return (state.playing.mode==='live' ? rotate+live+portals : live+favorites+portals+rotate) ||
    '<p class="fine">暂无频道</p>';
}
function closeDrawer() {
  if (!drawer) return;
  drawer = '';
  $('shade').hidden = true;
  $('shade').removeAttribute('data-panel');
  $('display').inert = $('dock').inert = false;
  if (lastFocus?.isConnected) lastFocus.focus({preventScroll:true});
  wakeControls();
}
async function showDrawer(key) {
  dismissChoices();
  stopTeaser();
  const titles = {timer:'定时关机',detail:'影片详情',settings:'电视设置',remote:'遥控器',channels:'选台',records:'助手与操作记录',credits:'关于 SparkLabTV',import:'添加影片'};
  const content = $('drawerContent');
  const same = drawer === key;
  if (!drawer) lastFocus = document.activeElement;
  drawer = key;
  wakeControls();
  $('display').inert = $('dock').inert = true;
  $('shade').hidden = false;
  $('shade').dataset.panel = key;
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
    content.innerHTML = {settings, remote:remoteUI, channels:channelMenu, credits, import:addMedia,
      timer:timerPanel,detail:()=>details(films.get(detailId),state)}[key]();
    updateTimer(state);
    if (key==='timer') $('setTimer').onsubmit = e=>{ e.preventDefault(); schedule(+$('minutes').value); };
    if (key==='channels') {
      const target = (channel && $$('[data-channel]',content).find(el=>el.dataset.channel===channel)) ||
        content.querySelector('.currentChannel') || content.querySelector('[data-channel]');
      if (target) focusTile(target);
    }
    updateSettings();
    if (key === 'settings') refreshModes();
  }
}
function schedule(minutes) {
  closeDrawer();
  return remote('set_sleep_timer', {minutes}, true);
}
function navigate(page) {
  closeDrawer();
  remote('navigate', {page, keyword:page==='search' && state.page==='player' ? search : ''});
}
function back() {
  if (drawer) closeDrawer();
  else if (!$('dock').hidden) assistant(false);
  else if (onPlayer()) navigate(lastBrowse);
  else if (state.page!=='home') navigate('home');
}
const bridge = window.webkit?.messageHandlers?.television;
window.tvProviderClosed = destination=>{
  if (!broadcast() || state.playing.signal!=='portal') return;
  if (destination==='channels') showDrawer('channels');
  else if (destination==='assistant') assistant(true);
  else back();
};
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
  if (broadcast()) return player.start?.();
  if (suspended() && state.playing.mode==='live') return loadVideo();
  if (onPlayer() && !state.playing.paused) video.play().catch(()=>videoNote('点击开始播放','unlock'));
}
function tune(channel) {
  closeDrawer();
  remote('switch_channel', {channel}, true);
}
function choose(key) {
  const item = activeFilm();
  if (['settings','records','credits','channels','remote','import','timer'].includes(key)) return showDrawer(key);
  switch (key) {
    case 'assistant': return assistant(true);
    case 'dismiss': return assistant(false);
    case 'portal':
      if (broadcast() && state.wifi_enabled) return visitProvider(station(),bridge);
      break;
    case 'rotations':
      guideSection('local');
      return navigate('guide');
    case 'cancelTimer':
      closeDrawer();
      return remote('cancel_sleep_timer',{},true);
    case 'surf':
      closeDrawer();
      return remote('play_live',{},true);
    case 'folder': return bridge?.postMessage('folder');
    case 'discover': return discover();
    case 'close': return closeDrawer();
    case 'back': return back();
    case 'favorite':
      if (broadcast()) return remote('favorite',{enabled:!state.saved_stations.includes(state.playing.station)},true);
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
      if (broadcast() && receptionStatus==='unlock') return unlock();
      if (broadcast() && ['failed','unsupported'].includes(receptionStatus)) return tune(state.channel);
      if (suspended()) return unlock();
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
  selectedFilm = '';
  const block = document.querySelector('.hero');
  if (!block) return;
  block.outerHTML = hero(featured,featureIndex,state);
  previewFeature(featured[featureIndex]);
  if (focus) $$('#browse [data-hero]')[featureIndex].focus({preventScroll:true});
}
$('browse').addEventListener('focusin',e=>{
  if (e.target.dataset.film || e.target.dataset.detail) selectedFilm = e.target.dataset.film || e.target.dataset.detail;
  else if (e.target.closest('.hero')) selectedFilm = '';
});
document.addEventListener('click', e=>{
  if (!state) return;
  wakeControls();
  if (!$('dock').hidden && !e.target.closest('#dock,#shade') && !processing) assistant(false);
  if (e.target === $('shade')) return closeDrawer();
  if (e.target === player.video) {
    if (!screen.dataset.justWoke) choose('channels');
    return;
  }
  if (e.target === video) {
    if (screen.dataset.justWoke) return;
    return choose('toggle');
  }
  const el = e.target.closest('button');
  if (!el || el.disabled) return;
  const d = el.dataset;
  if (d.minutes) return schedule(+d.minutes);
  if (d.scroll) {
    const rail = el.closest('.shelf').querySelector('.rail');
    return rail.scrollBy({left:+d.scroll*rail.clientWidth*.78,behavior:'smooth'});
  }
  if (d.mode) return selectMode(d.mode);
  if (d.pictureKey) return remote('set_picture',{[d.pictureKey]:el.value});
  if (d.playGenre) {
    if (el.closest('#browse')) previousTile = {id:d.playGenre,prop:'playGenre',rail:'',keyboard:el.matches(':focus-visible')};
    return remote('watch',{genre:d.playGenre},true);
  }
  if (d.subject!==undefined) {
    const keyboard = el.matches(':focus-visible');
    selectSubject(d.subject);
    renderBrowse();
    if (keyboard) document.querySelector('.docFilters [aria-pressed=true]')?.focus();
    return;
  }
  if (d.section) {
    guideSection(d.section);
    return navigate('guide');
  }
  if (d.category || d.history) {
    nextGenre = d.category || '';
    nextTab = d.history ? 'history' : '';
    return navigate(d.category?'library':'saved');
  }
  if (d.topic) {
    $('searchField').value = search = d.topic;
    renderSearch();
    $('matches').querySelector('button')?.focus();
    return;
  }
  if (d.detail) { detailId=d.detail; return showDrawer('detail'); }
  if (d.favorite) {
    const origin = drawer;
    return remote('favorite',{id:d.favorite,enabled:!state.favorites.includes(d.favorite)},true).then(()=>{
      if (origin==='detail' && drawer==='detail') showDrawer('detail');
    });
  }
  if (d.film || d.channel || d.restart) {
    previousTile = {id:d.film || d.channel || d.restart, prop:d.pick?'pick':d.channel?'channel':'film',
      rail:el.closest('.rail')?.id||'', keyboard:el.matches(':focus-visible')};
    closeDrawer();
  }
  if (d.restart) return remote('watch',{id:d.restart,start_over:true});
  if (d.compare) return compareTurn(el);
  if (d.ui) return choose(d.ui);
  if (d.page) {
    if (d.page==='guide' && state.page!=='guide') guideSection();
    if (d.page===state.page) {
      $('browse').scrollTo({top:0,behavior:'smooth'});
      if (d.page==='library' && genre) { genre=''; renderBrowse(); }
      return;
    }
    return navigate(d.page);
  }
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
  if (k==='volume') { video.volume = value/100; player.sound(state.muted,value); }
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
function focusTile(target) {
  target.focus({preventScroll:true});
  target.scrollIntoView({block:'nearest',inline:'nearest',behavior:'smooth'});
}
function shelfTarget(key, here) {
  const hero = here.closest('.hero');
  if (hero && key==='ArrowDown') return document.querySelector('.rail .tile');
  if (hero && key==='ArrowUp') return document.querySelector('nav .current');
  const rail = here.closest('.rail');
  if (!rail || !here.matches('.tile')) return;
  const row = $$('.tile',rail);
  if (key==='ArrowLeft' || key==='ArrowRight') {
    return row[row.indexOf(here)+(key==='ArrowLeft'?-1:1)] || here;
  }
  const group = rail.closest('.shelf');
  const sibling = key==='ArrowUp' ? group.previousElementSibling : group.nextElementSibling;
  if (sibling?.matches('.hero')) return sibling.querySelector('.primary');
  if (!sibling) return;
  const x = here.getBoundingClientRect().left;
  const distance = node=>Math.abs(node.getBoundingClientRect().left-x);
  const next = $$('.tile', sibling);
  return next.reduce((best,el)=>distance(el)<distance(best)?el:best,next[0]);
}
function move(key) {
  const root = drawer ? $('drawer') : screen;
  const items = focusables(root).filter(el=>!el.matches('.cardInfo'));
  const here = document.activeElement;
  if (!drawer) {
    if (here.dataset.hero!==undefined && (key==='ArrowLeft' || key==='ArrowRight')) {
      return pickFeature(+here.dataset.hero + (key==='ArrowLeft'?-1:1),true);
    }
    const next = state.page==='guide' ? guideTarget(key,here) :
      (state.page==='movies' || state.page==='documentaries') ? collectionTarget(key,here) : shelfTarget(key,here);
    if (next) return focusTile(next);
    if (here.closest('header') && key==='ArrowDown') {
      const first = document.querySelector('#browse .primary, #browse .filters .current, #browse .tile');
      if (first) return focusTile(first);
    }
  }
  if (!items.includes(here)) {
    const initial = drawer ? items[0] : document.querySelector('#browse .primary, #browse .tile') ||
      document.querySelector('nav .current');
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
  if (target) focusTile(target);
}
function digits(k) {
  clearTimeout(digitTimer);
  typed = (typed + k).slice(-2);
  message(typed, '选择频道',false,1100);
  digitTimer = setTimeout(()=>{
    const ch = channelByNumber(String(Number(typed)));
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
  if (!$('playChoices').hidden && k.startsWith('Arrow')) {
    const grid = $('choiceGrid'), choices = [...grid.children];
    if (active===input && k==='ArrowUp' && !input.value) {
      e.preventDefault();
      return focusTile(choices[0]);
    }
    if (grid.contains(active)) {
      e.preventDefault();
      const columns = getComputedStyle(grid).gridTemplateColumns.split(' ').length;
      const offset = {ArrowLeft:-1, ArrowRight:1, ArrowUp:-columns, ArrowDown:columns}[k];
      const next = choices[choices.indexOf(active)+offset];
      return focusTile(next || (k==='ArrowDown' ? input : active));
    }
  }
  if (k===' ' && active.closest('#choiceGrid')) return;
  if (active?.type==='number') {
    if (k==='Escape') { e.preventDefault(); closeDrawer(); }
    return;
  }
  if (active?.type==='text') {
    if (k==='Escape') { e.preventDefault(); if (active===input) assistant(false); else active.blur(); }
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
  if (k==='Enter' && active.dataset.hero!==undefined && +active.dataset.hero===featureIndex) {
    e.preventDefault();
    document.querySelector('.hero .primary')?.click();
    return;
  }
  if (k==='Enter' && ['BUTTON','SUMMARY'].includes(active.tagName)) return;
  if (active.type==='range' && ['ArrowLeft','ArrowRight','Home','End'].includes(k)) return;
  const run = task=>{ e.preventDefault(); task(); };
  if (k==='Escape' || k==='Backspace') return run(back);
  if (k==='/') return run(()=>assistant(true));
  if (state.power!=='ON') {
    if (k==='Enter' || k===' ') return run(()=>choose('wake'));
    return;
  }
  if (k==='Home') return run(()=>{
    if (!drawer && state.page==='home') $('browse').scrollTo({top:0,behavior:'smooth'});
    else navigate('home');
  });
  if (k.toLowerCase()==='i' && !drawer && !onPlayer() && activeFilm()) {
    return run(()=>{ detailId=activeFilm().id; showDrawer('detail'); });
  }
  if (broadcast() && !drawer) {
    if (k==='Enter') return run(()=>{
      const confirm = $('tunerNotice').querySelector('.primary');
      if (confirm) confirm.click();
      else showDrawer('channels');
    });
    if (k==='ArrowLeft') return run(()=>showDrawer('channels'));
    if (k==='ArrowRight') return run(()=>remote('return_channel',{},true));
  }
  if (k.startsWith('Arrow') && (drawer || !onPlayer())) return run(()=>move(k));
  if (k==='Enter' && !drawer && !onPlayer()) {
    const selector = state.page==='guide' ? '.stations .tuned' : '#browse .primary, #browse .tile';
    return run(()=>document.querySelector(selector)?.click());
  }
  if (/^\d$/.test(k)) return run(()=>digits(k));
  if (typed==='5' && k==='+') {
    return run(()=>{
      clearTimeout(digitTimer);
      typed = '';
      const target = channelByNumber('5+');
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
  pictureOptions = info.picture;
  stations = info.stations || [];
  library = info.programmes;
  genreAliases = info.genre_aliases || {};
  films = new Map(library.map(i=>[i.id,i]));
  featured = highlights(library,films);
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
        scheduleChanged(next)) accept(next,reconnecting || !state);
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
  updateTimer(state);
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
