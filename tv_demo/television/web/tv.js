import {icon} from './icons.js';

import {bar, clock, details, esc, filmCard, genreLabel, hero, highlights, liveCard, previewFeature,
  shelves, stationTile, stopTeaser, timecode} from './programmes.js';
import {collection, collectionTarget, selectedProgramme, selectSubject} from './collections.js';
import {BroadcastPlayer, drawBroadcast, holdBroadcast, liveFormat, releaseBroadcast, resumeBroadcast,
  sources, visitProvider} from './broadcast.js';
import {guideSection, guideTarget, mountGuide, stopPreview, takePreview, updateGuide} from './guide.js';
import {timerPanel, updateTimer} from './timer.js';
import {mountWeather} from './weather.js';
import {matchesChannel, mountChannelPicker} from './channel_picker.js';

const $ = id => document.getElementById(id);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const screen = $('screen'), video = $('video'), input = $('command');
const now = () => Date.now()/1000;
let state, stations = [], library = [], films = new Map(), featured = [], featureId = '';
const currentFeature = () => films.get(featureId) || featured[0];
let pictureOptions, genreAliases = {};
let platform = {}, desktopWindow;
let drawer = '', lastFocus, lastBrowse = 'home', genre = '', myTab = 'favorites', search = '';
const drawerTrail = [];
let updateDial;
let browseOffset = 0, railOffsets = {}, selectedFilm = '', detailId = '';
let nextGenre = '', nextTab = '', previousTile = null;
let modelName = '', processing = false, listening = false, reconnecting = false;
const modes = {pure:'纯模型', guarded:'模型 + 规则'};
let assistantMode = 'pure', assistantScope = 'auto', comparing = '', connected = false, loadingModel = false;
let followWeather = '';
let idleTimer, feedbackTimer, meterTimer, typed = '', digitTimer, dragging = false;
let commands = Promise.resolve(), playbackRequest = 0, mutedByBrowser = false;
const activeFilm = () => {
  if (state?.power!=='ON' || state.playing.mode==='broadcast') return;
  if (state?.playing?.id) return films.get(state.playing.id);
  if (drawer==='detail') return films.get(detailId);
  const selection = selectedProgramme(state?.page);
  if (selection) return films.get(selection);
  if (selectedFilm===null) return; // A channel tile has focus, not the home feature.
  const list = $$('#browse [data-film]');
  const current = list.find(el=>el.dataset.film === selectedFilm);
  if (current) return films.get(current.dataset.film);
  if (state?.page === 'home') return currentFeature();
  if (list.length === 1 && state.page!=='guide') return films.get(list[0].dataset.film);
};
const onPlayer = () => state?.page === 'player' && state?.power === 'ON';
// Send only a visible catalogue id. Coalesce repeats from fast arrow-key moves,
// and serialize with remote actions so a late selection cannot replace a new page.
let queuedFocus = false;
function syncFocus() {
  if (queuedFocus) return;
  queuedFocus = true;
  commands = commands.then(async ()=>{
    queuedFocus = false;
    if (onPlayer() || state?.power!=='ON') return;
    const id = activeFilm()?.id || '', rev = state.rev;
    if (id===state.focus) return;
    const result = await api('focus',{id,rev});
    if (result.ok && rev===state.rev) state.focus = result.focus;
  }).catch(problem);
}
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
  clearTimeout(feedbackTimer);
  $('playChoices').querySelector('p').textContent = genres ? '可以重新输入片名，或选个分类随机播放' : '可以重新输入，或手动操作';
  $('choiceGrid').classList.toggle('manualKeys',!genres);
  $('choiceGrid').innerHTML = buttons.join('');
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
function assistantReply(trace) {
  if (trace.stage!=='arguments' || !trace.plan) return trace.reply;
  const {功能:feature,操作:action,参数:value} = trace.plan;
  const arg = value && value.length<=24 ? '「'+value+'」' : '';
  if (action==='定时关机') return '未设置定时 · 助手给出的时长'+arg+'无效';
  if (feature==='频道') return '未执行 · 无法匹配助手给出的频道'+arg;
  if (feature==='播放' && action==='播放' && arg) return '未播放 · 无法按片名或分类匹配'+arg;
  return trace.reply;
}
function refreshModes() {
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
function assistant(show, city='') {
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
  await commands;
  try {
    const data = await api('agent', {text, mode, scope:assistantScope, weather_id:weatherId, weather_followup:weatherFollowup,
      focus:activeFilm()?.id || '', playhead:playhead()});
    accept(data.state);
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

const card = item=>filmCard(item,state.resume);
const channelCard = channel=>liveCard(channel,films);

function home() {
  if (!featured.length) return `<section class="liveIntro"><h1>电视直播</h1>
    <button class="basic primary" data-ui="surf">${icon('play')}随便看</button>
    <button class="basic" data-ui="import">${icon('plus')}添加本地影片</button></section>` +
    shelves(state,library,films,stations);
  return hero(featured,currentFeature(),state) + shelves(state,library,films,stations);
}
// Expanded labels are an overlay. Remember the original tile so Right or
// Back can close the rail without losing the current movie or shelf offset.
const sidebar = document.querySelector('.sidebar');
const sideLayout = matchMedia('(min-width:681px)');
let fromContent;
sidebar.addEventListener('pointerover',event=>{
  if (sideLayout.matches && event.pointerType==='mouse' && event.target.closest('button')) {
    sidebar.classList.add('expanded');
  }
});
sidebar.addEventListener('pointerleave',()=>sidebar.classList.remove('expanded'));
sidebar.addEventListener('click',()=>sidebar.classList.remove('expanded'));
sidebar.addEventListener('focusin',event=>{
  if (!sidebar.contains(event.relatedTarget)) {
    stopTeaser();
    fromContent = event.relatedTarget?.closest('#browse') ? event.relatedTarget : null;
  }
});
function enterContent(restore) {
  sidebar.classList.remove('expanded');
  const previous = restore && fromContent?.isConnected && fromContent.offsetWidth ? fromContent : null;
  const target = previous || $('browse').querySelector(
    '#searchField,.guideTabs .current,.docFilters [aria-pressed=true],.primary,.filters .current,.tile'
  ) || $('browse').querySelector('button');
  if (target) focusTile(target);
  else document.activeElement.blur();
}
function moveSidebar(key, here) {
  const buttons = focusables(sidebar);
  if (key==='ArrowRight') return enterContent(true);
  const target = buttons[buttons.indexOf(here)+(key==='ArrowDown'?1:key==='ArrowUp'?-1:0)];
  if (target) target.focus({preventScroll:true});
}
function atLeftEdge(here) {
  if (here===document.body) return true;
  if (!here.closest('#browse')) return false;
  if (here.closest('.rail')) return here===here.closest('.rail').querySelector('.tile,[data-pick]');
  if (here.closest('.grid')) return here.getBoundingClientRect().left<=here.closest('.grid').getBoundingClientRect().left+2;
  return here.matches('.actions button:first-child,.liveIntro button:first-of-type,.filters button:first-child,'+
    '.guideTabs button:first-child,.docFilters button:first-child,.epgSide button');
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
  syncFocus();
  const normalize = s=>s.normalize('NFKC').replace(/\s+/g,'').toLowerCase();
  const q = normalize(search);
  const matches = library.filter(item=>item.genre===genreAliases[q] ||
    normalize([item.title,item.genre,item.tags,item.synopsis].join(' ')).includes(q));
  const network = stations.filter(ch=>matchesChannel(ch,q));
  const channels = state.guide.filter(ch=>matchesChannel(ch,q));
  const topics = ['动画','科幻','旅行','体育','美食','海洋','太空','音乐']
    .filter(key=>library.some(item=>[item.tags,item.genre].join(' ').includes(key)));
  const topicsRow = q ? '' : `<div class="filters suggestions">${topics.map(k=>`<button data-topic="${k}">${k}</button>`).join('')}</div>`;
  $('matches').innerHTML = topicsRow + `<div class="grid">${(q ? network.map(stationCard).join('')+channels.map(ch=>channelCard(ch)).join('') : '') + matches.map(card).join('')}</div>` +
    (!matches.length && !channels.length && !network.length ? empty('没有匹配的节目', '可以换个片名、频道名或类型再试。') : '');
}
function renderBrowse(focusSearch = false) {
  const root = $('browse'), page = state.page;
  syncFocus();
  let title, detail, content;
  stopPreview(!onPlayer() && state.power==='ON' && state.wifi_enabled);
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
// A refresh replaces the DOM. Keep the selected copy of a title (the same
// film may also be on the billboard and in a different row).
function rememberTile(el) {
  if (!el?.closest('#browse')) return null;
  const prop = ['pick','playGenre','channel','film','favorite','detail','hero'].find(k=>el.dataset[k]);
  if (!prop) return null;
  return {id:el.dataset[prop],prop,rail:el.closest('.rail')?.id || '',keyboard:el.matches(':focus-visible')};
}
function findTile(saved) {
  return $$('button',$('browse')).find(b=>b.dataset[saved.prop]===saved.id &&
    (b.closest('.rail')?.id || '')===saved.rail);
}
function accept(next, refresh = false) {
  if (state && next.rev < state.rev && !reconnecting) return;
  const prev = state;
  const pageChanged = prev?.page !== next.page;
  if (pageChanged || next.power!=='ON') { dismissChoices(); clearHandTarget(); }
  const sourceChanged = prev?.playing.id !== next.playing.id ||
    (next.playing.mode==='live' && Math.abs(prev?.playing.start-next.playing.start)>.2) ||
    prev?.playing.serial !== next.playing.serial || prev?.channel !== next.channel;
  const favoritesChanged = JSON.stringify(prev?.favorites) !== JSON.stringify(next.favorites) ||
    JSON.stringify(prev?.saved_stations) !== JSON.stringify(next.saved_stations);
  const guideChanged = scheduleChanged(next);
  state = next;
  if (!next.wifi_enabled || next.power!=='ON') releaseBroadcast();
  else if (!onPlayer() && prev?.playing.mode==='broadcast') holdBroadcast(player);
  const preview = broadcast() && next.wifi_enabled && !next.playing.paused &&
    (pageChanged || sourceChanged || refresh) ? takePreview(station()) || resumeBroadcast(station()) : null;
  if (onPlayer()) releaseBroadcast();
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
  // After a film ends the server remembers its original search, but the viewer
  // may have narrowed those results locally before starting playback.
  if (next.page==='search' && ((!returning && pageChanged) || prev?.keyword !== next.keyword)) search = next.keyword;
  screen.dataset.view = next.page;
  screen.dataset.picture = next.picture_mode;
  screen.dataset.fit = next.picture_fit;
  screen.classList.toggle('offline', !next.wifi_enabled);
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
    const keep = favoritesChanged && !pageChanged && rememberTile(drawer==='detail'?lastFocus:document.activeElement);
    if (next.power==='ON') renderBrowse(pageChanged);
    if (keep) {
      const el = findTile(keep);
      if (drawer==='detail') lastFocus = el;
      else if (keep.keyboard) el?.focus({preventScroll:true});
    }
    if (returning) {
      $('browse').scrollTop = browseOffset;
      $$('#browse .rail').forEach(r=>{ r.scrollLeft = railOffsets[r.id] || 0; });
      if (previousTile?.keyboard) {
        const el = findTile(previousTile);
        if (el) focusTile(el);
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
  if (['settings','picture','remote','developer','records'].includes(drawer)) updateSettings();
  if (drawer==='channels' && (guideChanged || favoritesChanged || prev?.channel!==next.channel || pageChanged)) {
    updateDial?.(state);
    tickBars();
  }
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
    if (data.ok && serial===state.playing.serial) acceptSignal(data);
  }).catch(problem);
});

function acceptSignal(data) {
  accept(data.state);
  if (drawer!=='records' || !data.receipt) return;
  const label = document.querySelector(`[data-receipt-serial="${data.serial}"]`);
  if (!label) return;
  label.textContent = receiptText(data.receipt, data.resolution);
  // A viewer may already be reading the details when the first frame arrives.
  // Patch the two fields in place to keep the drawer open and preserve focus.
  const detail = label.closest('.traceProfile').querySelector('[data-trace]');
  detail.textContent = JSON.stringify({...JSON.parse(detail.textContent),
    receipt:data.receipt, reception:data.reception},null,2);
}
let localReception = '', frameWatch = 0;
function localSignal(signal,frames) {
  if (!onPlayer() || broadcast() || state.playing.paused || signal===localReception) return;
  const {id,serial} = state.playing;
  const body = {id,serial,signal,frames,width:video.videoWidth,height:video.videoHeight};
  if (state.playing.mode==='vod' && video.readyState>=1 && !video.seeking && Number.isFinite(video.currentTime)) {
    body.position = video.currentTime;
  }
  if (signal==='playing' && (video.paused || !body.width || !body.height || video.seeking)) return;
  localReception = signal;
  commands = commands.then(async ()=>{
    if (serial!==state.playing.serial || id!==state.playing.id) return;
    const data = await api('signal',body);
    if (data.ok && serial===state.playing.serial && id===state.playing.id) acceptSignal(data);
  }).catch(problem);
}
function confirmFrame() {
  if (!video.requestVideoFrameCallback || frameWatch || localReception==='playing') return;
  const token = playbackRequest;
  frameWatch = video.requestVideoFrameCallback((_,info)=>{
    frameWatch = 0;
    if (token===playbackRequest && info.presentedFrames>0) localSignal('playing',info.presentedFrames);
  });
}
function clearFrame() {
  if (frameWatch) video.cancelVideoFrameCallback(frameWatch);
  frameWatch = 0;
  localReception = '';
}
function clearLocal() {
  clearFrame();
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
    el.style.setProperty('--level',el.value+'%');
  });
}
function videoNote(text, action) {
  $('videoNotice').hidden = !text;
  $('videoNotice').innerHTML = action ? `<button data-ui="${action}">${icon('play')}${esc(text)}</button>` : esc(text);
}
function loadVideo() {
  const token = ++playbackRequest;
  clearFrame();
  const p = state.playing, item = films.get(p.id);
  if (!item) {
    localSignal('failed');
    return videoNote('节目暂不可用');
  }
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
      if (token===playbackRequest) confirmFrame();
    } catch (e) {
      if (token !== playbackRequest || e.name === 'AbortError') return;
      if (e.name === 'NotAllowedError') {
        mutedByBrowser = true;
        syncSound();
        try {
          await video.play();
          videoNote('点击开启声音', 'unlock');
        } catch {
          if (token!==playbackRequest) return;
          localSignal('unlock');
          videoNote('点击开始播放', 'unlock');
        }
      } else {
        localSignal('failed');
        videoNote('视频无法播放，请检查媒体格式');
      }
    }
  };
  if (video.getAttribute('src') !== item.video) {
    positionSlider(p.position,item.seconds || 1);
    $('elapsed').textContent = timecode(p.position);
    $('total').textContent = item.seconds ? timecode(item.seconds) : '--:--';
    video.poster = item.cover || '';
    video.src = item.video;
    video.load();
  }
  if (video.readyState >= 1) start();
  else video.onloadedmetadata = start;
}
video.onerror = () => {
  if (!video.hasAttribute('src') || !video.error) return;
  localSignal('failed');
  videoNote('节目文件无法打开，请切换节目');
};
video.onwaiting = () => {
  if (!video.paused && !video.error && localReception==='playing') localSignal('waiting');
};
// WebViews can suspend media independently of the simulated TV (for instance
// when its window is minimised). Do not report playing over a frozen frame.
function suspended() {
  return onPlayer() && !broadcast() && !state.playing.paused && video.paused && !video.ended &&
    !video.error && video.readyState>=1;
}
video.onpause = () => {
  if (suspended()) {
    localSignal('unlock');
    paint($('playToggle'),'play');
    videoNote('继续观看','unlock');
  }
};
video.onplaying = () => {
  if (onPlayer() && !broadcast() && !state.playing.paused) {
    confirmFrame();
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
function positionSlider(position, duration) {
  const seek = $('seek');
  seek.max = duration;
  seek.value = position;
  seek.style.setProperty('--level',100*seek.value/seek.max+'%');
}
function renderPosition() {
  if (!onPlayer() || broadcast() || dragging) return;
  const len = video.duration || films.get(state.playing.id)?.seconds;
  if (!Number.isFinite(len)) return;
  const t = video.currentTime;
  positionSlider(t,len);
  $('elapsed').textContent = timecode(t);
  $('total').textContent = timecode(len);
}
video.ontimeupdate = () => {
  renderPosition();
  if (video.readyState>=2 && !video.paused && localReception!=='playing') {
    if (video.requestVideoFrameCallback) confirmFrame();
    else if (video.currentTime>0) localSignal('playing');
  }
};
$('seek').oninput = e => {
  dragging = true;
  e.target.style.setProperty('--level',100*e.target.value/e.target.max+'%');
  $('elapsed').textContent = timecode(+e.target.value);
  wakeControls();
};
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
  $$('[data-profile]').forEach(el=>{
    el.setAttribute('aria-pressed',String(state.profile[el.dataset.profile]===el.value));
  });
  $$('[data-picture-key]').forEach(el=>{
    el.setAttribute('aria-pressed',String(state[el.dataset.pictureKey]===el.value));
  });
  const toggle = document.querySelector('.handset [data-hand=toggle]');
  if (toggle) paint(toggle, onPlayer() && !state.playing.paused ? 'pause' : 'play');
  if (drawer==='remote') {
    const film = activeFilm();
    const favorite = document.querySelector('.handset [data-hand=favorite]');
    if (favorite) {
      favorite.disabled = !film && !broadcast();
      favorite.setAttribute('aria-pressed',String(broadcast() ? state.saved_stations.includes(state.playing.station)
        : !!film && state.favorites.includes(film.id)));
    }
    if (toggle) toggle.disabled = !onPlayer() && !film && !handTarget()?.dataset.channel;
  }
  $$('[data-hand=forward],[data-hand=rewind]').forEach(el=>{el.disabled=!onPlayer() || broadcast();});
  const mute = document.querySelector('[data-hand=mute]');
  if (mute) mute.setAttribute('aria-pressed',String(state.muted));
  $$('[data-value]').forEach(b=>{ b.textContent = state[b.dataset.value]; });
  $$('[data-switch]').forEach(el=>{
    el.setAttribute('aria-checked', String(state[el.dataset.switch]));
  });
}
function setting(key, title, image) {
  return `<label class="setting">${icon(image)}${title}<input data-setting="${key}" aria-label="${title}" type="range" min="0" max="100" value="${state[key]}" style="--level:${state[key]}%"><b data-value="${key}">${state[key]}</b></label>`;
}
function pictureSetting(key,title) {
  return `<section class="settingGroup"><h3>${title}</h3>
    <div role="group" aria-label="${title}">${pictureOptions[key].map(value=>
      `<button class="entry" data-picture-key="${key}" value="${esc(value)}">${esc(value)}${icon('check')}</button>`).join('')}</div></section>`;
}
function picture() {
  return pictureSetting('picture_mode','画面模式') + pictureSetting('picture_fit','播放比例');
}
function inputSetting(key,title,labels) {
  return `<section class="experiment"><h3>${title}</h3>
    <div role="group" aria-label="${title}">${Object.entries(labels).map(([value,label])=>
      `<button data-profile="${key}" value="${value}">${label}</button>`).join('')}</div></section>`;
}
function menuLink(key,label,glyph,value='') {
  return `<button class="entry menuLink" data-ui="${key}">${icon(glyph)}${label}
    <small>${value}</small>${icon('right')}</button>`;
}
function switchRow(key,label,glyph,field) {
  return `<button class="entry" data-ui="${key}" role="switch" data-switch="${field}">
    ${icon(glyph)}${label}<span class="switch" aria-hidden="true"></span></button>`;
}
function developer() {
  return `<div class="devModel">${icon('ai')}<b id="devStatus"></b></div>` +
    menuLink('records','操作记录与同句对比','list') +
    `<section class="experiment"><h3>助手入口</h3><div role="group" aria-label="助手入口">
      <button data-scope="auto">控屏与问答</button><button data-scope="tv">仅控屏</button>
    </div><p class="fine">仅控屏跳过问答分类，沿用原始电视指令入口，便于复测。</p></section>
    <section class="experiment"><h3>控屏模式</h3>
    <div role="group" aria-label="助手模式">${Object.entries(modes).map(([key,label])=>
      `<button data-mode="${key}">${label}</button>`).join('')}</div>
    <p class="fine modeHelp"></p></section>` +
    inputSetting('observation','控屏时提供的电视状态',{legacy:'基础',compact:'精简',full:'完整'}) +
    inputSetting('history','对话上下文',{clarify:'仅追问',user:'上句原话',none:'不带上文'}) +
    `<details class="notes"><summary>选项说明</summary>
      <p>基础状态只含页面、暂停和静音状态。精简状态加入焦点和在播节目，完整状态还包含音量、画面、进度和定时。</p>
      <p>「仅追问」在助手追问后带入上轮对话。「上句原话」只带入上一条用户指令。「不带上文」每次单独处理。</p>
      <p>上文只限同一模式的连续对话。切换模式或使用遥控器会中断续答。</p>
    </details>`;
}
function settings() {
  return `<section class="settingGroup"><h3>声音与画面</h3>
      ${setting('volume','音量','sound')}
      ${setting('brightness','亮度','sun')}
      ${switchRow('mute','静音','mute','muted')}
      ${menuLink('picture','画面设置','tv','<span data-value="picture_mode"></span> · <span data-value="picture_fit"></span>')}
    </section>
    <section class="settingGroup"><h3>设备与内容</h3>
      ${switchRow('wifi','电视 Wi-Fi','wifi','wifi_enabled')}
      ${menuLink('weather','天气城市','weather',esc(state.weather_city?.name || '未设置'))}
      ${menuLink('remote','遥控器','remote')}
      ${menuLink('import','添加本地影片','plus')}
      ${menuLink('credits','关于与节目来源','info')}
    </section>
    <section class="settingGroup"><h3>电源</h3>
      ${menuLink('timer','定时关机','timer','<span data-remaining></span>')}
      ${btn('standby','待机','moon')}${btn('off','关机','power')}
    </section>
    <div class="labLink">${menuLink('developer','开发者模式','code')}</div>`;
}
function addMedia() {
  return '<p class="fine">把本地视频复制到片库文件夹，文件名会成为片名。推荐使用 H.264 编码的 MP4。</p>' +
    btn('folder', platform.os==='windows' ? '在文件资源管理器中打开片库' :
      platform.os==='macos' ? '在访达中打开片库' : '打开本机片库文件夹','tv') +
    '<p class="fine">复制完成后，点下方按钮。新片可以立即搜索和点播，原有的节目和进度保持不变。</p>' +
    btn('discover','查找新增影片','search');
}
function remoteUI() {
  const key = (name, image, label) => `<button data-hand="${name}" aria-label="${label}" title="${label}">${image ? icon(image) : 'OK'}</button>`;
  return `<div class="handset">
    <div class="handRow">${key('off','power','关机')}${key('assistant','ai','电视助手')}${key('settings','settings','电视设置')}</div>
    <div class="directionPad" role="group" aria-label="方向与确认">
      ${key('up','up','向上')}${key('left','left','向左')}${key('ok','','确认')}${key('right','right','向右')}${key('down','down','向下')}
    </div>
    <div class="handRow">${key('back','back','返回')}${key('home','home','首页')}${key('channels','list','选台')}</div>
    <div class="handRockers">
      <div>${key('volUp','plus','音量加')}<span>音量</span>${key('volDown','minus','音量减')}</div>
      <section>${key('mute','mute','静音')}${key('favorite','heart','收藏')}</section>
      <div>${key('next','up','下一台')}<span>频道</span>${key('prev','down','上一台')}</div>
    </div>
    <div class="handRow">${key('rewind','rewind','快退十秒')}${key('toggle','play','播放或暂停')}${key('forward','forward','快进十秒')}</div>
    <div class="handBrand">SparkLab<b>TV</b></div>
  </div>`;
}

// Point the on-screen remote at the very same buttons as keyboard navigation.
// Only the hand-held key has keyboard focus while the overlay is visible.
function handTarget() {
  return document.querySelector('#display .handTarget') ||
    (state.page==='guide' ? document.querySelector('.stations .tuned') : null) ||
    document.querySelector('#browse .primary, #browse .filters .current, #browse .tile, #browse .grid button') ||
    document.querySelector('nav .current');
}
function clearHandTarget() {
  document.querySelector('#display .handTarget')?.classList.remove('handTarget');
}
function handKey(key) {
  if (key==='toggle' && !onPlayer() && handTarget()?.dataset.channel) return handKey('ok');
  if (key==='next' || key==='prev') return remote('step_channel',{step:key==='next'?1:-1},true);
  if (key==='home') return remote('navigate',{page:'home'});
  if (key==='back') {
    if (onPlayer()) return remote('navigate',{page:lastBrowse,keyword:lastBrowse==='search'?search:''});
    if (state.page!=='home') return remote('navigate',{page:'home'});
    return closeDrawer();
  }
  const arrow = {up:'ArrowUp',left:'ArrowLeft',right:'ArrowRight',down:'ArrowDown'}[key];
  if (key!=='ok' && !arrow) return choose(key);
  if (onPlayer()) {
    if (key==='ok') return choose(broadcast()?'channels':'toggle');
    if (key==='up' || key==='down') return handKey(key==='up'?'next':'prev');
    if (broadcast()) return key==='left' ? choose('channels') : remote('return_channel',{},true);
    return choose(key==='left'?'rewind':'forward');
  }
  const here = handTarget();
  if (!here) return;
  if (key==='ok') {
    closeDrawer();
    return here.click();
  }
  const control = document.activeElement;
  const display = $('display');
  // Make the TV focusable just for the synchronous directional move. This
  // preserves native focusin handlers for the movie and documentary shelves.
  display.inert = false;
  try {
    here.focus({preventScroll:true});
    move(arrow,true);
    const next = document.activeElement;
    if (display.contains(next)) {
      clearHandTarget();
      next.classList.add('handTarget');
      updateSettings();
    }
  } finally {
    display.inert = true;
    control?.focus({preventScroll:true});
  }
}
function credits() {
  const os = {macos:'macOS',windows:'Windows',linux:'Linux'}[platform.os] || '本机';
  const format = liveFormat(video,platform);
  const decoder = {hls:'原生 HLS',mp4:'本机 FFmpeg · MP4',webm:'本机 FFmpeg · WebM'}[format];
  return `<h3>SparkLabTV · ${os}</h3><p class="fine">${decoder?'直播播放方式为 '+decoder+'。':'当前窗口不支持 HLS，请检查本机 FFmpeg 和浏览器。'}可用性受网络、地区和节目版权影响。标有 ↗ 的频道由央视频官方页面提供。本地轮播只使用片库素材。</p>
    <p class="fine">文字指令交给这台电脑上的 ${esc(modelName)}。播放进度和收藏保存在本机。</p>
    <p class="fine">天气预报由 Open-Meteo 提供，城市数据来自 GeoNames，采用 CC BY 4.0 许可。预报及当前天气均为气象模型数据。open-meteo.com</p>
    <div class="divider"></div><h3>网络频道</h3>
    ${stations.filter(ch=>ch.streams.length).map(ch=>`<p class="fine">${esc(ch.name)}　·　${esc(ch.provider)}</p>`).join('')}
    <div class="divider"></div><h3>影片与音乐</h3>` +
    [...new Set(library.map(i=>i.credit))].map(c=>`<p class="fine">${esc(c)}</p>`).join('') +
    `<p class="fine">开放电影保留原片及片尾署名，转码并截取封面。CC BY 2.5、3.0、4.0 和 CC BY-SA 3.0 详见 creativecommons.org/licenses/。实拍选辑选用 Mixkit 免费许可素材，重新剪辑配乐。月球影像来自 svs.gsfc.nasa.gov/3874/。</p>`;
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
    const {comparison} = await api('compare', {comparison_id:comparing,kind});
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

function closeDrawer() {
  if (!drawer) return;
  clearHandTarget();
  drawer = '';
  drawerTrail.length = 0;
  syncFocus();
  updateDial = null;
  $('shade').hidden = true;
  $('shade').removeAttribute('data-panel');
  $('display').inert = $('dock').inert = false;
  if (lastFocus?.isConnected) lastFocus.focus({preventScroll:true});
  wakeControls();
}
async function showDrawer(key, {restore, weatherTrace} = {}) {
  cancelDigits();
  dismissChoices();
  stopTeaser();
  const titles = {weather:weatherTrace?.info.forecast?'天气预报':'天气城市',timer:'定时关机',detail:'影片详情',settings:'电视设置',picture:'画面设置',remote:'遥控器',channels:'选台',developer:'开发者模式',records:'助手与操作记录',credits:'关于 SparkLabTV',import:'添加影片'};
  const content = $('drawerContent');
  const same = drawer === key;
  if (drawer==='remote') clearHandTarget();
  if (!drawer) lastFocus = document.activeElement;
  drawer = key;
  syncFocus();
  updateDial = null;
  wakeControls();
  $('display').inert = $('dock').inert = true;
  $('shade').hidden = false;
  $('shade').dataset.panel = key;
  $('drawerName').textContent = titles[key];
  const up = $('drawerBack');
  up.hidden = !drawerTrail.length;
  if (!up.hidden) up.setAttribute('aria-label','返回' + titles[drawerTrail.at(-1).panel]);
  if (!same) {
    content.scrollTop = 0;
    (up.hidden ? $('drawer').querySelector('[data-ui=close]') : up).focus({preventScroll:true});
  }
  if (key==='weather') {
    let choosing = false;
    mountWeather(content,weatherTrace,state.weather_city,api,async (id,save)=>{
      if (choosing || processing) return;
      choosing = true;
      try {
        if (save) accept((await api('weather',{default:id})).state);
        if (drawer!=='weather') return;
        if (!weatherTrace) return back();
        closeDrawer();
        return ask(weatherTrace.query,id);
      } catch (e) { problem(e); }
      finally { choosing = false; }
    });
  } else if (key === 'channels') {
    updateDial = mountChannelPicker(content,state,stations,films);
    tickBars();
  } else if (key === 'records') {
    content.innerHTML = '<p class="fine">读取中…</p>';
    try {
      const events = await api('events');
      if (drawer === key) {
        content.innerHTML = traceRows(events);
        refreshModes();
      }
    } catch (e) { problem(e); }
  } else {
    content.innerHTML = {settings, picture, developer, remote:remoteUI, credits, import:addMedia,
      timer:timerPanel,detail:()=>details(films.get(detailId),state)}[key]();
    updateTimer(state);
    if (key==='detail' && !same) content.querySelector('.primary').focus({preventScroll:true});
    if (key==='timer') $('setTimer').onsubmit = e=>{ e.preventDefault(); schedule(+$('minutes').value); };
    updateSettings();
    if (key === 'developer') refreshModes();
    if (key === 'remote' && !onPlayer()) handTarget()?.classList.add('handTarget');
    if (restore) {
      content.scrollTop = restore.scroll;
      const trigger = content.querySelector(`[data-ui="${restore.item}"],[data-hand="${restore.item}"]`);
      if (trigger) focusTile(trigger);
    }
  }
}
function schedule(minutes) {
  closeDrawer();
  return remote('set_sleep_timer', {minutes}, true);
}
function navigate(page) {
  closeDrawer();
  return remote('navigate', {page, keyword:page==='search' && state.page==='player' ? search : ''});
}
function back() {
  if (typed) cancelDigits();
  else if (drawerTrail.length) {
    const parent = drawerTrail.pop();
    showDrawer(parent.panel, {restore:parent});
  } else if (drawer) closeDrawer();
  else if (!$('dock').hidden) assistant(false);
  else if (sideLayout.matches && sidebar.contains(document.activeElement)) enterContent(true);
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
  if (['settings','picture','developer','records','credits','channels','remote','import','timer','weather'].includes(key)) {
    if (drawerTrail.at(-1)?.panel===key) return back();
    if (['settings','developer','remote'].includes(drawer) && key!==drawer) {
      drawerTrail.push({panel:drawer, item:key, scroll:$('drawerContent').scrollTop});
    }
    return showDrawer(key);
  }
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
    case 'folder': return api('folder',{}).catch(e=>message(e.message,'片库',true,7500));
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
function showFeature(item) {
  const block = document.querySelector('.hero');
  if (!block || !item) return;
  featureId = item.id;
  if (block.querySelector('.heroScene').dataset.art!==item.id) block.outerHTML = hero(featured,item,state);
  if ($('browse').scrollTop<=20) previewFeature(item);
}
function pickFeature(i, focus) {
  const index = (i + featured.length)%featured.length;
  selectedFilm = '';
  showFeature(featured[index]);
  syncFocus();
  if (focus) document.querySelector('.steps [aria-pressed=true]').focus({preventScroll:true});
}
let hoverDelay;
function trackSelection(el, pointer=false) {
  clearTimeout(hoverDelay);
  const d = el.dataset;
  if (el.closest('.hero + .shelf .cardFrame') && !$('display').inert) {
    // Keep the assistant and the artwork on the same title while the pointer
    // crosses a row. Remote keys and clicks take effect immediately.
    if (pointer && $('browse').scrollTop<=20) {
      hoverDelay = setTimeout(()=>{
        if (el.isConnected && el.matches(':hover') && !drawer && state.page==='home' && $('browse').scrollTop<=20) {
          trackSelection(el);
        }
      },220);
      return;
    }
    if (!pointer) showFeature(films.get(d.film || d.detail));
  }
  if (d.channel) {
    stopTeaser();
    selectedFilm = null;
  } else selectedFilm = d.film || d.detail || d.favorite || featured[d.hero]?.id || '';
  syncFocus();
}
$('browse').addEventListener('focusin',e=>trackSelection(e.target));
$('browse').addEventListener('pointerover',e=>{
  const el = e.target.closest('[data-film],[data-detail],[data-favorite],[data-channel],[data-hero]');
  if (el && e.pointerType==='mouse' && !el.contains(e.relatedTarget)) trackSelection(el,true);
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
  if (d.followWeather) return assistant(true,d.followWeather);
  if (d.hand) return handKey(d.hand);
  if (d.scope) {
    assistantScope = d.scope;
    refreshModes();
    return;
  }
  if (d.resumeSerial) {
    if (Number(d.resumeSerial)===state.playing.serial && state.playing.paused) return remote('resume',{},true);
    return message('播放状态已改变，请重新选择');
  }
  if (d.minutes) return schedule(+d.minutes);
  if (d.scroll) {
    const rail = el.closest('.shelf').querySelector('.rail');
    return rail.scrollBy({left:+d.scroll*rail.clientWidth*.78,behavior:'smooth'});
  }
  if (d.mode) return selectMode(d.mode);
  if (d.pictureKey) return remote('set_picture',{[d.pictureKey]:el.value});
  if (d.profile) {
    commands = commands.then(async ()=>{
      state.profile = await api('profile',{[d.profile]:el.value});
      updateSettings();
    }).catch(problem);
    return;
  }
  if (d.playGenre) {
    previousTile = rememberTile(el);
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
  if (d.detail) { selectedFilm=detailId=d.detail; return showDrawer('detail'); }
  if (d.favorite) {
    const origin = drawer, keyboard = el.matches(':focus-visible');
    return remote('favorite',{id:d.favorite,enabled:!state.favorites.includes(d.favorite)},true).then(()=>{
      if (origin==='detail' && drawer==='detail') {
        showDrawer('detail');
        if (keyboard) $('drawerContent').querySelector('[data-favorite]')?.focus({preventScroll:true});
      }
    });
  }
  if (d.film || d.channel || d.restart) {
    if (!onPlayer()) previousTile = rememberTile(drawer==='detail'?lastFocus:el);
    closeDrawer();
  }
  if (d.restart) return remote('watch',{id:d.restart,start_over:true});
  if (d.compare) return compareTurn(el);
  if (d.ui) return choose(d.ui);
  if (d.page) {
    const enter = sideLayout.matches && sidebar.contains(el) && el.matches(':focus-visible');
    if (d.page==='guide' && state.page!=='guide') guideSection();
    if (d.page===state.page) {
      $('browse').scrollTo({top:0,behavior:'smooth'});
      if (d.page==='library' && genre) { genre=''; renderBrowse(); }
      if (enter) enterContent(false);
      return;
    }
    return navigate(d.page).then(()=>{
      if (enter && !drawer && state.page===d.page && sidebar.contains(document.activeElement)) enterContent(false);
    });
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
  e.target.style.setProperty('--level',value+'%');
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
  // Repeated remote presses must never leave the highlighted row off screen.
  const behavior = (drawer || matchMedia('(prefers-reduced-motion: reduce)').matches) ? 'auto' : 'smooth';
  target.scrollIntoView({block:'nearest',inline:'nearest',behavior});
}
function shelfTarget(key, here) {
  const hero = here.closest('.hero');
  if (hero && key==='ArrowDown') {
    const options = $$('.tile',hero.nextElementSibling);
    return options.find(el=>el.dataset.film===featureId) || options[0];
  }
  if (hero && key==='ArrowUp') return document.querySelector(sideLayout.matches?'.indicators .askKey':'nav .current');
  if (hero && key==='ArrowRight') return here.nextElementSibling ||
    hero.querySelector('[data-hero][aria-pressed=true]') || hero.querySelector('[data-hero]') || here;
  if (hero && key==='ArrowLeft') return here.previousElementSibling || here;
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
function move(key, fromHand=false) {
  const panel = drawer && !fromHand;
  const root = fromHand ? $('display') : panel ? $('drawer') : screen;
  const items = focusables(root).filter(el=>!el.matches('.cardInfo'));
  const here = document.activeElement;
  if (panel && key==='ArrowRight' && here.matches('.menuLink')) return here.click();
  if (drawer==='detail') {
    const play = root.querySelector('.primary');
    if (key==='ArrowUp') return focusTile(here.matches('[data-restart]') ? play : root.querySelector('[data-ui=close]'));
    if (key==='ArrowDown') return focusTile(here.closest('.drawerTop') ? play : root.querySelector('[data-restart]') || here);
    if (here.closest('.actions')) focusTile(key==='ArrowRight' ? root.querySelector('[data-favorite]') : play);
    return;
  }
  if (drawer==='settings' || drawer==='picture') {
    // These rows form one vertical list, including the two range controls.
    if (key==='ArrowDown' || key==='ArrowUp') {
      const rows = focusables($('drawerContent'));
      const from = rows.indexOf(here);
      const top = drawerTrail.length ? $('drawerBack') : items[0];
      const target = key==='ArrowDown' ? rows[from+1] : rows[from-1] || top;
      if (target) focusTile(target);
      return;
    }
    if (!here.closest('.drawerTop')) {
      if (key==='ArrowLeft' && drawer==='picture') back();
      return;
    }
  }
  if (!panel) {
    if (sideLayout.matches) {
      if (sidebar.contains(here)) return moveSidebar(key,here);
      if (key==='ArrowLeft' && atLeftEdge(here)) return focusTile(document.querySelector('nav .current'));
    }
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
    const initial = panel ? items[0] : document.querySelector('#browse .primary, #browse .tile') ||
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
function cancelDigits() {
  if (!typed) return;
  clearTimeout(digitTimer);
  typed = '';
  message('');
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
    if (k==='Escape') { e.preventDefault(); back(); }
    return;
  }
  if (active?.type==='text') {
    if (k==='Escape') {
      e.preventDefault();
      if (active===input) assistant(false);
      else if (drawer) back();
      else active.blur();
    }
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
  if (k==='Enter' && active.dataset.hero!==undefined && featured[+active.dataset.hero]===currentFeature()) {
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
  if (/^\d$/.test(k)) {
    if (drawer==='channels') {
      const field = $('dialQuery');
      return run(()=>{ field.focus(); field.value=k; field.dispatchEvent(new Event('input')); });
    }
    return run(()=>digits(k));
  }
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
  speechUpdate('error', '此窗口暂时无法使用本地中文听写，请用键盘输入。');
}

let checkingModel = false;
async function refreshModel() {
  if (checkingModel) return;
  checkingModel = true;
  let online = false;
  try {
    const info = await api('model');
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
let polling = false;
function setLibrary(info) {
  modelName = info.model;
  pictureOptions = info.picture;
  platform = info.platform || {};
  if (platform.managed_window && !desktopWindow && window.EventSource) {
    desktopWindow = new EventSource('/api/window');
  }
  stations = (info.stations || []).map(ch=>({...ch,platform}));
  library = info.programmes;
  genreAliases = info.genre_aliases || {};
  films = new Map(library.map(i=>[i.id,i]));
  featured = highlights(library,films);
  if (!films.has(featureId)) featureId = '';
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
        next.profile.observation!==state.profile.observation || next.profile.history!==state.profile.history ||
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
  if (loadingModel) refreshModel();
  $('clock').textContent = clock(now());
  updateTimer(state);
  if (onPlayer() && state.playing.mode==='live' && state.playing.paused && now()-state.time>1) {
    $('goLive').hidden = false;
  }
  tickBars();
  return refresh();
}
const firstScreen = tick();
setInterval(tick, 1000);
setInterval(refreshModel, 5500);
setInterval(savePosition, 4500);
window.addEventListener('pagehide',savePosition);
window.addEventListener('pagehide',()=>{
  desktopWindow?.close();
  desktopWindow=undefined;
  stopPreview();
  releaseBroadcast();
  player.close();
});
window.addEventListener('pageshow',e=>{ if (e.persisted) { reconnecting=true; refresh(); } });
