// A focused title owns the controls immediately. Its still is revealed only
// once decoded, leaving the previous frame underneath even on a slow disk.
import {art, esc, filmTarget, filmTitle, heart, metadata} from './programmes.js';
import {animate} from './ui.js';
import {icon} from './icons.js';

function copy(item) {
  const type = item.genre==='动画' ? '精选动画' : item.show ? '热播剧集' :
    item.genre==='纪实' ? '精选纪录片' : item.genre==='电影' ? '精选电影' : '精选'+(item.genre || '节目');
  return `<div class="category"><img src="/logo.svg" alt="">${esc(type)}</div>
    <h1 class="${!item.title_art && item.title.length>7?'long':''}">${filmTitle(item)}</h1>
    <div class="meta">${metadata(item)}</div>
    ${item.synopsis?`<p>${esc(item.synopsis)}</p>`:''}`;
}

const playLabel = (item,state) => item.previous || state.resume[item.id] ? '接着看' : '播放';
const still = item=>item.backdrop || item.cover || item.poster ? art(item,'hero') : '';

export function billboard(item,state) {
  const play = playLabel(item,state);
  return `<section class="hero" aria-label="精选影片">
    <div class="heroScene" data-art="${esc(item.id)}" aria-hidden="true">
      <div class="sceneLayer active">${still(item)}</div><div class="sceneLayer"></div>
    </div>
    <div class="heroText">
      <div class="heroCopy">${copy(item)}</div>
      <div class="actions">
        <button class="basic primary" ${filmTarget(item)} aria-label="${play}${esc(item.title)}">${icon('play')}<span>${play}</span></button>
        <button class="basic info" data-detail="${esc(item.id)}" aria-label="${esc(item.title)}${item.show?'选集':'详情'}">${icon('info')}更多信息</button>
        ${heart(item,state)}
      </div>
    </div>
  </section>`;
}

async function reveal(scene,item) {
  const incoming = scene.querySelector('.sceneLayer:not(.active)');
  scene.querySelector('.active').getAnimations().forEach(animation=>animation.finish());
  incoming.innerHTML = still(item);
  const image = incoming.firstElementChild;
  if (image) {
    try { await image.decode(); }
    catch {
      if (image.parentElement!==incoming) return;
      incoming.replaceChildren();
    }
    if (incoming.firstElementChild && incoming.firstElementChild!==image) return;
  }
  if (!scene.isConnected || scene.dataset.art!==item.id || incoming.classList.contains('active')) return;
  const previous = scene.querySelector('.active');
  // An interrupted dissolve settles on its newest full frame. Never fade both
  // layers to zero, or the canvas will flash through between selections.
  previous.classList.remove('active');
  incoming.classList.add('active');
  animate(incoming,[{opacity:0},{opacity:1}],420);
}

export function updateBillboard(block,item,state) {
  const scene = block.querySelector('.heroScene');
  if (scene.dataset.art===item.id) return;
  scene.dataset.art = item.id;
  reveal(scene,item);
  const text = block.querySelector('.heroCopy');
  text.innerHTML = copy(item);
  animate(text,[{opacity:0,transform:'translateY(8px)'},{opacity:1,transform:'none'}],240);
  const play = block.querySelector('.primary');
  play.dataset.film = item.id;
  if (item.previous) play.dataset.resumeId = item.previous.id;
  else delete play.dataset.resumeId;
  play.setAttribute('aria-label',playLabel(item,state)+item.title);
  play.querySelector('span').textContent = playLabel(item,state);
  const info = block.querySelector('.info');
  info.dataset.detail = item.id;
  info.setAttribute('aria-label',item.title+(item.show?'选集':'详情'));
  const like = block.querySelector('[data-favorite]');
  const saved = state.favorites.includes(item.id);
  like.dataset.favorite = item.id;
  like.setAttribute('aria-pressed',String(saved));
  like.setAttribute('aria-label',(saved?'取消收藏':'收藏')+item.title);
}
