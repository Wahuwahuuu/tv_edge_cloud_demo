import {billboard, updateBillboard} from './billboard.js';
import {esc, filmCard, shelf} from './programmes.js';

// Collection filters are independent of the main library and of each other.
const subjects = [
  ['野生动物',['wild','elephants','birds']], ['山川大地',['alps','lava','rain','dunes']],
  ['海洋世界',['reef','sharks','shore']], ['宇宙探索',['earth','luna']]
];
const docOrder = subjects.flatMap(([,ids])=>ids);
const selected = {movies:'',documentaries:''};
const filters = {movies:'',documentaries:''};

export const selectedProgramme = page=>selected[page];
export function selectSubject(page,value) {
  filters[page] = value;
}
export function resetCollections() {
  selected.movies = selected.documentaries = filters.movies = filters.documentaries = '';
}

export function collection(root,state,library) {
  const {page} = state;
  const movie = page==='movies', title = movie?'电影':'纪录片';
  const entries = library.filter(p=>p.genre===(movie?'电影':'纪实'));
  if (!entries.length) {
    selected[page] = '';
    root.innerHTML = `<section class="section"><h1>${title}</h1>
      <div class="empty"><h2>暂无${title}</h2><button class="basic primary" data-page="library">前往片库</button></div></section>`;
    return;
  }

  const sections = new Map([['',entries]]);
  const personal = entries.filter(p=>p.personal);
  if (personal.length && personal.length<entries.length) {
    sections.set('我的片库',personal);
    sections.set('精选',entries.filter(p=>!p.personal));
  }
  if (!movie) {
    const rank = p=>p.personal ? -1 : docOrder.includes(p.id) ? docOrder.indexOf(p.id) : docOrder.length;
    entries.sort((a,b)=>rank(a)-rank(b));
    for (const [label,ids] of subjects) {
      const matches = entries.filter(p=>ids.includes(p.id));
      if (matches.length) sections.set(label,matches);
    }
  }
  if (!sections.has(filters[page])) filters[page] = '';
  const list = sections.get(filters[page]);
  const start = list.find(p=>p.id===selected[page]) || list[0];
  selected[page] = start.id;
  const controls = sections.size===1 ? '' : `<div class="filters subjects" role="group" aria-label="${title}分类">
    ${[...sections.keys()].map(key=>`<button data-subject="${esc(key)}" aria-pressed="${key===filters[page]}">${key || '全部'}</button>`).join('')}
    </div>`;
  const items = list.map((p,i)=>filmCard(p,state.resume,{visible:i<6,selected:p===start})).join('');
  root.innerHTML = `<section class="movieTheatre" aria-label="${title}">
    ${billboard(start,state)}${shelf(title,'movieRail',items,controls+`<span>${list.length} 部</span>`)}
  </section>`;
  const panel = root.firstElementChild;
  const buttons = [...panel.querySelectorAll('[data-pick]')];
  function pick(event) {
    const button = event.target.closest('[data-pick]');
    if (!button || button.getAttribute('aria-pressed')==='true') return;
    const item = list.find(p=>p.id===button.dataset.pick);
    selected[page] = item.id;
    for (const b of buttons) b.setAttribute('aria-pressed',String(b===button));
    updateBillboard(panel,item,state);
  }
  panel.addEventListener('focusin',pick);
  panel.addEventListener('click',pick);
  const b = buttons.find(el=>el.dataset.pick===start.id);
  const tray = panel.querySelector('.rail');
  tray.scrollLeft = Math.max(0,b.parentElement.offsetLeft-(tray.clientWidth-b.offsetWidth)/2);
}
