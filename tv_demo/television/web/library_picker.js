// The device supplies the matched works. The TV supplies the artwork and controls.
import {library, state, subscribe} from './api.js';
import {drawer} from './drawer.js';
import {art, bar, esc, genreLabel, timecode} from './programmes.js';
import {icon} from './icons.js';

export function libraryChoices(trace) {
  const known = new Set(library.map(item=>item.id));
  const ids = trace.matches.map(row=>row.id).filter(id=>known.has(id));
  const category = trace.tool.args.genre && trace.matches[0]?.genre;
  return {ids, label:category ? genreLabel(category) : '影片'};
}

function cover(item) {
  // Prefer wide cover art. Do not start a video decoder for every missing image.
  return item.cover || item.backdrop || item.poster ? art(item) : icon('reel');
}

function choice(item) {
  const previous = item.previous || item;
  const progress = state.resume[previous.id];
  const length = item.show ? item.summary : item.seconds ? timecode(item.seconds) : '';
  const action = item.show ? '选集' : progress ? '继续播放' : '播放';
  return `<button data-film="${esc(item.id)}" aria-label="${action}${esc(item.title)}">
    <span class="choiceCover">${cover(item)}
      ${progress && previous.seconds ? bar(100 * progress / previous.seconds) : ''}
    </span>
    <span class="choiceCaption"><strong>${esc(item.title)}</strong><small>${esc(length)}</small></span>
  </button>`;
}

export const pickerPanel = {
  title:({label,ids})=>ids.length===1 ? '找到这部'+label+'，您想看吗？' : '找到以下'+label+'，您想看哪个？',
  backTitle:'选片',
  mount(content,{data}) {
    const byId = new Map(library.map(item=>[item.id,item]));
    const items = data.ids.map(id=>byId.get(id)).filter(Boolean);
    content.innerHTML = `<div class="libraryChoices" role="group" aria-label="共 ${items.length} 部">
      ${items.map(choice).join('')}
    </div>`;
    content.querySelector('button')?.focus({preventScroll:true});
  }
};

// A cover can finish loading while the panel is open. Keep the viewer's focus.
subscribe('rediscovered',()=>{
  if (drawer!=='picker') return;
  const byId = new Map(library.map(item=>[item.id,item]));
  for (const button of document.querySelectorAll('.libraryChoices button')) {
    const item = byId.get(button.dataset.film);
    const frame = button.querySelector('.choiceCover');
    if (item && frame.firstElementChild) frame.firstElementChild.outerHTML = cover(item);
  }
});
