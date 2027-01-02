// The device supplies the matched works. The TV supplies the artwork and controls.
import {library, state, subscribe} from './api.js';
import {drawer} from './drawer.js';
import {filmCard, genreLabel} from './programmes.js';

export function libraryChoices(trace) {
  const known = new Set(library.map(item=>item.id));
  const ids = trace.matches.map(row=>row.id).filter(id=>known.has(id));
  const category = trace.tool.args.genre && trace.matches[0]?.genre;
  return {ids, label:category ? genreLabel(category) : '影片'};
}

const choice = item=>filmCard(item,state.resume,{picker:true});

export const pickerPanel = {
  title:({label,ids})=>'选择'+label+' · '+ids.length+' 部',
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
    if (!item) continue;
    const copy = document.createElement('template');
    copy.innerHTML = choice(item);
    button.replaceChildren(...copy.content.firstElementChild.childNodes);
  }
});
