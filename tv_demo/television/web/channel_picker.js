import {icon} from './icons.js';
import {airBar, esc, pad} from './programmes.js';

// Manual search only. Never inspect a request sent to the language model.
const key = value=>value.normalize('NFKC').toLowerCase().replace(/\s+/g,'')
  .replace(/^cctv-?0*(?=\d)/,'cctv');

export function matchesChannel(channel, text) {
  const q = key(text);
  if (!q) return true;
  if (/^\d+\+?$/.test(q)) return channel.number===q.replace(/^0+(?=\d)/,'');
  const labels = [channel.name,...(channel.aliases || [])].map(key);
  if (/^cctv\d+\+?$/.test(q)) {
    // CCTV-1 doesn't include 10–17. CCTV-5 and CCTV-5+ have different dials.
    return labels.some(label=>label.match(/^cctv\d+\+?/)?.[0]===q);
  }
  return labels.some(label=>label.includes(q));
}

const groups = {all:'全部',direct:'直连',portal:'央视频',local:'轮播',saved:'收藏'};

export function mountChannelPicker(root, state, stations, films) {
  let group = 'all';
  root.innerHTML = `<div class="dialSearch">
    <label>${icon('search')}<input id="dialQuery" type="text" aria-label="搜索频道"
      placeholder="台号、频道名或别名" maxlength="80" autocomplete="off"></label>
    <button type="button" hidden aria-label="清空频道搜索">${icon('close')}</button>
  </div>
  <div class="dialTabs" role="group" aria-label="频道来源">${Object.entries(groups).map(([name,title])=>
    `<button data-dial="${name}" aria-pressed="${name===group}">${title}</button>`).join('')}</div>
  <div class="dialCount" role="status"></div>
  <div class="dialResults" aria-label="选台结果"></div>`;
  const field = root.querySelector('#dialQuery');
  const clear = root.querySelector('.dialSearch button');
  const results = root.querySelector('.dialResults');
  const count = root.querySelector('.dialCount');
  const tabs = root.querySelector('.dialTabs');
  const source = ch=>ch.portal ? 'portal' : ch.streams ? 'direct' : 'local';

  function row(ch) {
    const local = source(ch)==='local';
    const saved = state.saved_stations.includes(ch.channel_id);
    const current = state.channel===ch.name && ['broadcast','live'].includes(state.playing.mode);
    const item = local && films.get(ch.id);
    const info = item ? '轮播 · '+item.title : ch.portal ? '央视频 ↗' :
      ch.limited ? '分时播出' : ch.provider;
    return `<button class="stationRow" data-channel="${esc(ch.name)}" aria-current="${current}">
      <small>${esc(pad(ch.number))}</small><span><b>${esc(ch.name)}</b><em>${esc(info)}</em>
      ${item ? airBar(ch,item) : ''}</span>${saved ? icon('heart') : ''}${current ? icon('sound') : ''}
    </button>`;
  }

  function draw(keepFocus=false) {
    const selected = keepFocus && document.activeElement?.dataset.channel;
    const channels = [...stations,...state.guide].filter(ch=>
      (group==='all' || (group==='saved' ? state.saved_stations.includes(ch.channel_id) :
        group===source(ch))) && matchesChannel(ch,field.value));
    channels.sort((a,b)=>parseInt(a.number,10)-parseInt(b.number,10));
    clear.hidden = !field.value;
    count.textContent = channels.length+' 个频道';
    const hint = group==='saved' && !field.value ? '收看频道时点爱心，即可在这里找到。' :
      '没有匹配的频道，试试其他台名或切换到全部。';
    results.innerHTML = channels.length ? channels.map(row).join('') : `<p class="fine">${hint}</p>`;
    if (!keepFocus) results.scrollTop = 0;
    if (selected) {
      const button = [...results.children].find(el=>el.dataset.channel===selected);
      (button || field).focus({preventScroll:true});
    }
  }
  function reset() {
    field.value = '';
    field.focus();
    draw();
  }
  field.oninput = ()=>draw();
  clear.onclick = reset;
  field.onkeydown = event=>{
    if (event.isComposing) return;
    if (event.key==='Escape' && field.value) {
      event.preventDefault();
      event.stopPropagation();
      reset();
    } else if (['ArrowDown','Enter'].includes(event.key)) {
      event.preventDefault();
      event.stopPropagation();
      const first = results.querySelector('button');
      if (first && event.key==='Enter' && field.value && results.childElementCount===1) first.click();
      else first?.focus();
    }
  };
  tabs.onclick = event=>{
    const tab = event.target.closest('[data-dial]');
    if (!tab) return;
    group = tab.dataset.dial;
    for (const el of tabs.children) el.setAttribute('aria-pressed',String(el===tab));
    draw();
  };
  draw();
  const current = results.querySelector('[aria-current=true]');
  if (current) {
    current.focus({preventScroll:true});
    current.scrollIntoView({block:'center'});
  } else field.focus({preventScroll:true});
  return next=>{ state = next; draw(true); };
}
