import {icon} from './icons.js';
import {airBar, art, clock, esc, pad} from './programmes.js';

// One muted decoder serves every channel in the guide. Focusing a row previews
// the airing programme without sending a tune command or changing the TV state.
let chosen = '', frame = '', root, guides, library;

// Keep the remote on the two guide columns, even when a station is off screen.
export function guideTarget(key, here) {
  if (!root) return;
  const current = root.querySelector('.tuned');
  const preview = root.querySelector('.previewBox');
  const surf = root.querySelector('[data-ui="surf"]');
  if (!root.contains(here)) return key==='ArrowDown' ? current : null;
  if (here===surf && key==='ArrowDown') return current;
  if (here.matches('[data-station]')) {
    if (key==='ArrowLeft') return preview;
    if (key==='ArrowRight') return here;
    if (key==='ArrowUp') return here.previousElementSibling || surf;
    return here.nextElementSibling || here;
  }
  if (here.closest('.epgSide')) {
    if (key==='ArrowRight') return current;
    if (key==='ArrowLeft') return here;
    if (key==='ArrowUp') return here===preview ? document.querySelector('nav .current') :
      here.previousElementSibling?.closest('button') || preview;
    return here===preview ? root.querySelector('.upcoming button') || here : here.nextElementSibling || here;
  }
}
export function stopPreview() {
  if (!root) return;
  const player = root.querySelector('video.preview');
  if (player) {
    player.onloadedmetadata = null;
    player.pause();
    player.removeAttribute('src');
    player.load();
  }
  root = null;
  frame = '';
}

function line(ch) {
  const item = library.get(ch.id);
  const next = library.get(ch.next);
  return `<span class="stationNumber">${esc(pad(ch.number))}</span>
    <span class="stationName">${esc(ch.name)}</span>
    <span class="stationNow"><b>${esc(item.title)}</b>${airBar(ch,item)}</span>
    <span class="stationNext">${esc(next.title)}</span>${icon('play')}`;
}

function highlight(channel) {
  const row = guides.find(ch=>ch.name===channel) || guides[0];
  if (!root || !row) return;
  const item = library.get(row.id);
  const id = [row.channel_id,row.id,Math.round(row.start)].join('/');
  if (frame===id) return;
  frame = id;
  chosen = row.name;
  root.querySelectorAll('[data-station]').forEach(el=>{
    el.classList.toggle('tuned',el.dataset.channel===chosen);
    el.setAttribute('aria-pressed',String(el.dataset.channel===chosen));
  });
  const play = root.querySelector('.previewBox');
  play.dataset.channel = chosen;
  play.setAttribute('aria-label','收看当前预览 '+row.name);
  const player = play.querySelector('video');
  const pos = () => Math.min(item.seconds - .05, Math.max(0, Date.now()/1000-row.start));
  player.muted = true;
  player.poster = item.cover;
  player.onloadedmetadata = () => {
    if (frame!==id) return;
    player.currentTime = Math.max(0,pos());
    player.play().catch(()=>{ /* The poster and full player remain selectable. */ });
  };
  player.src = item.video;
  player.load();
  play.querySelector('.previewStation').textContent = row.name;
  play.querySelector('.previewTitle').textContent = item.title;
  play.querySelector('.previewTime').textContent = clock(row.start)+' – '+clock(row.start+item.seconds);
  root.querySelector('.upcoming').innerHTML = row.upcoming.length ?
    '<h3>接下来</h3>'+row.upcoming.map(p=>{
      const movie = library.get(p.id);
      return `<button data-film="${esc(p.id)}" aria-label="点播${esc(movie.title)}">
        <time>${clock(p.start)}</time><span class="epgArt">${art(movie)}</span>
        <b>${esc(movie.title)}</b><small>点播</small></button>`;
    }).join('') : '';
}

export function updateGuide(state, films) {
  if (!root) return;
  guides = state.guide;
  library = films;
  const list = root.querySelector('.stations');
  if (list.children.length !== guides.length) {
    list.innerHTML = guides.map(ch=>`<button data-channel="${esc(ch.name)}" data-station
      aria-label="收看${esc(ch.name)}"></button>`).join('');
  }
  [...list.children].forEach((button,i)=>{
    const ch = guides[i];
    const airing = ch.id+'/'+Math.round(ch.start*1000);
    if (button.dataset.show!==airing) {
      button.innerHTML = line(ch);
      button.dataset.show = airing;
    }
  });
  highlight(chosen || state.channel);
}

export function mountGuide(host, state, films) {
  stopPreview();
  root = host;
  root.innerHTML = `<div class="guideHead">
    <h2>电视直播</h2><span>${state.guide.length} 个频道 · 本地模拟播出</span>
    <button class="basic primary" data-ui="surf">${icon('shuffle')}随便看</button>
  </div>
  <div class="guideBody"><div class="epgSide">
    <button class="previewBox">
      <video class="preview" playsinline muted preload="metadata"></video>
      <span class="previewStation"></span>
      <span class="previewCaption"><b class="previewTitle"></b><span class="previewTime"></span></span>
      <span class="previewPlay">${icon('play')}进入直播</span>
    </button>
    <div class="upcoming"></div></div>
    <div class="channelSheet"><div class="stationHead"><span>台号</span><span>频道</span>
      <span>正在播出</span><span>下一档</span></div><div class="stations"></div></div></div>`;
  if (state.guide.some(c=>c.name===state.channel)) chosen = state.channel;
  updateGuide(state,films);
  const list = root.querySelector('.stations');
  const pick = e=>{
    const entry = e.target.closest('[data-station]');
    if (entry && entry.dataset.channel!==chosen) highlight(entry.dataset.channel);
  };
  list.addEventListener('focusin',pick);
  list.addEventListener('pointermove',e=>{ if (e.pointerType==='mouse') pick(e); });
  const active = list.querySelector('.tuned');
  if (active) list.scrollTop = Math.max(0,active.offsetTop-list.clientHeight/2);
}
