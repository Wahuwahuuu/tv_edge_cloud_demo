import {icon} from './icons.js';
import {airBar, art, clock, esc, pad} from './programmes.js';
import {BroadcastPlayer, dropDecoder, heldStation, holdBroadcast, resumeBroadcast, reception, sources} from './broadcast.js';

let chosen = '', frame = '', root, guides, library, groups, state;
let section = 'direct', preview;
const lastSelection = new Map();

export function guideSection(key='direct') {
  section = key;
  chosen = '';
}

export function guideTarget(key, here) {
  if (!root) return;
  const current = root.querySelector('.tuned');
  const box = root.querySelector('.previewBox');
  const tab = root.querySelector('[data-guide].current');
  const surf = root.querySelector('[data-ui="surf"]');
  const dial = root.querySelector('[data-ui="channels"]');
  if (!root.contains(here)) return key==='ArrowDown' ? tab : null;
  if (here===surf || here===dial) {
    if (key==='ArrowDown') return current || tab;
    if (key==='ArrowLeft') return here===surf ? dial : tab;
    if (key==='ArrowRight') return surf;
    if (key==='ArrowUp') return document.querySelector('nav .current');
  }
  if (here.matches('[data-guide]')) {
    if (key==='ArrowDown') return current || here;
    if (key==='ArrowUp') return document.querySelector('nav .current');
    if (key==='ArrowLeft') return here.previousElementSibling || here;
    if (key==='ArrowRight') return here.nextElementSibling || dial;
  }
  if (here.matches('[data-station]')) {
    if (key==='ArrowLeft') return box;
    if (key==='ArrowRight') return here;
    if (key==='ArrowUp') return here.previousElementSibling || tab;
    return here.nextElementSibling || here;
  }
  if (here.closest('.epgSide')) {
    if (key==='ArrowRight') return current;
    if (key==='ArrowLeft') return here;
    if (key==='ArrowUp') return here===box ? tab : here.previousElementSibling?.closest('button') || box;
    return here===box ? root.querySelector('.upcoming button') || here : here.nextElementSibling || here;
  }
}

function release(keep, switching=false) {
  if (keep) holdBroadcast(preview,switching);
  preview?.close();
  preview = null;
  dropDecoder(root?.querySelector('video.preview'));
  frame = '';
}

export function stopPreview(keep=false) {
  release(keep);
  root = null;
}

export function takePreview(channel) {
  const v = preview?.video;
  if (!v || v.error || v.ended || v.dataset.streamFailed || channel?.name!==chosen || channel.channel_id!==v.dataset.station) return;
  return preview.detach();
}

function line(ch) {
  const leading = `<span class="stationNumber">${esc(pad(ch.number))}</span>
    <span class="stationName">${esc(ch.name)}</span>`;
  if (ch.provider) {
    const badge = state.saved_stations.includes(ch.channel_id) ? '<span class="onAirHeart">'+icon('heart')+'</span>' : '';
    return leading + `<span class="stationSource">${esc(ch.provider)}</span>
      <span class="stationNext">${badge}${ch.portal?'网站 ↗':esc(ch.group)}</span>${icon('play')}`;
  }
  const item = library.get(ch.id), next = library.get(ch.next);
  return leading + `<span class="stationNow"><b>${esc(item.title)}</b>${airBar(ch,item)}</span>
    <span class="stationNext">${esc(next.title)}</span>${icon('play')}`;
}

function previewStation(ch, key, box, video) {
  const caption = box.querySelector('.previewTime');
  const tag = box.querySelector('.previewStation');
  const note = box.querySelector('.previewNote');
  const show = (signal,w,h)=>{
    const playing = signal==='playing';
    box.dataset.signal = signal;
    tag.textContent = playing ? (ch.limited?'分时播出':'直播') : ch.portal?'央视频':'电视直播';
    tag.classList.toggle('onAir',playing);
    caption.textContent = ch.portal ? '官方节目单' : ch.provider+(playing?`　·　${h}p`:'');
    note.textContent = playing ? '' : signal==='portal' ? ch.name :
      signal==='failed' ? '信号暂不可用，点频道重试' : reception[signal];
  };
  box.querySelector('.previewTitle').textContent = ch.portal ? pad(ch.number)+'　'+ch.group : ch.name;
  box.querySelector('.previewPlay').innerHTML = ch.portal ? '查看入口 ↗' : icon('play')+'全屏收看';
  root.querySelector('.upcoming').innerHTML = `<div class="previewInfo">
    <strong>${ch.portal?'央视频官网':esc(ch.group)}</strong>
    <span>${ch.portal?'选中频道后，点左侧查看官网入口。可用节目和地区以央视频为准。':
      '单击频道预览，双击或点小窗全屏。遥控器按确认键预览，再按一次全屏。'}</span>
    ${ch.limited?'<span>部分节目不提供网络直播。</span>':''}</div>`;
  if (!state.wifi_enabled) return show('offline');
  if (ch.portal) return show('portal');
  if (video?.readyState>=2 && !video.paused) show('playing',video.videoWidth,video.videoHeight);
  else show('tuning');
  preview = new BroadcastPlayer(box.querySelector('.previewMedia'),(id,...args)=>{
    if (id===frame) show(...args);
  });
  preview.sound(true,0);
  preview.watch(ch,key,{preview:video});
}

function previewLocal(row, key, box) {
  delete box.dataset.signal;
  const item = library.get(row.id);
  const player = document.createElement('video');
  player.className = 'preview';
  player.playsInline = player.muted = true;
  player.poster = item.cover;
  player.onloadedmetadata = () => {
    if (frame!==key) return;
    player.currentTime = Math.min(item.seconds-.05, Math.max(0,Date.now()/1000-row.start));
    player.play().catch(()=>{ /* The movie and the source remain selectable. */ });
  };
  box.querySelector('.previewMedia').append(player);
  player.src = item.video;
  player.load();
  const tag = box.querySelector('.previewStation');
  tag.textContent = '本地轮播　'+row.name;
  tag.classList.remove('onAir');
  box.querySelector('.previewNote').textContent = '';
  box.querySelector('.previewTitle').textContent = item.title;
  box.querySelector('.previewTime').textContent = clock(row.start)+' – '+clock(row.start+item.seconds);
  box.querySelector('.previewPlay').innerHTML = icon('play')+'进入轮播';
  root.querySelector('.upcoming').innerHTML = row.upcoming.length ?
    '<h3>接下来</h3>'+row.upcoming.map(p=>{
      const movie = library.get(p.id);
      return `<button data-film="${esc(p.id)}" aria-label="点播${esc(movie.title)}">
        <time>${clock(p.start)}</time><span class="epgArt">${art(movie)}</span>
        <b>${esc(movie.title)}</b><small>点播</small></button>`;
    }).join('') : '';
}

// Focusing a row never changes the decoder. Mouse clicks select a preview,
// double-click or a second remote OK promote the selection to the TV.
export function selectStation(button, clicks) {
  const channel = button.dataset.channel;
  if (!button.hasAttribute('data-station') || !root?.contains(button)) return false;
  const retry = ['failed','unlock'].includes(root.querySelector('.previewBox').dataset.signal);
  if (channel===chosen && clicks!==1 && !retry) return false;
  if (retry) frame = '';
  highlight(channel);
  return true;
}

function highlight(channel) {
  const row = guides.find(ch=>ch.name===channel) || guides[0];
  if (!root || !row) return;
  const id = [row.channel_id,row.id,row.start?Math.round(row.start):state.wifi_enabled].join('/');
  chosen = row.name;
  lastSelection.set(section,chosen);
  root.querySelectorAll('[data-station]').forEach(el=>{
    el.classList.toggle('tuned',el.dataset.channel===chosen);
    el.setAttribute('aria-pressed',String(el.dataset.channel===chosen));
  });
  if (frame===id) return;
  // Take the previous decoder before parking the current one on A → B → A.
  const video = state.wifi_enabled && row.streams?.length ? resumeBroadcast(row) : null;
  release(state.wifi_enabled,true);
  frame = id;
  const box = root.querySelector('.previewBox');
  box.dataset.channel = chosen;
  box.classList.toggle('external',!!row.portal);
  box.setAttribute('aria-label',(row.portal?'查看央视频入口 ':'收看当前预览 ')+row.name);
  if (row.provider) previewStation(row,id,box,video);
  else previewLocal(row,id,box);
}

function showList() {
  guides = groups[section][1];
  const list = root.querySelector('.stations'), local = section==='local';
  root.querySelectorAll('[data-guide]').forEach(t=>{
    t.classList.toggle('current',t.dataset.guide===section);
    t.setAttribute('aria-pressed',String(t.dataset.guide===section));
  });
  root.querySelector('.guideBody').hidden = !guides.length;
  const empty = root.querySelector('.empty');
  empty.hidden = !!guides.length;
  if (!guides.length) {
    release(state.wifi_enabled);
    empty.textContent = {saved:'在播放画面点按爱心收藏频道',recent:'收看的电视频道会出现在这里',
      local:'请先添加本地影片'}[section] || '暂无频道';
    return;
  }
  root.querySelector('.stationHead').innerHTML = `<span>台号</span><span>频道</span>
      <span>${local?'正在播出':'信号来源'}</span><span>${local?'下一档':'类别'}</span>`;
  const ids = guides.map(c=>c.channel_id).join(' ');
  if (list.dataset.ids!==ids) {
    list.dataset.ids = ids;
    list.innerHTML = guides.map(ch=>`<button data-channel="${esc(ch.name)}" data-station
      aria-label="${ch.portal?'选择官网频道':'预览'}${esc(ch.name)}"></button>`).join('');
  }
  [...list.children].forEach((button,i)=>{
    const ch = guides[i];
    const airing = ch.provider ? String(state.saved_stations.includes(ch.channel_id)) : ch.id+'/'+Math.round(ch.start*1000);
    if (button.dataset.show!==airing) {
      button.innerHTML = line(ch);
      button.dataset.show = airing;
    }
  });
  const parked = heldStation();
  const warm = parked && guides.find(ch=>ch.channel_id===parked);
  highlight(chosen || warm?.name || lastSelection.get(section) || state.channel);
}

export function updateGuide(next, films, stations) {
  if (!root) return;
  state = next;
  library = films;
  groups = {
    direct:['电视直播',stations.filter(s=>s.streams.length)],
    web:['央视 ↗',stations.filter(s=>s.portal && s.group!=='卫视')],
    satellite:['卫视 ↗',stations.filter(s=>s.portal && s.group==='卫视')],
    saved:['收藏',sources(stations,state.saved_stations)],
    recent:['最近',sources(stations,state.recent_stations)],
    local:['本地轮播',state.guide]
  };
  if (!stations.length) section='local';
  const tabs = root.querySelector('.guideTabs');
  if (!tabs.children.length) {
    tabs.innerHTML = Object.entries(groups).map(([key,[label]])=>
      `<button data-guide="${key}">${label}</button>`).join('');
  }
  showList();
}

export function mountGuide(host, next, films, stations) {
  stopPreview();
  chosen = '';
  root = host;
  root.innerHTML = `<div class="guideHead">
    <div class="guideTabs" role="group" aria-label="频道分类"></div>
    <button class="basic dialButton" data-ui="channels" aria-label="搜索选台">${icon('search')}<b>选台</b></button>
    <button class="basic primary" data-ui="surf">${icon('shuffle')}随便看</button>
  </div>
  <div class="guideBody"><div class="epgSide">
    <button class="previewBox">
      <span class="previewMedia"></span><span class="previewNote"></span>
      <span class="previewStation"></span>
      <span class="previewCaption"><b class="previewTitle"></b><span class="previewTime"></span></span>
      <span class="previewPlay"></span>
    </button>
    <div class="upcoming"></div></div>
    <div class="channelSheet"><div class="stationHead"></div><div class="stations"></div></div></div>
    <div class="empty" hidden></div>`;
  updateGuide(next,films,stations);
  const list = root.querySelector('.stations');
  function align() {
    const active = list.querySelector('.tuned');
    if (active) list.scrollTop = Math.max(0,active.offsetTop-list.clientHeight/2);
  }
  root.querySelector('.guideTabs').addEventListener('click',e=>{
    const tab = e.target.closest('[data-guide]');
    if (!tab) return;
    section = tab.dataset.guide;
    chosen = '';
    showList();
    align();
  });
  align();
}
