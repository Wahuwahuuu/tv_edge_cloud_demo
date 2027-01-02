import {icon} from './icons.js';

export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
export const pad = n => String(n).padStart(2, '0');
export const genreLabel = genre => genre === '纪实' ? '纪录片' : genre === '动画' ? '动画片' : genre;
export function clock(epoch) {
  const date = new Date(epoch * 1000);
  return pad(date.getHours()) + ':' + pad(date.getMinutes());
}
export function timecode(t) {
  const s = Math.floor(Math.max(0, t || 0));
  return (s >= 3600 ? Math.floor(s/3600) + ':' : '') + pad(Math.floor(s/60)%60) + ':' + pad(s%60);
}
function duration(seconds) {
  const s = Math.floor(seconds);
  if (!s) return '';
  if (s < 60) return s + ' 秒';
  return Math.floor(s/60) + ' 分钟' + (s%60 ? ' ' + s%60 + ' 秒' : '');
}

export function art(item, mode='cover') {
  const url = ((['hero','still','visible'].includes(mode) || item.poster) && item.backdrop)
    || item.cover || item.backdrop || item.poster;
  const loading = mode==='hero' ? 'fetchpriority="high"' : mode==='visible' ? 'loading="eager"' : 'loading="lazy"';
  return url ? `<img ${loading} src="${esc(url)}" alt="" draggable="false">` :
    `<video src="${esc(item.video)}#t=0.1" aria-hidden="true" preload="metadata" muted playsinline></video>`;
}
export function bar(value) {
  return `<span class="bar"><i style="width:${Math.max(0, Math.min(100,value))}%"></i></span>`;
}
export function airBar(ch, item) {
  return `<span class="bar"><i data-air="${ch.start}" data-len="${item.seconds}"></i></span>`;
}
export function seasonTitle(item) {
  return item.season_name || '第'+item.season+'季';
}

export function filmTarget(item) {
  // Keep focus and favourites on the grouped work. Only playback follows progress.
  return `data-film="${esc(item.id)}"` + (item.previous ? ` data-resume-id="${esc(item.previous.id)}"` : '');
}

export function filmCard(item, resume, visible=false) {
  const previous = item.previous || item;
  const progress = resume[previous.id];
  const episode = item.show && (!item.count || item.previous);
  const caption = episode ? `${seasonTitle(previous)} · 第${previous.episode}集` :
    progress ? '已看 '+timecode(progress) : '';
  const length = item.count ? `共 ${item.count} 集` : item.seconds > 0 ? timecode(item.seconds) : '';
  const title = item.series || screenTitle(item);
  return `<div class="cardFrame">
    <button class="tile" ${filmTarget(item)} aria-label="${progress || item.previous?'继续播放':'播放'}${esc(title)}${episode?' '+esc(caption):''}">
      <span class="filmStill">
        ${art(item,visible?'visible':'still')}
        ${length ? `<span class="timeTag">${length}</span>` : ''}
        ${progress && previous.seconds ? bar(100*progress/previous.seconds) : ''}
      </span>
      <span class="tileTitle">${esc(title)}</span>
      ${caption?`<span class="tileSub">${esc(caption)}</span>`:''}
    </button>
    <button class="cardInfo${item.show?' chooseEpisode':''}" data-detail="${esc(item.id)}"
      aria-label="${esc(title)}${item.show?'选集':'详情'}">${item.show?'选集':icon('info')}</button>
    </div>`;
}
export function stationTile(station, saved=false) {
  const {name,channel_id:id,number,portal} = station;
  const label = name.split(' ');
  const primary = label[0], secondary = label.slice(1).join(' ');
  // Mark the source type, without connecting to any station while browsing.
  const tag = portal ? '央视频 ↗' : station.limited ? '分时播出' : '';
  const direct = !tag && station.surfable && station.streams?.length;
  return `<button class="tile stationCard${primary.length>8?' longName':''}" data-service="${esc(id)}" data-channel="${esc(name)}"
    aria-label="${portal?'央视频入口 ':'收看'}${esc(name)}${id==='cctv4'?'美洲版':''}">
    <span class="dial">${esc(pad(number))}${id==='cctv4'?' · 美洲版':''}</span>
    <span class="stationWord">${esc(primary)}${secondary?` <small>${esc(secondary)}</small>`:''}</span>
    ${saved?`<span class="saved">${icon('heart')}</span>`:''}
    ${tag?`<span class="externalTag">${tag}</span>`:''}
    ${direct?'<span class="liveMark" aria-hidden="true">LIVE</span>':''}
  </button>`;
}

export function liveCard(ch, films) {
  const item = films.get(ch.id);
  return `<button class="tile broadcast" data-channel="${esc(ch.name)}" aria-label="收看${esc(ch.name)}，正在播出《${esc(item.title)}》　下档《${esc(films.get(ch.next).title)}》">
    ${art(item)}<span class="tileInner">
      <span class="channelTag">${esc(ch.name)}</span><span class="tileTitle">${esc(item.title)}</span>
      ${airBar(ch,item)}
    </span></button>`;
}

// Editorial groupings use catalogue IDs only. Without optional media they shrink or disappear.
const spotlight = ['charge','spring','shanghai','sintel','wing','iceland','earth',
  'bunny','alps','steel','cosmos','dream','glass','coffee'];
// Keep grouped shows as single cards in both the billboard and the opening
// shelf. The editorial order is still used for the built-in titles.
function personalFirst(library, picks) {
  return [...new Set([...library.filter(p=>p.personal), ...picks])];
}
export function highlights(library, films) {
  const picks = spotlight.map(id=>films.get(id)).filter(Boolean);
  return personalFirst(library, [...picks,...library]).slice(0,5);
}

export function metadata(item) {
  const year = item.art_year || item.tags.match(/\b(19|20)\d\d\b/)?.[0];
  return [year,item.summary || duration(item.seconds)].filter(Boolean).map(esc).join('<i></i>');
}

export function screenTitle(item) {
  return item.show && item.title!==item.series ? item.title : item.art_label || item.title;
}

export function filmTitle(item) {
  const label = screenTitle(item);
  if (item.personal && item.title_art && (!item.show || item.title===item.series)) {
    const local = item.auto_title && /[\u3400-\u9fff]/u.test(label);
    return `<span class="titleArt${local?' bilingual':''}"><img fetchpriority="high" src="${esc(item.title_art)}"
      draggable="false" alt=""><span>${esc(label)}</span></span>`;
  }
  return esc(label);
}

export function detailPoster(item) {
  return item.poster ? `<span class="detailPoster"><img src="${esc(item.poster)}" alt="${esc(item.art_label || item.series || item.title)}海报" draggable="false"></span>` : '';
}

export function featureActions(item,state,detail=false) {
  const id = esc(item.id), saved = state.favorites.includes(item.id);
  const play = item.previous || state.resume[item.id] ? '继续播放' : '播放';
  const more = item.show ? '选集' : '更多信息';
  return `<div class="actions">
    <button class="basic primary" ${filmTarget(item)} aria-label="${play}${esc(item.title)}">${icon('play')}${play}</button>
    ${detail?'':`<button class="basic info" data-detail="${id}" aria-label="${esc(item.title)}${item.show?'选集':'详情'}">${icon(item.show?'list':'info')}${more}</button>`}
    <button class="circle" aria-label="${saved?'取消收藏':'收藏'}${esc(item.title)}" aria-pressed="${saved}" data-favorite="${id}">${icon('heart')}</button>
  </div>`;
}

export function hero(featured, item, state) {
  const choices = featured.map((p,i)=>`<button data-hero="${i}" aria-label="推荐 ${esc(p.title)}"
      aria-pressed="${p===item}"></button>`).join('');
  return `<section class="hero" aria-label="精选影片">
    <div class="heroScene" data-art="${esc(item.id)}"${item.backdrop?` data-still="${item.show?'series':'movie'}"`:''}>${art(item,'hero')}</div>
    <div class="heroText">
      <h1 class="${!item.title_art && item.title.length>7?'long':''}">${filmTitle(item)}</h1>
      <div class="meta">${metadata(item)}</div>
      ${featureActions(item,state)}
    </div>
    ${featured.length>1 && featured.includes(item)?`<div class="steps" aria-label="切换推荐">${choices}</div>`:''}
  </section>`;
}

function shelf(name, id, content, extra='', glyph='') {
  if (!content) return '';
  return `<section class="shelf" aria-label="${name}">
    <div class="rowTitle"><h2>${glyph?icon(glyph):''}${name}</h2>${extra}
      <div class="railArrows">
        <button data-scroll="-1" aria-label="${name}上一组">${icon('left')}</button>
        <button data-scroll="1" aria-label="${name}下一组">${icon('right')}</button>
      </div>
    </div>
    <div class="rail" id="${id}">${content}</div>
  </section>`;
}
export function shelves(state, library, films, stations) {
  const ids = Object.keys(state.resume).reverse().filter(id=>{
    const film = films.get(id);
    return film && (!film.show || state.last_episodes?.[film.show]===id);
  });
  const all = (field,label)=>`<button class="more" ${field}>${label}${icon('right')}</button>`;
  const direct = stations.filter(s=>s.surfable);
  const portalLinks = stations.some(s=>s.portal) ?
    '<button class="stationGroup" data-section="web">央视 ↗</button><button class="stationGroup" data-section="satellite">卫视 ↗</button>' : '';
  const live = shelf('电视直播','liveRail',direct.map(ch=>stationTile(ch,state.saved_stations.includes(ch.channel_id))).join(''),
    portalLinks+all('data-page="guide"','全部频道'),'live');
  const rotation = shelf('本地轮播','rotationRail',state.guide.map(ch=>liveCard(ch,films)).join(''),
    all('data-ui="rotations"','节目单'),'tv');
  // Fold short histories into the first shelf. Only watched titles have progress.
  const imported = library.some(p=>p.personal);
  const shortHistory = !imported && ids.length > 0 && ids.length < 5;
  const recent = shortHistory ? '' : shelf('继续观看','resumeRail',
    ids.map(id=>filmCard(films.get(id),state.resume)).join(''), all('data-history="true"','观看记录'),'time');
  const collections = [
    [imported?'我的片库':'精选电影',['电影']],['纪录片',['纪实']], ['旅行',['旅行']],
    ['动画',['动画']], ['电视剧',['电视剧']], ['少儿',['少儿']], ['美食',['美食']], ['运动',['运动']], ['音乐',['音乐']]
  ];
  const lists = collections.map(([title,genres],i)=>{
    let entries = library.filter(item=>genres.includes(item.genre));
    if (i===0 && (entries.length || imported)) {
      // Keep a varied opening row even in the smaller starter collection.
      const picks = ['spring','wing','sintel','steel','cosmos','bunny','dream','glass','charge']
        .map(id=>films.get(id)).filter(p=>p && ['电影','动画'].includes(p.genre));
      entries = personalFirst(library, [...picks,...entries]);
    }
    if (shortHistory && i===0) {
      const picks = [...new Set([...ids.map(id=>films.get(id)),...entries])];
      return shelf('继续观看与精选电影','collection0',picks.map((item,k)=>filmCard(item,state.resume,k<6)).join(''),
        all('data-history="true"','观看记录')+all('data-page="library"','浏览片库'));
    }
    const destination = {'电影':'library','纪实':'documentaries'}[genres[0]];
    const link = destination ? `data-page="${destination}"` : `data-category="${genres[0]}"`;
    return shelf(title, 'collection'+i, entries.map((item,k)=>filmCard(item,state.resume,i===0 && k<6)).join(''),
      all(link,'更多'));
  });
  const rest = library.filter(item=>!collections.some(([,genres])=>genres.includes(item.genre)));
  const opening = imported ? lists[0]+recent : recent+lists[0];
  return opening+live+lists[1]+rotation+lists.slice(2).join('')+shelf('本地影片','localRail',rest.map(item=>filmCard(item,state.resume)).join(''));
}

export function details(item, state) {
  const progress = state.resume[item.id];
  return `<div class="filmDetail">
    <div class="detailArt">
      ${art(item,'hero')}${detailPoster(item)}
      <h2 class="${!item.title_art && item.title.length>8?'long':''}">${filmTitle(item)}</h2>
      ${featureActions(item,state,true)}
    </div>
    <div class="detailBody">
      <div class="meta">${metadata(item)}</div>
      ${item.synopsis?`<p>${esc(item.synopsis)}</p>`:''}
      ${progress?`<button class="entry" data-restart="${esc(item.id)}">${icon('rewind')}从头播放<small>上次看到 ${timecode(progress)}</small></button>`:''}
      ${item.credit?`<p class="credit">片源　<span>${esc(item.credit)}</span></p>`:''}
    </div>
  </div>`;
}
