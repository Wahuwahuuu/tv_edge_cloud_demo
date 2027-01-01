// Device IDs always refer to individual files. Only the browsing views group them.
import {art, bar, detailPoster, esc, filmTitle, genreLabel, timecode} from './programmes.js';
import {icon} from './icons.js';

export function groupLibrary(films, series, last) {
  const cards = [];
  for (const item of films.values()) {
    if (!item.show) { cards.push(item); continue; }
    const ids = series[item.show];
    if (ids[0]!==item.id) continue;
    const previous = films.get(last?.[item.show]);
    const seasons = new Set(ids.map(id=>films.get(id).season));
    const summary = (seasons.size>1 ? seasons.size+' 季 · ' : '') + '共 '+ids.length+' 集';
    cards.push({...item, title:item.series, count:ids.length, summary, previous,
      synopsis:item.synopsis==='本地媒体' ? '' : item.synopsis});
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

export function seriesDetails(item, films, ids, state, season) {
  const episodes = ids.map(id=>films.get(id));
  const seasons = [...new Set(episodes.map(ep=>ep.season))];
  const recent = films.get(state.last_episodes?.[item.show]);
  const selected = season || recent?.season || episodes[0].season;
  const list = episodes.filter(ep=>ep.season===selected);
  const current = recent?.season===selected ? recent : list[0];
  const label = ep=>(seasons.length>1?'第'+ep.season+'季 ':'')+'第'+ep.episode+'集';
  const start = current===recent ? '接着看 · '+label(current) : '播放'+label(current);
  const progress = state.resume[current.id];
  const saved = state.favorites.includes(ids[0]);
  return `<div class="filmDetail seriesDetail">
    <div class="detailArt">
      ${art(item,'hero')}${detailPoster(item)}
      <div class="seriesMeta">${esc(genreLabel(item.genre))}　·　${seasons.length} 季　·　${ids.length} 集</div>
      <h2 class="${!item.title_art && item.series.length>10?'long':''}">${filmTitle({...item,title:item.series})}</h2>
      <div class="actions">
        <button class="basic primary" data-episode="${esc(current.id)}">${icon('play')}${start}</button>
        <button class="circle" aria-label="收藏本剧" title="${saved?'取消收藏':'收藏本剧'}" aria-pressed="${saved}" data-favorite="${esc(ids[0])}">${icon(saved?'check':'plus')}</button>
        ${progress?`<span>已看 ${timecode(progress)}</span>`:''}
      </div>
    </div>
    <div class="seasonBar"><h3>选集</h3>
      <div class="seasonTabs" role="group" aria-label="季">
        ${seasons.map(n=>`<button data-season="${n}" aria-pressed="${selected===n}">第${n}季</button>`).join('')}
      </div><span>共 ${list.length} 集</span>
    </div>
    <div class="episodeGrid">${list.map(ep=>{
      const secs = state.resume[ep.id];
      const active = ep.id===recent?.id;
      const mark = ep.id===state.playing.id ? '正在播放' : active ? '上次观看' : '';
      return `<button data-episode="${esc(ep.id)}" title="${esc(ep.title)}" aria-label="播放${label(ep)}" aria-current="${active}">
        <span>第${ep.episode}集</span>
        <small>${mark || (secs?'已看 '+timecode(secs):ep.seconds?timecode(ep.seconds):'播放')}</small>
        ${secs && ep.seconds ? bar(100*secs/ep.seconds) : ''}
      </button>`;
    }).join('')}</div>
  </div>`;
}
