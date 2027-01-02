// Device IDs always refer to individual files. Only the browsing views group them.
import {art, bar, esc, filmTarget, filmTitle, genreLabel, heart, metadata, pad, seasonTitle, timecode} from './programmes.js';
import {icon} from './icons.js';

export function groupLibrary(films, series, last) {
  const cards = [];
  for (const item of films.values()) {
    if (!item.show) { cards.push(item); continue; }
    const ids = series[item.show];
    if (ids[0]!==item.id) continue;
    const previous = films.get(last?.[item.show]);
    const seasons = new Set(ids.map(id=>films.get(id).season));
    const section = seasons.size>1 ? seasons.size+' 季' : item.season_name;
    const summary = (section ? section+' · ' : '') + '共 '+ids.length+' 集';
    cards.push({...item, title:item.series, count:ids.length, summary, previous});
  }
  return cards;
}

export function episodeControls(state, films, series) {
  const p = state.playing;
  const item = p.mode==='vod' && films.get(p.id);
  const ids = item && series[item.show];
  if (!ids) return null;
  const index = ids.indexOf(p.id);
  return {prev:index>0, next:index<ids.length-1};
}

export function episodeName(item) {
  const number = '第'+item.episode+'集';
  const prefix = item.series+' · '+seasonTitle(item)+' '+number+' · ';
  return item.title.startsWith(prefix) ? item.title.slice(prefix.length) : number;
}

const playLabel = (ep,recent)=> (ep===recent ? '接着看 · ' : '播放')+'第'+ep.episode+'集';
function playActions(item,state,current,recent) {
  const resume = state.resume[current.id];
  const play = item.show ? playLabel(current,recent) : resume ? '接着看' : '播放';
  const target = item.show ? `data-episode="${esc(current.id)}"` : filmTarget(item);
  return `<button class="basic primary" ${target}>${icon('play')}${play}</button>
    ${heart(item,state)}
    ${resume?`<button class="basic restart" data-restart="${esc(current.id)}">${icon('rewind')}从头播放</button>`:''}`;
}

function episodeRows(list,state,recent,multi) {
  return list.map(ep=>{
    const secs = state.resume[ep.id];
    const active = ep===recent;
    const mark = ep.id===state.playing.id ? '正在播放' : active ? '上次观看' : '';
    const label = (multi || ep.season_name ? esc(seasonTitle(ep))+' ' : '')+'第'+ep.episode+'集';
    return `<button data-episode="${esc(ep.id)}" aria-label="播放${label}" aria-current="${active}">
      <span class="episodeIndex">${pad(ep.episode)}</span>
      <span class="episodeStill" data-frame="${esc(ep.id)}">
        ${ep.cover || ep.backdrop ? art(ep,'still') : ''}<i>${icon('play')}</i>
        ${secs && ep.seconds ? bar(100*secs/ep.seconds) : ''}
      </span>
      <span class="episodeLabel">${esc(episodeName(ep))}${mark ? `<small>${mark}</small>` : ''}</span>
      <time>${ep.seconds?timecode(ep.seconds):''}</time>
    </button>`;
  }).join('');
}

function selection(episodes,state,season) {
  const recent = episodes.find(ep=>ep.id===state.last_episodes?.[ep.show]);
  const selected = season || recent?.season || episodes[0].season;
  const list = episodes.filter(ep=>ep.season===selected);
  const current = recent?.season===selected ? recent : list[0];
  return {recent,selected,list,current};
}

export function selectSeason(content,episodes,state,season) {
  const tabs = content.querySelectorAll('[data-season]');
  const {recent,list,current} = selection(episodes,state,season);
  for (const tab of tabs) tab.setAttribute('aria-pressed',String(+tab.dataset.season===season));
  content.querySelector('.actions').innerHTML = playActions(episodes[0],state,current,recent);
  content.querySelector('.episodeGrid').innerHTML = episodeRows(list,state,recent,tabs.length>1);
}

// A grouped work has one favourite, but each episode has its own resume point.
export function details(item,state,episodes,season) {
  let current = item, recent, rows = '';
  if (episodes) {
    const seasons = new Map(episodes.map(ep=>[ep.season,seasonTitle(ep)]));
    const group = selection(episodes,state,season);
    current = group.current;
    recent = group.recent;
    item = {...episodes[0],title:item.series,summary:seasons.size+' 季 · 共 '+episodes.length+' 集'};
    rows = `<div class="seasonBar"><h3>剧集</h3>
      <div class="seasonTabs" role="group" aria-label="季">
        ${[...seasons].map(([n,name])=>`<button data-season="${n}" aria-pressed="${group.selected===n}">${esc(name)}</button>`).join('')}
      </div>
    </div>
    <div class="episodeGrid">${episodeRows(group.list,state,recent,seasons.size>1)}</div>`;
  }
  const source = item.credit || (item.personal ? '本机片库' : '本地影片');
  const progress = state.resume[current.id];
  return `<div class="filmDetail${episodes?' seriesDetail':''}">
    <div class="detailArt">
      ${item.backdrop || item.cover || item.poster ? art(item,'hero') : ''}
      <h2 class="${!item.title_art && item.title.length>8?'long':''}">${filmTitle(item)}</h2>
      <div class="actions">${playActions(item,state,current,recent)}</div>
    </div>
    <div class="detailBody">
      <div>
        <div class="meta">${metadata(item)}</div>
        ${item.synopsis?`<p>${esc(item.synopsis)}</p>`:''}
        ${progress && !episodes?`<small>上次看到 ${timecode(progress)}</small>`:''}
      </div>
      <dl>
        <div><dt>类型</dt><dd>${esc(genreLabel(item.genre))}</dd></div>
        <div><dt>片源</dt><dd>${esc(source)}</dd></div>
      </dl>
    </div>
    ${rows}
  </div>`;
}
