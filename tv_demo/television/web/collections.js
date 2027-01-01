import {icon} from './icons.js';
import {art, bar, esc, featureActions, filmTitle, metadata, screenTitle, timecode} from './programmes.js';

// A programme may appear here and in the library. Neither section writes
// the library filter. Changing a selection never starts playback.
const subjects = [
  ['野生动物',['wild','elephants','birds']], ['山川大地',['alps','lava','rain','dunes']],
  ['海洋世界',['reef','sharks','shore']], ['宇宙探索',['earth','luna']]
];
const docOrder = subjects.flatMap(([,ids])=>ids);
const selected = {movies:'',documentaries:''};
let topic = '';

function feature(item, state, movie) {
  return `<div class="collectionArt">${art(item,'hero')}</div>
    <div class="collectionInfo">
      ${movie?'<h1>电影</h1>':''}
      <h2 class="${!item.title_art && item.title.length>8?'long':''}">${movie || item.personal || item.title_art ? filmTitle(item) : esc(item.title)}</h2>
      <div class="meta">${metadata(item)}</div>
      ${item.synopsis?`<p>${esc(item.synopsis)}</p>`:''}
      ${featureActions(item,state)}
    </div>`;
}

function option(item, state, movie) {
  const previous = item.previous || item;
  const progress = state.resume[previous.id];
  const elapsed = progress && previous.seconds ? bar(100*progress/previous.seconds) : '';
  return `<button class="collectionItem" data-pick="${esc(item.id)}" data-film="${esc(item.id)}"
      aria-label="${item.show?'选集':'播放'}${esc(item.title)}" aria-pressed="${selected[state.page]===item.id}">
    <span class="collectionThumb">${art(item)}${elapsed}
      ${item.show?`<time>共 ${item.count} 集</time>`:item.seconds?`<time>${timecode(item.seconds)}</time>`:''}
    </span>
    <span class="itemLine"><b>${esc(screenTitle(item))}</b>
      ${movie?'':`<span>${progress?'已看 '+timecode(progress):esc(item.synopsis || item.summary)}</span>`}
    </span></button>`;
}

export function selectedProgramme(page) {
  return selected[page];
}

export function collection(root, state, library) {
  const movie = state.page==='movies';
  const title = movie?'电影':'纪录片';
  const entries = library.filter(p=>p.genre===(movie?'电影':'纪实'));
  if (!entries.length) {
    selected[state.page] = '';
    root.innerHTML = `<section class="section"><h1>${title}</h1>
      <div class="empty"><h2>暂无${title}</h2><button class="basic primary" data-page="library">前往片库</button></div></section>`;
    return;
  }
  let list = entries;
  const sections = subjects.filter(([,ids])=>entries.some(p=>ids.includes(p.id)));
  if (!movie) {
    // Keep the built-in thematic order behind viewer imports.
    const rank = item=>item.personal ? -1 : docOrder.includes(item.id) ? docOrder.indexOf(item.id) : docOrder.length;
    entries.sort((a,b)=>rank(a)-rank(b));
    const group = sections.find(([name])=>name===topic);
    if (group) list = entries.filter(p=>group[1].includes(p.id));
    else topic = '';
  }
  const start = list.find(p=>p.id===selected[state.page]) || list[0];
  selected[state.page] = start.id;
  const stage = `<div class="collectionStage">${feature(start,state,movie)}</div>`;
  const items = list.map(item=>option(item,state,movie)).join('');
  if (movie) {
    root.innerHTML = `<section class="movieTheatre" aria-label="电影">
      ${stage}
      <div class="shelf">
        <div class="rowTitle"><h3>全部电影</h3><span>${entries.length} 部</span>
          <button class="surf" data-play-genre="电影">${icon('shuffle')}随便看</button>
          <div class="railArrows">
            <button data-scroll="-1" aria-label="上一组电影">${icon('left')}</button>
            <button data-scroll="1" aria-label="下一组电影">${icon('right')}</button>
          </div>
        </div>
        <div class="rail" id="movieRail">${items}</div>
      </div></section>`;
  } else {
    const filters = [['','全部'],...sections.map(([name])=>[name,name])];
    root.innerHTML = `<section class="documentaries" aria-label="纪录片">
      <div class="docHead"><h1>纪录片</h1>
        <div class="docFilters" role="group" aria-label="纪录片主题">
          ${filters.map(([key,label])=>`<button data-subject="${key}" aria-pressed="${key===topic}">${label}</button>`).join('')}
        </div><span>${list.length} 部</span></div>
      <div class="docBody">${stage}<div class="docList">${items}</div></div>
    </section>`;
  }
  const panel = root.firstElementChild;
  const stageNode = panel.querySelector('.collectionStage');
  const buttons = [...panel.querySelectorAll('[data-pick]')];
  function pick(event) {
    const button = event.target.closest('[data-pick]');
    if (!button || button.getAttribute('aria-pressed')==='true') return;
    const item = list.find(p=>p.id===button.dataset.pick);
    selected[state.page] = item.id;
    for (const b of buttons) b.setAttribute('aria-pressed',String(b===button));
    stageNode.innerHTML = feature(item,state,movie);
  }
  panel.addEventListener('focusin',pick);
  panel.addEventListener('pointerover',e=>{ if (e.pointerType==='mouse') pick(e); });
  // Reveal a selection restored after returning from playback without moving
  // the outer page or stealing focus from the TV navigation.
  const b = buttons.find(el=>el.dataset.pick===start.id);
  const tray = b.parentElement;
  if (movie) tray.scrollLeft = Math.max(0,b.offsetLeft-(tray.clientWidth-b.offsetWidth)/2);
  else tray.scrollTop = Math.max(0,b.offsetTop-(tray.clientHeight-b.offsetHeight)/2);
}

export function selectSubject(value) {
  topic = value;
}

export function resetCollections() {
  selected.movies = selected.documentaries = topic = '';
}

export function collectionTarget(key, here) {
  const block = document.querySelector('#browse .movieTheatre, #browse .documentaries');
  if (!block) return;
  const active = block.querySelector('[data-pick][aria-pressed=true]');
  const tab = block.querySelector('[data-subject][aria-pressed=true]');
  const play = block.querySelector('.primary');
  const top = document.querySelector('nav .current');
  const random = block.querySelector('[data-play-genre]');
  if (!block.contains(here)) return key==='ArrowDown' ? tab || play : null;
  if (here.hasAttribute('data-subject')) {
    if (key==='ArrowUp') return top;
    if (key==='ArrowDown') return play;
    return (key==='ArrowLeft'?here.previousElementSibling:here.nextElementSibling) || here;
  }
  if (here.hasAttribute('data-pick')) {
    if (tab && key==='ArrowLeft') return play;
    if (tab && key==='ArrowRight') return here;
    if (!tab && key==='ArrowUp') return play;
    if (!tab && key==='ArrowDown') return here;
    if (key==='ArrowUp' || key==='ArrowLeft') return here.previousElementSibling || tab || here;
    return here.nextElementSibling || here;
  }
  if (here===random) {
    if (key==='ArrowDown') return active;
    if (key==='ArrowUp') return play;
  }
  if (here.closest('.actions')) {
    if (key==='ArrowDown') return active;
    if (key==='ArrowUp') return tab || top;
    if (key==='ArrowRight') return here.nextElementSibling || (tab?active:random);
    return here.previousElementSibling || here;
  }
}
